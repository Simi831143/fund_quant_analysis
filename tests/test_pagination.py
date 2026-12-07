"""Unit tests for Tushare pagination and silent-truncation warnings (P0 6.1)."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pytest

from fund_quant.sources import tushare_client as tsc


@pytest.fixture
def mock_io(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(tsc, "_archive", lambda api, params, df: tmp_path / "raw.json.gz")
    monkeypatch.setattr(tsc, "_log", lambda *a, **kw: None)


def test_per_api_page_limits_configured():
    assert tsc.get_page_limit("fund_share") == 3000
    assert tsc.get_page_limit("fund_adj") == 2000
    assert tsc.get_page_limit("shibor") == 2000
    assert tsc.get_page_limit("fund_nav") == 8000
    assert tsc.get_page_limit("fund_basic") == 5000


def test_paged_query_fetches_all_pages_for_3000_cap_api(monkeypatch, mock_io, caplog):
    total_rows = 3544
    full_df = pd.DataFrame({"ts_code": ["510300.SH"] * total_rows, "idx": list(range(total_rows))})
    calls = []

    def fake_call(api, **params):
        calls.append((api, params))
        off = params.get("offset", 0)
        lim = params.get("limit", 3000)
        return full_df.iloc[off:off + lim].copy()

    monkeypatch.setattr(tsc, "_call", fake_call)
    with caplog.at_level(logging.WARNING, logger=tsc.__name__):
        out = tsc.query("fund_share", paged=True, ts_code="510300.SH")

    assert len(out) == total_rows
    assert calls == [
        ("fund_share", {"ts_code": "510300.SH", "offset": 0, "limit": 3000}),
        ("fund_share", {"ts_code": "510300.SH", "offset": 3000, "limit": 3000}),
    ]
    assert any("exact page_size=3000" in r.message for r in caplog.records)


def test_non_paged_warns_when_hitting_page_limit(monkeypatch, mock_io, caplog):
    def fake_call(api, **params):
        return pd.DataFrame({"x": range(2000)})

    monkeypatch.setattr(tsc, "_call", fake_call)
    with caplog.at_level(logging.WARNING, logger=tsc.__name__):
        out = tsc.query("fund_adj", paged=False, ts_code="510300.SH")

    assert len(out) == 2000
    assert any("may be truncated" in r.message for r in caplog.records)


def test_paged_warns_when_unconfigured_api_hits_suspicious_round_cap(monkeypatch, mock_io, caplog):
    def fake_call(api, **params):
        # Simulate an unknown API whose server cap (1000) is smaller than requested page_size (5000)
        return pd.DataFrame({"x": range(1000)})

    monkeypatch.setattr(tsc, "_call", fake_call)
    with caplog.at_level(logging.WARNING, logger=tsc.__name__):
        out = tsc.query("some_new_api", paged=True, page_size=5000)

    assert len(out) == 1000
    assert any("suspicious round row count=1000" in r.message for r in caplog.records)


def test_paged_caps_requested_limit_above_server_cap(monkeypatch, mock_io, caplog):
    seen_limits = []

    def fake_call(api, **params):
        seen_limits.append(params["limit"])
        return pd.DataFrame({"x": range(10)})

    monkeypatch.setattr(tsc, "_call", fake_call)
    with caplog.at_level(logging.WARNING, logger=tsc.__name__):
        tsc.query("fund_share", paged=True, page_size=50000, ts_code="510300.SH")

    assert seen_limits == [3000]
    assert any("exceeds probed server cap=3000" in r.message for r in caplog.records)
