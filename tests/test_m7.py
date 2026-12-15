"""Offline unit tests for Milestone 7 scheduling, Tushare->AkShare fallback & deployment files.

Zero database access and zero network calls.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from fund_quant.collect import fallback
from fund_quant.exceptions import TushareAuthError, TusharePermissionError
from fund_quant import scheduler

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. Tushare unavailability classification & secret redaction
# ---------------------------------------------------------------------------


def test_classify_tushare_unavailability_variants():
    assert fallback.classify_tushare_unavailability(TushareAuthError("token已过期")) == "auth"
    assert fallback.classify_tushare_unavailability(TusharePermissionError("请联系管理员添加此权限")) == "permission"
    assert fallback.classify_tushare_unavailability(RuntimeError("TUSHARE_TOKEN not set")) == "auth"
    assert fallback.classify_tushare_unavailability(RuntimeError("token不对，您传过来的是abc123请确认")) == "auth"
    assert fallback.classify_tushare_unavailability(ConnectionError("Max retries exceeded")) == "relay_unavailable"
    assert fallback.classify_tushare_unavailability(TimeoutError("Read timed out")) == "relay_unavailable"
    assert fallback.classify_tushare_unavailability(RuntimeError("502 Bad Gateway")) == "relay_unavailable"
    # Local programming errors must NOT be misclassified as Tushare outages
    assert fallback.classify_tushare_unavailability(KeyError("missing_local_col")) is None
    assert fallback.classify_tushare_unavailability(ZeroDivisionError("division by zero")) is None


# ---------------------------------------------------------------------------
# 2. Pure AkShare daily NAV normalizers (`fund_open_nav_em` / `fund_exchange_nav_em`)
# ---------------------------------------------------------------------------


def test_extract_em_nav_date_columns_pairs_dynamic_headers():
    cols = [
        "基金代码", "基金简称",
        "2026-12-09-单位净值", "2026-12-09-累计净值",
        "2026-12-08-单位净值", "2026-12-08-累计净值",
        "日增长率",
    ]
    pairs = fallback.extract_em_nav_date_columns(cols)
    assert pairs == [
        (date(2026, 12, 8), "2026-12-08-单位净值", "2026-12-08-累计净值"),
        (date(2026, 12, 9), "2026-12-09-单位净值", "2026-12-09-累计净值"),
    ]


def test_normalize_and_merge_ak_daily_nav_respects_market_and_live_priority():
    code6_info = {
        "000001": [("000001.OF", "O", "L")],
        # Duplicate orphan NULL-status .OF vs live .SZ ETF -> live .SZ must win
        "158008": [("158008.OF", "O", None), ("158008.SZ", "E", "L")],
        # Live LOF listed in both markets -> open feed prefers .OF, exchange feed prefers .SZ
        "160137": [("160137.OF", "O", "L"), ("160137.SZ", "E", "L")],
        # Live ETF
        "510300": [("510300.SH", "E", "L")],
    }
    open_raw = pd.DataFrame([
        {
            "基金代码": "000001",
            "2026-12-09-单位净值": "",
            "2026-12-09-累计净值": "",
            "2026-12-08-单位净值": "1.0440",
            "2026-12-08-累计净值": "3.6170",
        },
        {
            "基金代码": "160137",
            "2026-12-09-单位净值": "1.2000",
            "2026-12-09-累计净值": "1.2000",
            "2026-12-08-单位净值": "1.1900",
            "2026-12-08-累计净值": "1.1900",
        },
        {
            "基金代码": "999999",  # uncatalogued -> skipped & counted
            "2026-12-09-单位净值": "1.0000",
            "2026-12-09-累计净值": "1.0000",
            "2026-12-08-单位净值": "1.0000",
            "2026-12-08-累计净值": "1.0000",
        },
    ])
    exch_raw = pd.DataFrame([
        {
            "基金代码": "510300",
            "2026-12-09-单位净值": "---",
            "2026-12-09-累计净值": "---",
            "2026-12-08-单位净值": "4.0896",
            "2026-12-08-累计净值": "1.8435",
        },
        {
            "基金代码": "158008",
            "2026-12-09-单位净值": "---",
            "2026-12-09-累计净值": "---",
            "2026-12-08-单位净值": "0.9850",
            "2026-12-08-累计净值": "0.9850",
        },
        {
            "基金代码": "160137",
            "2026-12-09-单位净值": "1.2050",  # exchange value differs slightly to verify market affinity
            "2026-12-09-累计净值": "1.2050",
            "2026-12-08-单位净值": "1.1900",
            "2026-12-08-累计净值": "1.1900",
        },
    ])

    open_df, open_stats = fallback.normalize_ak_daily_nav_df(open_raw, code6_info, prefer_market="O")
    exch_df, exch_stats = fallback.normalize_ak_daily_nav_df(exch_raw, code6_info, prefer_market="E")
    merged = fallback.merge_ak_open_and_exchange_nav(open_df, exch_df)

    assert open_stats["unmatched_code6"] == 1
    assert exch_stats["unmatched_code6"] == 0
    assert (merged["source"] == "akshare").all()
    # Orphan 158008.OF must NOT be emitted; live 158008.SZ must be emitted
    assert "158008.OF" not in set(merged["ts_code"])
    assert "158008.SZ" in set(merged["ts_code"])
    # LOF market affinity: .OF keeps open value (1.2000), .SZ keeps exchange value (1.2050)
    v_of = merged[(merged["ts_code"] == "160137.OF") & (merged["nav_date"] == date(2026, 12, 9))]["unit_nav"].iloc[0]
    v_sz = merged[(merged["ts_code"] == "160137.SZ") & (merged["nav_date"] == date(2026, 12, 9))]["unit_nav"].iloc[0]
    assert v_of == pytest.approx(1.2000)
    assert v_sz == pytest.approx(1.2050)
    # 510300.SH skips '---' on Dec 9 and keeps valid Dec 8 row
    s510 = merged[merged["ts_code"] == "510300.SH"]
    assert len(s510) == 1
    assert s510["nav_date"].iloc[0] == date(2026, 12, 8)
    assert s510["unit_nav"].iloc[0] == pytest.approx(4.0896)


# ---------------------------------------------------------------------------
# 3. Incremental `fund_nav_adj` v2 tail extension math & guards
# ---------------------------------------------------------------------------


def test_incremental_nav_adj_extension_rules():
    # Clean regular day: factor unchanged, adj_nav = unit_nav * factor
    rows, need_full = fallback.compute_incremental_nav_adj_rows(
        [(date(2026, 12, 8), Decimal("1.050000"))],
        ts_code="000001.OF",
        fund_type="混合型",
        is_unreliable=False,
        prev_tail=(date(2026, 12, 2), Decimal("2.5000000000"), Decimal("1.040000")),
        has_recent_corp_action=False,
    )
    assert need_full is False
    assert len(rows) == 1
    assert rows[0]["adj_factor"] == Decimal("2.5000000000")
    assert rows[0]["adj_nav"] == Decimal("2.625000")

    # Amortized money fund -> NULL factor/nav, no full recalc needed
    m_rows, m_full = fallback.compute_incremental_nav_adj_rows(
        [(date(2026, 12, 8), Decimal("1.000000"))],
        ts_code="000198.OF",
        fund_type="货币型",
        is_unreliable=False,
        prev_tail=None,
        has_recent_corp_action=False,
    )
    assert m_full is False
    assert m_rows[0]["adj_factor"] is None and m_rows[0]["adj_nav"] is None

    # Recent dividend/split -> must route to full recalc
    _, div_full = fallback.compute_incremental_nav_adj_rows(
        [(date(2026, 12, 8), Decimal("1.050000"))],
        ts_code="000001.OF",
        fund_type="混合型",
        is_unreliable=False,
        prev_tail=(date(2026, 12, 2), Decimal("2.5000000000"), Decimal("1.040000")),
        has_recent_corp_action=True,
    )
    assert div_full is True

    # Bond fund >8% single-day jump -> must route to full recalc (Q3 guard)
    _, jump_full = fallback.compute_incremental_nav_adj_rows(
        [(date(2026, 12, 8), Decimal("1.200000"))],
        ts_code="000015.OF",
        fund_type="债券型",
        is_unreliable=False,
        prev_tail=(date(2026, 12, 2), Decimal("1.0000000000"), Decimal("1.000000")),
        has_recent_corp_action=False,
    )
    assert jump_full is True


# ---------------------------------------------------------------------------
# 4. Quarterly disclosure windows, daily target dates & APScheduler config
# ---------------------------------------------------------------------------


def test_quarterly_disclosure_windows_and_active_quarters():
    # Inside statutory windows
    assert scheduler.is_quarterly_disclosure_window(date(2026, 1, 20)) is True   # Q4 report
    assert scheduler.is_quarterly_disclosure_window(date(2026, 4, 22)) is True   # Q1 + annual
    assert scheduler.is_quarterly_disclosure_window(date(2026, 8, 25)) is True   # semi-annual
    assert scheduler.is_quarterly_disclosure_window(date(2026, 10, 28)) is True  # Q3 report
    # Outside statutory windows
    assert scheduler.is_quarterly_disclosure_window(date(2026, 2, 20)) is False
    assert scheduler.is_quarterly_disclosure_window(date(2026, 6, 15)) is False
    assert scheduler.is_quarterly_disclosure_window(date(2026, 9, 20)) is False
    assert scheduler.is_quarterly_disclosure_window(date(2026, 12, 9)) is False

    assert scheduler.active_report_quarter_dates(date(2026, 1, 20)) == ["20251231"]
    assert scheduler.active_report_quarter_dates(date(2026, 4, 22)) == ["20251231", "20260331"]
    assert scheduler.active_report_quarter_dates(date(2026, 8, 25)) == ["20260630"]
    assert scheduler.active_report_quarter_dates(date(2026, 10, 28)) == ["20260930"]


def test_resolve_daily_target_dates_bounds_lookback():
    open_dates = [
        date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3),
        date(2026, 12, 4), date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9),
    ]
    # Gap of 5 open days -> returns capped 5 dates
    res = scheduler.resolve_daily_target_dates(
        date(2026, 12, 9), date(2026, 12, 2), open_dates, lookback_days=5,
    )
    assert res == [
        date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 7),
        date(2026, 12, 8), date(2026, 12, 9),
    ]
    # Already up to date -> still checks trailing 5 open days (1 trading week) for T+2/T+3 FOF & T+1/T+2 QDII
    res2 = scheduler.resolve_daily_target_dates(
        date(2026, 12, 9), date(2026, 12, 9), open_dates, lookback_days=5,
    )
    assert res2 == [
        date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 7),
        date(2026, 12, 8), date(2026, 12, 9),
    ]
    # Respects smaller explicit lookback_days cap
    res3 = scheduler.resolve_daily_target_dates(
        date(2026, 12, 9), date(2026, 12, 9), open_dates, lookback_days=2,
    )
    assert res3 == [date(2026, 12, 8), date(2026, 12, 9)]


def test_apscheduler_registers_serialized_cron_jobs():
    sched = scheduler.build_scheduler(blocking=False)
    jobs = {j["id"]: j for j in scheduler.describe_jobs(sched)}
    assert set(jobs.keys()) == {"daily_update", "morning_catchup", "weekly_update", "quarterly_update"}
    assert "hour='22'" in jobs["daily_update"]["trigger"]
    assert "minute='0'" in jobs["daily_update"]["trigger"]
    assert "hour='7'" in jobs["morning_catchup"]["trigger"]
    assert "minute='30'" in jobs["morning_catchup"]["trigger"]
    assert "day_of_week='sun'" in jobs["weekly_update"]["trigger"]
    assert "day_of_week='sat'" in jobs["quarterly_update"]["trigger"]
    for j in jobs.values():
        assert j["max_instances"] == "1"
    # Verify single-worker executor prevents concurrent Tushare jobs (>8 thread ceiling, §0.3)
    assert sched._executors["default"]._pool._max_workers == 1


# ---------------------------------------------------------------------------
# 5. End-to-end mocked orchestration: Tushare failure -> AkShare fallback -> recovery
# ---------------------------------------------------------------------------


def test_daily_update_auto_falls_back_to_akshare_and_records_degradation(monkeypatch):
    recorded_tasks: list[tuple[str, str, str, int | None, str | None]] = []

    def fake_record(task, key, *, status, rows, error, started_at, finished_at, engine=None):
        recorded_tasks.append((task, key, status, rows, error))

    monkeypatch.setattr(scheduler, "_load_open_dates_and_last_nav", lambda eng, d: (date(2026, 12, 8), [date(2026, 12, 8), date(2026, 12, 9)]))
    monkeypatch.setattr(scheduler.nav, "collect_fund_nav_daily", MagicMock(side_effect=TushareAuthError("Tushare token 失效: token已过期")))
    etf_mock = MagicMock()
    monkeypatch.setattr(scheduler.market, "collect_etf_daily_by_date", etf_mock)
    monkeypatch.setattr(scheduler.market, "collect_ak_cbond_new_composite", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_ndx_sina", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_gov_yield_curve", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.money_yield, "collect_money_yield_daily", lambda **kw: {"rows": 550, "ok": 1})
    monkeypatch.setattr(fallback, "_read_existing_health_payload", lambda eng: (None, {}))
    monkeypatch.setattr(fallback, "record_task_result", fake_record)
    monkeypatch.setattr(scheduler, "record_task_result", fake_record)
    monkeypatch.setattr(
        fallback,
        "collect_fund_nav_fallback_akshare",
        lambda **kw: {
            "rows": 25100,
            "funds": 25100,
            "dates": ["2026-12-08"],
            "open_rows": 23400,
            "exchange_rows": 1700,
            "affected_codes": ["000001.OF"],
        },
    )
    monkeypatch.setattr(fallback, "extend_nav_adj_incremental", lambda **kw: {"fast_rows": 1, "full_recalc_funds": 0, "full_recalc_rows": 0})

    res = scheduler.run_daily_update(
        as_of=date(2026, 12, 9), skip_metrics=True, engine=MagicMock(),
    )

    # Tushare halted immediately after 1st failure (etf_daily NOT called!)
    etf_mock.assert_not_called()
    assert res["status"] == "degraded"
    assert res["degraded"] is True
    assert res["fallback_used"] is True
    assert res["nav_rows"] == 25100

    # Both `m7_tushare_health` and `m7_sched_daily` recorded explicit non-silent 'degraded' status
    by_task = {t: (st, rows, err) for t, _k, st, rows, err in recorded_tasks}
    assert by_task[fallback.HEALTH_TASK_NAME][0] == "degraded"
    health_payload = json.loads(by_task[fallback.HEALTH_TASK_NAME][2])
    assert health_payload["category"] == "auth"
    assert health_payload["fallback_active"] is True
    assert health_payload["fallback_rows"] == 25100
    assert by_task[fallback.SCHED_DAILY_TASK][0] == "degraded"


def test_daily_update_recovery_clears_degraded_status(monkeypatch):
    recorded_tasks: list[tuple[str, str, str, int | None, str | None]] = []

    def fake_record(task, key, *, status, rows, error, started_at, finished_at, engine=None):
        recorded_tasks.append((task, key, status, rows, error))

    monkeypatch.setattr(scheduler, "_load_open_dates_and_last_nav", lambda eng, d: (date(2026, 12, 8), [date(2026, 12, 8), date(2026, 12, 9)]))
    monkeypatch.setattr(scheduler.nav, "collect_fund_nav_daily", lambda *a, **kw: {"ok": 2, "failed_count": 0, "rows": 50000})
    monkeypatch.setattr(scheduler.market, "collect_etf_daily_by_date", lambda *a, **kw: {"ok": 2, "failed_count": 0, "rows": 4200})
    monkeypatch.setattr(scheduler.market, "collect_index_daily_codes", lambda *a, **kw: {"rows": 20})
    monkeypatch.setattr(scheduler.market, "collect_index_global_codes", lambda *a, **kw: {"rows": 10})
    monkeypatch.setattr(scheduler.market, "collect_shibor", lambda *a, **kw: {"rows": 16})
    monkeypatch.setattr(scheduler.nav, "collect_fund_dividends_by_date", lambda *a, **kw: {"rows": 14, "failed_count": 0})
    monkeypatch.setattr(scheduler.market, "collect_ak_cbond_new_composite", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_ndx_sina", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_gov_yield_curve", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.money_yield, "collect_money_yield_daily", lambda **kw: {"rows": 550, "ok": 1})
    monkeypatch.setattr(fallback, "_read_existing_health_payload", lambda eng: ("degraded", {"degraded_since": "2026-12-09T10:00:00+00:00"}))
    monkeypatch.setattr(fallback, "record_task_result", fake_record)
    monkeypatch.setattr(scheduler, "record_task_result", fake_record)
    monkeypatch.setattr(fallback, "extend_nav_adj_incremental", lambda **kw: {"fast_rows": 50000, "full_recalc_funds": 0, "full_recalc_rows": 0})
    monkeypatch.setattr(scheduler.etf_premium, "calculate_etf_premium_discount", lambda **kw: {"rows": 4000})

    res = scheduler.run_daily_update(
        as_of=date(2026, 12, 9), skip_metrics=True, engine=MagicMock(),
    )
    assert res["status"] == "ok"
    assert res["tushare_ok"] is True
    by_task = {t: (st, rows, err) for t, _k, st, rows, err in recorded_tasks}
    assert by_task[fallback.HEALTH_TASK_NAME][0] == "ok"
    hp = json.loads(by_task[fallback.HEALTH_TASK_NAME][2])
    assert hp["degraded"] is False
    assert hp["recovered_from"] == "degraded"


# ---------------------------------------------------------------------------
# 6. Deployment artifact & documentation integrity checks
# ---------------------------------------------------------------------------


def test_deployment_files_and_readme_meet_m7_requirements():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    entrypoint = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")

    # Dockerfile: Linux python 3.11, non-root user, LF normalization, entrypoint
    assert "FROM python:3.11-slim" in dockerfile
    assert "USER appuser" in dockerfile
    assert "requirements.txt" in dockerfile
    assert "entrypoint.sh" in dockerfile
    assert "APScheduler" in reqs and "starlette" in reqs and "uvicorn" in reqs

    # docker-compose.yml: exact 3 services (postgres, collector, dashboard), data/raw + pg_data volumes, no superuser postgres
    for svc in ("postgres:", "collector:", "dashboard:"):
        assert svc in compose
    assert "./data/raw:/app/data/raw" in compose
    assert "pg_data:/var/lib/postgresql/data" in compose
    assert "POSTGRES_USER: ${PG_USER:-fund_quant}" in compose
    assert "service_healthy" in compose
    assert "alembic upgrade head" in entrypoint
    assert ".env" in dockerignore

    # No hardcoded secret values in deployment files
    for txt in (dockerfile, compose, entrypoint, readme):
        assert not re.search(r"TUSHARE_TOKEN=[A-Za-z0-9]{20,}", txt)
        assert not re.search(r"PG_PASSWORD=[A-Za-z0-9!@#$%^&*_]{8,}", txt)

    # Dual healthcheck supports both FinBase v3 (`/api/health`) and Streamlit (`/_stcore/health`)
    assert "/api/health" in compose and "/_stcore/health" in compose
    assert "ca-certificates" in dockerfile and "libstdc++6" in dockerfile

    # README covers deployment, token rotation, pg_dump + data/raw migration, fallback
    for kw in ("docker compose", "TUSHARE_TOKEN", "pg_dump", "pg_restore", "data/raw", "AkShare", "APScheduler"):
        assert kw in readme
    # Guard against PostgreSQL's unsupported `pg_restore -j N < file` stdin parallel restore bug
    assert not re.search(r"pg_restore[^\n#]*-j\s+\d+[^\n#]*<", readme)


def test_akshare_fallback_survives_single_feed_failure(monkeypatch):
    code6_info = {"000001": [("000001.OF", "O", "L")]}
    open_raw = pd.DataFrame([{
        "基金代码": "000001",
        "2026-12-08-单位净值": "1.0440",
        "2026-12-08-累计净值": "3.6170",
    }])

    def fake_call(api, **kw):
        if api == "fund_open_nav_em":
            return open_raw
        raise ConnectionError("exchange feed temporarily down")

    monkeypatch.setattr(fallback, "_load_code6_info", lambda eng: code6_info)
    monkeypatch.setattr(fallback.akc, "call", fake_call)
    monkeypatch.setattr(fallback, "upsert_akshare_nav", lambda df, engine=None: len(df))

    res = fallback.collect_fund_nav_fallback_akshare(record_checkpoint=False, engine=MagicMock())
    assert res["rows"] == 1
    assert res["open_rows"] == 1
    assert res["exchange_rows"] == 0
    assert len(res["feed_warnings"]) == 1


def test_daily_update_preserves_tushare_nav_when_later_etf_step_degrades(monkeypatch):
    recorded_tasks: list[tuple[str, str, str, int | None, str | None]] = []

    def fake_record(task, key, *, status, rows, error, started_at, finished_at, engine=None):
        recorded_tasks.append((task, key, status, rows, error))

    fb_mock = MagicMock()
    monkeypatch.setattr(scheduler, "_load_open_dates_and_last_nav", lambda eng, d: (date(2026, 12, 8), [date(2026, 12, 8), date(2026, 12, 9)]))
    monkeypatch.setattr(scheduler.nav, "collect_fund_nav_daily", lambda *a, **kw: {"ok": 2, "failed_count": 0, "rows": 48000})
    monkeypatch.setattr(scheduler.market, "collect_etf_daily_by_date", MagicMock(side_effect=TimeoutError("Read timed out")))
    monkeypatch.setattr(scheduler.market, "collect_ak_cbond_new_composite", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_ndx_sina", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.market, "collect_ak_gov_yield_curve", lambda **kw: {"rows": 1, "ok": 1})
    monkeypatch.setattr(scheduler.money_yield, "collect_money_yield_daily", lambda **kw: {"rows": 550, "ok": 1})
    monkeypatch.setattr(fallback, "_read_existing_health_payload", lambda eng: ("ok", {}))
    monkeypatch.setattr(fallback, "record_task_result", fake_record)
    monkeypatch.setattr(scheduler, "record_task_result", fake_record)
    monkeypatch.setattr(fallback, "collect_fund_nav_fallback_akshare", fb_mock)
    monkeypatch.setattr(fallback, "extend_nav_adj_incremental", lambda **kw: {"fast_rows": 48000, "full_recalc_funds": 0, "full_recalc_rows": 0})

    res = scheduler.run_daily_update(as_of=date(2026, 12, 9), skip_metrics=True, engine=MagicMock())
    fb_mock.assert_not_called()
    assert res["status"] == "degraded"
    assert res["nav_rows"] == 48000


@pytest.mark.parametrize("div_failed", [False, True])
def test_weekly_update_recomputes_nav_adj_for_recent_dividends(monkeypatch, div_failed):
    recalc_calls: list[list[str]] = []

    class _FakeConn:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def execute(self, sql, params=None):
            s = str(sql)
            m = MagicMock()
            if "fund_dividend" in s:
                m.fetchall.return_value = [("000001.OF",)]
            else:
                m.fetchall.return_value = [("161725.SZ",)]
            return m

    fake_eng = MagicMock()
    fake_eng.connect.return_value = _FakeConn()

    monkeypatch.setattr(scheduler.master, "collect_trade_calendar", lambda: 10)
    monkeypatch.setattr(scheduler.master, "collect_fund_company", lambda: 5)
    monkeypatch.setattr(scheduler.master, "collect_fund_list", lambda **kw: 100)
    monkeypatch.setattr(
        scheduler.nav, "collect_fund_dividends_by_date",
        lambda **kw: {"rows": 0 if div_failed else 12, "failed_count": int(div_failed)},
    )
    monkeypatch.setattr(scheduler.master, "collect_fund_managers_incremental", lambda **kw: 8)
    monkeypatch.setattr(scheduler.master, "collect_stock_basic", lambda **kw: 5000)
    monkeypatch.setattr(scheduler.market, "collect_shibor_lpr", lambda **kw: {"rows": 6, "failed_count": 0})
    monkeypatch.setattr(scheduler.nav, "collect_fund_splits_market", lambda **kw: {"rows": 3})
    monkeypatch.setattr(scheduler.m3_meta, "compute_main_codes", lambda e: {})
    monkeypatch.setattr(scheduler.m3_meta, "compute_person_keys", lambda e: {})
    monkeypatch.setattr(scheduler.m3_meta, "build_fund_code_lineage", lambda e: {})
    monkeypatch.setattr(scheduler.reports, "seed_tushare_operating_fees", lambda e: 0)
    monkeypatch.setattr(fallback, "_read_existing_health_payload", lambda eng: ("ok", {}))
    monkeypatch.setattr(fallback, "record_task_result", lambda *a, **kw: None)
    monkeypatch.setattr(scheduler, "record_task_result", lambda *a, **kw: None)
    monkeypatch.setattr(
        scheduler.nav_adj,
        "calculate_nav_adj_all",
        lambda **kw: (recalc_calls.append(list(kw["codes"])), {"rows": 500})[1],
    )

    res = scheduler.run_weekly_update(as_of=date(2026, 12, 13), engine=fake_eng)
    assert res["status"] == ("degraded" if div_failed else "ok")
    assert bool(res["warnings"]) is div_failed
    assert recalc_calls == [["000001.OF", "161725.SZ"]]
    assert res["steps"]["nav_adj_corp_actions"] == {"funds": 2, "rows": 500}


def test_daily_same_date_money_change_rebuilds_snapshot(monkeypatch):
    d = date(2026, 12, 9)
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    latest, dirty = MagicMock(), MagicMock()
    latest.scalar.return_value = d
    dirty.scalar.return_value = True
    conn.execute.side_effect = [latest, dirty]
    monkeypatch.setattr(scheduler, "_load_open_dates_and_last_nav", lambda *a: (d, [d]))

    for module, name in [
        (scheduler.nav, "collect_fund_nav_daily"),
        (scheduler.market, "collect_etf_daily_by_date"),
        (scheduler.market, "collect_index_daily_codes"),
        (scheduler.market, "collect_index_global_codes"),
        (scheduler.market, "collect_shibor"),
        (scheduler.nav, "collect_fund_dividends_by_date"),
        (scheduler.market, "collect_ak_cbond_new_composite"),
        (scheduler.market, "collect_ak_ndx_sina"),
        (scheduler.market, "collect_ak_gov_yield_curve"),
    ]:
        monkeypatch.setattr(module, name, lambda *a, **kw: {"ok": 1, "rows": 0})
    monkeypatch.setattr(scheduler.money_yield, "collect_money_yield_daily", lambda **kw: {"ok": 1, "rows": 8})
    monkeypatch.setattr(fallback, "record_tushare_ok", MagicMock())
    monkeypatch.setattr(scheduler, "record_task_result", MagicMock())
    calc = MagicMock(return_value={"metrics_rows_upserted": 10})
    monkeypatch.setattr(scheduler.metrics, "calculate_m5_metrics_all", calc)
    prune = MagicMock(return_value={"kept": ["2026-12-09"], "deleted": [], "rows_deleted": 0})
    monkeypatch.setattr(scheduler.metrics, "prune_metrics_snapshots", prune)

    result = scheduler.run_daily_update(as_of=d, engine=engine, skip_metrics=False)
    assert result["steps"]["m5_metrics"]["rows"] == 10
    prune.assert_called_once()
    calc.assert_called_once_with(end_date=d, engine=engine)


# ---------------------------------------------------------------------------
# 7. Money-market official 7-day annualized yield collector & M5/M6 merge
# ---------------------------------------------------------------------------


def test_normalize_ak_money_info_pair_merges_and_filters_dates():
    from fund_quant.collect import money_yield

    y7 = pd.DataFrame([
        {"净值日期": "2026-12-07", "7日年化收益率": "0.880"},
        {"净值日期": "2026-12-08", "7日年化收益率": 0.885},
        {"净值日期": "2026-12-09", "7日年化收益率": "0.887"},
        {"净值日期": "2026-12-09", "7日年化收益率": "0.888"},  # duplicate keeps last
        {"净值日期": "bad-date", "7日年化收益率": "1.000"},
    ])
    inc = pd.DataFrame([
        {"净值日期": "2026-12-08", "每万份收益": 0.2141},
        {"净值日期": "2026-12-09", "每万份收益": "0.2149"},
        {"净值日期": "2026-12-10", "每万份收益": "0.2155"},  # only income_per_10k present
    ])

    df = money_yield.normalize_ak_money_info_pair("004939.OF", y7, inc, min_date=date(2026, 12, 8))
    assert list(df["yield_date"]) == [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]
    assert df.loc[0, "yield_7d_pct"] == pytest.approx(0.885)
    assert df.loc[0, "income_per_10k"] == pytest.approx(0.2141)
    assert df.loc[1, "yield_7d_pct"] == pytest.approx(0.888)
    assert df.loc[1, "income_per_10k"] == pytest.approx(0.2149)
    assert pd.isna(df.loc[2, "yield_7d_pct"])
    assert df.loc[2, "income_per_10k"] == pytest.approx(0.2155)
    assert (df["source"] == "akshare").all()
    assert (df["api"] == "fund_open_fund_info_em").all()


def test_normalize_ak_money_daily_em_df_strips_percent_and_matches_code6():
    from fund_quant.collect import money_yield

    raw = pd.DataFrame([
        {
            "基金代码": "675032",
            "基金简称": "测试货币B",
            "2026-12-09-万份收益": "0.4188",
            "2026-12-09-7日年化%": "1.7010%",
            "2026-12-08-万份收益": "0.9738",
            "2026-12-08-7日年化%": "1.6080%",
        },
        {
            "基金代码": "007869",
            "基金简称": "浮动净值货基",
            "2026-12-09-万份收益": "---",
            "2026-12-09-7日年化%": "---",
            "2026-12-08-万份收益": "---",
            "2026-12-08-7日年化%": "---",
        },
        {
            "基金代码": "999999",
            "基金简称": "未知基金",
            "2026-12-09-万份收益": "0.2000",
            "2026-12-09-7日年化%": "1.0000%",
        },
    ])
    cmap = {"675032": "675032.OF", "007869": "007869.OF"}
    df, stats = money_yield.normalize_ak_money_daily_em_df(raw, cmap)
    assert stats["unmatched_code6"] == 1
    assert stats["date_cols"] == ["2026-12-08", "2026-12-09"]
    assert len(df) == 2
    assert list(df["yield_date"]) == [date(2026, 12, 8), date(2026, 12, 9)]
    assert df.loc[1, "yield_7d_pct"] == pytest.approx(1.7010)
    assert df.loc[1, "income_per_10k"] == pytest.approx(0.4188)
    assert (df["api"] == "fund_money_yield_em").all()


def test_is_no_money_yield_error_classifies_js_vs_network():
    from fund_quant.collect import money_yield

    class JSEvalException(Exception):
        pass

    assert money_yield._is_no_money_yield_error(JSEvalException("Data_sevenDaysYearIncome is not defined")) is True
    assert money_yield._is_no_money_yield_error(ValueError("没有“7日年化收益率”指标")) is True
    assert money_yield._is_no_money_yield_error(ConnectionError("RemoteDisconnected")) is False
    assert money_yield._is_no_money_yield_error(TimeoutError("Read timed out")) is False


def test_merge_money_7d_series_and_m5_m6_integration():
    import numpy as np
    from fund_quant.calc import metrics
    from fund_quant.dashboard.transforms import merge_money_7d_frames

    # Derived series stops on 2026-06-12; official AkShare overlaps on 06-12 and extends to 12-09
    d0 = date(2026, 6, 10)
    d1 = date(2026, 6, 12)
    d2 = date(2026, 12, 9)
    der_o = np.asarray([d0.toordinal(), d1.toordinal()], dtype=np.int64)
    der_v = np.asarray([0.0100, 0.0101], dtype=np.float64)
    off_o = np.asarray([d1.toordinal(), d2.toordinal()], dtype=np.int64)
    off_v = np.asarray([0.01014, 0.00887], dtype=np.float64)

    mo, mv = metrics.merge_money_7d_series(der_o, der_v, off_o, off_v)
    assert [date.fromordinal(int(x)) for x in mo] == [d0, d1, d2]
    # Official wins on overlapping d1; derived preserved on d0; official extends to d2
    assert mv[0] == pytest.approx(0.0100)
    assert mv[1] == pytest.approx(0.01014)
    assert mv[2] == pytest.approx(0.00887)

    # M6 merge_money_7d_frames converts official % -> decimal ratio identically
    der_df = pd.DataFrame({"nav_date": [d0, d1], "y7d": [0.0100, 0.0101]})
    off_df = pd.DataFrame({"yield_date": [d1, d2], "yield_7d_pct": [1.014, 0.887]})
    mdf = merge_money_7d_frames(der_df, off_df)
    assert list(mdf["nav_date"]) == [d0, d1, d2]
    assert list(mdf["y7d"]) == pytest.approx([0.0100, 0.01014, 0.00887])

    # M5 compute_fund_windows works even when fund_nav is empty (brand-new money fund only in fund_money_yield)
    days = [date(2026, 11, 1) + pd.Timedelta(days=i) for i in range(39)]
    days_d = [d.date() if hasattr(d, "date") else d for d in days]
    off_ords = np.asarray([d.toordinal() for d in days_d], dtype=np.int64)
    off_vals = np.full(len(days_d), 0.012, dtype=np.float64)
    off_vals[-1] = 0.00887
    cfg = metrics.MetricsConfig()
    rows = metrics.compute_fund_windows(
        "999001.OF",
        np.empty(0, dtype=np.int64),
        np.empty(0, dtype=np.float64),
        end_date=date(2026, 12, 9),
        found_date=date(2026, 10, 15),
        fund_type="货币型",
        invest_type="货币市场型",
        name="新发货币A",
        is_money=True,
        rf_ords=np.empty(0, dtype=np.int64),
        rf_rates_pct=np.empty(0, dtype=np.float64),
        bmk_map={},
        desc=metrics._empty_desc(),
        cfg=cfg,
        params_dict=cfg.to_dict(),
        official_y_ords=off_ords,
        official_y_vals=off_vals,
    )
    by_w = {r["window"]: r for r in rows}
    assert by_w["1m"]["is_complete"] is True
    assert by_w["1m"]["is_stale"] is False
    assert by_w["1m"]["as_of_nav_date"] == date(2026, 12, 9)
    assert by_w["1m"]["money_7d_yield_latest"] == pytest.approx(0.00887)
    assert by_w["1y"]["is_complete"] is False

    # Yearly return for brand-new money fund
    yrows = metrics.compute_yearly_returns_for_fund(
        "999001.OF",
        np.empty(0, dtype=np.int64),
        np.empty(0, dtype=np.float64),
        is_money=True,
        peer_group="货币型|货币市场型",
        as_of_date=date(2026, 12, 9),
        cfg=cfg,
        official_y_ords=off_ords,
        official_y_vals=off_vals,
    )
    assert len(yrows) == 1
    assert yrows[0]["year"] == 2026
    assert yrows[0]["end_date"] == date(2026, 12, 9)


def test_prepare_manager_rows_handles_all_null_end_date_and_invalid_order():
    from fund_quant.collect.master import _prepare_manager_rows

    # Regression test for 2026-12-13 weekly crash: all-NULL end_date caused
    # `TypeError: Cannot compare NaT with datetime.date object`
    raw_all_null_end = pd.DataFrame([
        {"ts_code": "000001.OF", "name": "张三", "ann_date": "20261212", "begin_date": "20261212", "end_date": None},
        {"ts_code": "000002.OF", "name": "李四", "ann_date": "20261212", "begin_date": None, "end_date": None},
    ])
    out = _prepare_manager_rows(raw_all_null_end)
    assert len(out) == 2
    assert set(out["ts_code"]) == {"000001.OF", "000002.OF"}

    # Mixed valid & inverted begin_date > end_date must drop ONLY the inverted row
    raw_mixed = pd.DataFrame([
        {"ts_code": "000001.OF", "name": "正常", "ann_date": "20261212", "begin_date": "20240101", "end_date": "20261201"},
        {"ts_code": "000002.OF", "name": "倒挂", "ann_date": "20261212", "begin_date": "20261201", "end_date": "20240101"},
        {"ts_code": "000003.OF", "name": "在任", "ann_date": "20261212", "begin_date": "20250101", "end_date": None},
    ])
    out2 = _prepare_manager_rows(raw_mixed)
    assert list(out2["ts_code"]) == ["000001.OF", "000003.OF"]


def test_prepare_stock_basic_rows_a_and_hk():
    from fund_quant.collect.master import _prepare_stock_basic_rows

    a_raw = pd.DataFrame([
        {"ts_code": "600519.SH", "symbol": "600519", "name": "贵州茅台", "industry": "白酒", "market": "主板", "list_status": "L", "list_date": "20010827", "delist_date": None},
    ])
    hk_raw = pd.DataFrame([
        {"ts_code": "00700.HK", "name": "腾讯控股", "market": "主板", "list_status": "L", "list_date": "20040616", "delist_date": None},
    ])
    a_df = _prepare_stock_basic_rows(a_raw, is_hk=False)
    hk_df = _prepare_stock_basic_rows(hk_raw, is_hk=True)
    assert a_df.iloc[0]["ts_code"] == "600519.SH"
    assert a_df.iloc[0]["name"] == "贵州茅台"
    assert hk_df.iloc[0]["symbol"] == "00700"
    assert hk_df.iloc[0]["market"] == "港股主板"


def test_young_money_fund_as_of_nav_date_and_unreliable_descriptive_rows():
    import numpy as np
    from fund_quant.calc import metrics

    cfg = metrics.MetricsConfig()
    # Young money fund whose Tushare fund_nav froze at 2026-06-12, while AkShare fund_money_yield is at 2026-12-11
    nav_days = [date(2026, 2, 1) + pd.Timedelta(days=i) for i in range(132)]
    nav_o = np.asarray([(d.date() if hasattr(d, "date") else d).toordinal() for d in nav_days], dtype=np.int64)
    nav_v = np.linspace(1.0, 1.005, len(nav_o), dtype=np.float64)
    off_days = [date(2026, 2, 1) + pd.Timedelta(days=i) for i in range(314)]
    off_o = np.asarray([(d.date() if hasattr(d, "date") else d).toordinal() for d in off_days], dtype=np.int64)
    off_v = np.full(len(off_o), 0.011, dtype=np.float64)

    rows = metrics.compute_fund_windows(
        "026088.OF", nav_o, nav_v,
        end_date=date(2026, 12, 11), found_date=date(2026, 1, 15),
        fund_type="货币型", invest_type="货币市场型", name="测试次新货币",
        is_money=True, rf_ords=np.empty(0, dtype=np.int64), rf_rates_pct=np.empty(0, dtype=np.float64),
        bmk_map={}, desc=metrics._empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
        official_y_ords=off_o, official_y_vals=off_v,
    )
    by_w = {r["window"]: r for r in rows}
    assert by_w["1y"]["is_complete"] is False
    assert by_w["1y"]["as_of_nav_date"] == date(2026, 12, 11)

    # Unreliable non-money fund descriptive-only rows preserve scale/fees/top10 while keeping all returns NULL
    desc = {**metrics._empty_desc(), "latest_net_asset": 18500000000.0, "total_fee_rate_pct": 0.6, "top10_holding_ratio": 0.35}
    u_rows = metrics.build_unreliable_descriptive_rows(
        "510880.SH",
        end_date=date(2026, 12, 11),
        last_raw_nav_date=date(2026, 12, 11),
        fund_type="股票型", invest_type="被动指数型", name="华泰柏瑞上证红利ETF",
        desc=desc, cfg=cfg, params_dict=cfg.to_dict(),
    )
    assert len(u_rows) == 10
    assert all(r["is_complete"] is False for r in u_rows)
    assert all(r["total_return"] is None and r["sharpe"] is None and r["peer_rank"] is None for r in u_rows)
    assert all(r["latest_net_asset"] == 18500000000.0 and r["as_of_nav_date"] == date(2026, 12, 11) for r in u_rows)


def test_morning_catchup_anchors_to_yesterday_and_pid_lock_prevents_duplicates(monkeypatch, tmp_path):
    captured: list[date | None] = []
    monkeypatch.setattr(
        scheduler,
        "run_daily_update",
        lambda **kw: (captured.append(kw.get("as_of")), {"status": "ok", "as_of": str(kw.get("as_of"))})[1],
    )
    res = scheduler.run_morning_catchup(dry_run=True)
    assert res["status"] == "ok"
    assert len(captured) == 1 and isinstance(captured[0], date)
    assert captured[0] == datetime.now(scheduler.ZoneInfo(scheduler.settings.tz)).date() - scheduler.timedelta(days=1)

    # Exclusive OS PID lock prevents duplicate daemon instances in the same log dir
    fh, lock_path = scheduler._acquire_pid_lock(tmp_path)
    try:
        assert lock_path.is_file()
        with pytest.raises(RuntimeError, match="already running"):
            scheduler._acquire_pid_lock(tmp_path)
    finally:
        scheduler._release_pid_lock(fh)
    # Re-acquiring succeeds cleanly after release
    fh2, _ = scheduler._acquire_pid_lock(tmp_path)
    scheduler._release_pid_lock(fh2)
