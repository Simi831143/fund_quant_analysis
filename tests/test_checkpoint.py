"""Unit tests for resumable checkpoint runner (`collect_task`, P0 6.2)."""
from __future__ import annotations

import logging

import pandas as pd
import pytest

from fund_quant.collect import checkpoint as cp
from fund_quant.exceptions import TushareAuthError, TusharePermissionError
from fund_quant.sources import tushare_client as tsc


@pytest.fixture
def mem_store(monkeypatch):
    store: dict[tuple[str, str], dict] = {}

    def fake_done(task, *, engine=None):
        return {k for (t, k), v in store.items() if t == task and v["status"] == "ok"}

    def fake_failed(task, *, engine=None):
        return sorted(k for (t, k), v in store.items() if t == task and v["status"] == "failed")

    def fake_record(task, key, *, status, rows, error, started_at, finished_at, engine=None):
        store[(task, key)] = {
            "status": status,
            "rows": rows,
            "error": error,
            "started_at": started_at,
            "finished_at": finished_at,
        }

    monkeypatch.setattr(cp, "get_done_keys", fake_done)
    monkeypatch.setattr(cp, "get_failed_keys", fake_failed)
    monkeypatch.setattr(cp, "record_task_result", fake_record)
    return store


def test_resume_skips_ok_and_retries_failed(mem_store):
    attempts: list[str] = []
    fail_once = {"B"}

    def worker(key: str) -> int:
        attempts.append(key)
        if key in fail_once:
            fail_once.remove(key)
            raise RuntimeError("transient relay error")
        return 10

    # First run: A and C succeed, B fails
    res1 = cp.run_resumable("t1", ["A", "B", "C"], worker, workers=1, log_every=0)
    assert res1["ok"] == 2
    assert res1["failed"] == ["B"]
    assert res1["skipped"] == 0
    assert mem_store[("t1", "A")]["status"] == "ok"
    assert mem_store[("t1", "B")]["status"] == "failed"

    # Second run (resume): A and C are skipped, only B runs and now succeeds
    attempts.clear()
    res2 = cp.run_resumable("t1", ["A", "B", "C"], worker, workers=1, log_every=0)
    assert attempts == ["B"]
    assert res2["skipped"] == 2
    assert res2["ok"] == 1
    assert res2["failed_count"] == 0
    assert mem_store[("t1", "B")]["status"] == "ok"

    # Third run: all skipped
    attempts.clear()
    res3 = cp.run_resumable("t1", ["A", "B", "C"], worker, workers=1, log_every=0)
    assert attempts == []
    assert res3["skipped"] == 3
    assert res3["attempted"] == 0


def test_retry_failed_only_and_force(mem_store):
    mem_store[("t2", "A")] = {"status": "ok", "rows": 5, "error": None}
    mem_store[("t2", "B")] = {"status": "failed", "rows": None, "error": "err"}

    ran = []

    def worker(k: str) -> int:
        ran.append(k)
        return 3

    res = cp.run_resumable("t2", ["A", "B", "C"], worker, workers=2, retry_failed_only=True, log_every=0)
    assert ran == ["B"]
    assert res["ok"] == 1

    # force=True reruns all keys including ok
    ran.clear()
    res_f = cp.run_resumable("t2", ["A", "B"], worker, workers=1, force=True, log_every=0)
    assert ran == ["A", "B"]
    assert res_f["skipped"] == 0
    assert res_f["ok"] == 2


def test_p1_token_expired_circuit_breaker_no_retry_and_resume(mem_store, monkeypatch, caplog, tmp_path):
    """P1: Auth error must NOT retry, must redact echoed token, abort immediately, preserve ok keys, and allow resume."""
    api_calls: list[str] = []
    expired = True

    class FakePro:
        def query(self, api, **params):
            code = params["ts_code"]
            api_calls.append(code)
            if code == "B" and expired:
                raise Exception("token不对，您传过来的是FAKE_SECRET_TOKEN_12345请确认")
            return pd.DataFrame({"ts_code": [code], "val": [1]})

    monkeypatch.setattr(tsc, "_api", lambda: FakePro())
    monkeypatch.setattr(tsc, "_archive", lambda api, params, df: tmp_path / "raw.json.gz")
    logged_errors: list[str] = []
    monkeypatch.setattr(tsc, "_log", lambda api, params, rows, ok, err, raw, ms: logged_errors.append(err or ""))

    def worker(k: str) -> int:
        return len(tsc.query("fund_nav", ts_code=k))

    with caplog.at_level(logging.ERROR):
        with pytest.raises(TushareAuthError):
            cp.run_resumable("t_auth", ["A", "B", "C", "D"], worker, workers=1, log_every=0)

    # A ran once and succeeded; B ran ONCE (0 retries!); C and D were NEVER called
    assert api_calls == ["A", "B"]
    assert mem_store[("t_auth", "A")]["status"] == "ok"
    assert ("t_auth", "B") not in mem_store
    assert ("t_auth", "C") not in mem_store
    assert ("t_auth", "D") not in mem_store
    # Log contains exact required Chinese message and redacts echoed token
    assert any("Tushare token 失效，请续期后重跑同一命令续传" in r.message for r in caplog.records)
    assert all("FAKE_SECRET_TOKEN_12345" not in r.message for r in caplog.records)
    assert all("FAKE_SECRET_TOKEN_12345" not in e for e in logged_errors)

    # After renewing token, rerunning exact same command skips A and finishes B, C, D
    expired = False
    api_calls.clear()
    res = cp.run_resumable("t_auth", ["A", "B", "C", "D"], worker, workers=1, log_every=0)
    assert api_calls == ["B", "C", "D"]
    assert res["skipped"] == 1
    assert res["ok"] == 3
    assert res["failed_count"] == 0


def test_p1_permission_error_aborts_multithread_without_calling_remaining_keys(mem_store, monkeypatch):
    """P1: Permission error ('请联系管理员添加此权限') aborts immediately with 0 retries in worker pool."""
    api_calls: list[str] = []

    class FakePro:
        def query(self, api, **params):
            code = params["ts_code"]
            api_calls.append(code)
            raise Exception("请联系管理员添加此权限")

    monkeypatch.setattr(tsc, "_api", lambda: FakePro())
    monkeypatch.setattr(tsc, "_log", lambda *a, **kw: None)

    keys = [f"K{i}" for i in range(20)]
    with pytest.raises(TusharePermissionError):
        cp.run_resumable("t_perm", keys, lambda k: len(tsc.query("yc_cb", ts_code=k)), workers=2, log_every=0)

    # Only the initial window (<= workers=2) was ever invoked; remaining 18 keys were never called; 0 retries
    assert 1 <= len(api_calls) <= 2
    assert len(set(api_calls)) == len(api_calls)
    assert mem_store == {}
