"""Offline unit tests for Milestone 4 (zero DB / zero network required)."""
from __future__ import annotations

import gzip
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from fund_quant.calc.etf_premium import compute_premium_discount_df
from fund_quant.collect import market


def test_normalize_index_basic_maps_desc_and_dates():
    df = pd.DataFrame([
        {
            "ts_code": "000300.SH", "name": "沪深300", "market": "SSE",
            "publisher": "中证指数", "category": "规模指数",
            "base_date": "20041231", "base_point": 1000.0, "list_date": "20050408",
            "desc": "沪深两市大盘蓝筹",
        },
        {
            "ts_code": "000300.SH", "name": "沪深300-dup", "market": "SSE",
            "publisher": "中证指数", "category": "规模指数",
            "base_date": "20041231", "base_point": 1000.0, "list_date": "20050408",
            "desc": "更新版",
        },
        {"ts_code": "  ", "name": "blank"},
    ])
    out = market.normalize_index_basic_df(df)
    assert len(out) == 1
    row = out.iloc[0]
    assert row["ts_code"] == "000300.SH"
    assert row["name"] == "沪深300-dup"
    assert row["description"] == "更新版"
    assert row["base_date"] == date(2004, 12, 31)
    assert row["list_date"] == date(2005, 4, 8)
    assert row["exp_date"] is None
    assert row["source"] == "tushare"


def test_normalize_index_daily_and_global_preserve_units_and_swing():
    df_dom = pd.DataFrame([
        {
            "ts_code": "000300.SH", "trade_date": "20261202",
            "open": 4000.1, "high": 4020.5, "low": 3990.0, "close": 4015.25,
            "pre_close": 4000.0, "change": 15.25, "pct_chg": 0.3813,
            "vol": 123456.0, "amount": 987654.32,
        }
    ])
    dom = market.normalize_index_daily_df(df_dom)
    assert len(dom) == 1
    assert dom.iloc[0]["trade_date"] == date(2026, 12, 2)
    assert dom.iloc[0]["vol_unit"] == "手"
    assert dom.iloc[0]["amount_unit"] == "千元"
    assert dom.iloc[0]["api"] == "index_daily"
    assert dom.iloc[0]["swing"] is None

    df_glb = pd.DataFrame([
        {
            "ts_code": "SPX", "trade_date": "20261201",
            "open": 6000.0, "close": 6050.5, "high": 6060.0, "low": 5995.0,
            "pre_close": 6010.0, "change": 40.5, "pct_chg": 0.6739, "swing": 1.08, "vol": None,
        }
    ])
    glb = market.normalize_index_global_df(df_glb)
    assert len(glb) == 1
    assert glb.iloc[0]["api"] == "index_global"
    assert glb.iloc[0]["swing"] == pytest.approx(1.08)
    assert glb.iloc[0]["amount"] is None
    assert glb.iloc[0]["vol_unit"] is None


def test_normalize_sina_ndx_and_cbond_handle_str_and_date():
    df_sina = pd.DataFrame([
        {"date": "2026-12-04", "open": 26100.0, "high": 26300.0, "low": 26050.0,
         "close": 26250.5, "volume": 500000000, "amount": 1985760000000},
        {"date": date(2026, 12, 7), "open": 26565.4, "high": 26635.7, "low": 26342.6,
         "close": 26454.18, "volume": 540628597, "amount": 0},
    ])
    ndx = market.normalize_sina_us_index_df(df_sina, ts_code="NDX")
    assert list(ndx["trade_date"]) == [date(2026, 12, 4), date(2026, 12, 7)]
    assert ndx.iloc[0]["source"] == "akshare"
    assert ndx.iloc[0]["api"] == "index_us_daily_sina"
    assert ndx.iloc[0]["vol_unit"] == "股"
    assert ndx.iloc[0]["amount_unit"] == "美元"
    # Raw source table must not fabricate pct_chg
    assert ndx["pct_chg"].isna().all()

    df_cb = pd.DataFrame([
        {"date": date(2002, 1, 4), "value": 99.9731},
        {"date": "2026-12-07", "value": 258.6215},
        {"date": "2026-12-08", "value": None},
    ])
    cb = market.normalize_cbond_index_df(df_cb)
    assert len(cb) == 2
    assert cb.iloc[0]["ts_code"] == "CBA00101.CS"
    assert cb.iloc[1]["close"] == pytest.approx(258.6215)
    assert cb["open"].isna().all()


def test_normalize_rates_shibor_lpr_and_gov_yield_with_negative_spread():
    sh = market.normalize_shibor_df(pd.DataFrame([
        {"date": "20261202", "on": 1.272, "1w": 1.297, "2w": 1.352, "1m": 1.379,
         "3m": 1.395, "6m": 1.414, "9m": 1.426, "1y": 1.436},
    ]))
    assert len(sh) == 8
    r3m = sh[sh["tenor"] == "3m"].iloc[0]
    assert r3m["rate_type"] == "shibor"
    assert r3m["rate_date"] == date(2026, 12, 2)
    assert r3m["rate"] == pytest.approx(1.395)

    lpr = market.normalize_shibor_lpr_df(pd.DataFrame([
        {"date": "20261120", "1y": 3.0, "5y": 3.5},
        {"date": "20131025", "1y": 5.71, "5y": None},
    ]))
    assert len(lpr) == 3
    assert set(lpr["rate_type"]) == {"lpr"}

    yc = market.normalize_bond_zh_us_yield_df(pd.DataFrame([
        {
            "日期": date(2024, 1, 2),
            "中国国债收益率2年": 2.2462, "中国国债收益率5年": 2.4374,
            "中国国债收益率10年": 2.5601, "中国国债收益率30年": 2.8422,
            "中国国债收益率10年-2年": 0.3139, "中国GDP年增率": float("nan"),
            "美国国债收益率2年": 4.33, "美国国债收益率5年": 3.93,
            "美国国债收益率10年": 3.95, "美国国债收益率30年": 4.08,
            "美国国债收益率10年-2年": -0.38, "美国GDP年增率": float("nan"),
        }
    ]))
    assert len(yc) == 10
    us_spread = yc[(yc["rate_type"] == "us_gov_yield") & (yc["tenor"] == "10y_2y")].iloc[0]
    assert us_spread["rate"] == pytest.approx(-0.38)
    assert us_spread["source"] == "akshare"


def test_merge_fund_daily_and_adj_preserves_suspended_and_unadjusted_days():
    daily = pd.DataFrame([
        {"ts_code": "510300.SH", "trade_date": "20261201", "open": 4.0, "high": 4.1, "low": 3.95,
         "close": 4.05, "pre_close": 4.0, "change": 0.05, "pct_chg": 1.25, "vol": 1000.0, "amount": 405.0},
        {"ts_code": "510300.SH", "trade_date": "20261203", "open": 4.05, "high": 4.08, "low": 4.02,
         "close": 4.06, "pre_close": 4.05, "change": 0.01, "pct_chg": 0.25, "vol": 800.0, "amount": 324.8},
    ])
    adj = pd.DataFrame([
        {"ts_code": "510300.SH", "trade_date": "20261201", "adj_factor": 1.25},
        {"ts_code": "510300.SH", "trade_date": "20261202", "adj_factor": 1.25},  # suspended day
    ])
    m = market.merge_fund_daily_and_adj(daily, adj)
    assert len(m) == 3
    by_d = {r["trade_date"]: r for _, r in m.iterrows()}
    # Day 1: both quote and adj_factor
    assert bool(by_d[date(2026, 12, 1)]["has_quote"]) is True
    assert by_d[date(2026, 12, 1)]["adj_factor"] == pytest.approx(1.25)
    # Day 2: suspended/adj-only day
    assert bool(by_d[date(2026, 12, 2)]["has_quote"]) is False
    assert pd.isna(by_d[date(2026, 12, 2)]["close"])
    assert by_d[date(2026, 12, 2)]["adj_factor"] == pytest.approx(1.25)
    # Day 3: quote missing adj_factor
    assert bool(by_d[date(2026, 12, 3)]["has_quote"]) is True
    assert pd.isna(by_d[date(2026, 12, 3)]["adj_factor"])


def test_compute_premium_discount_exact_decimal_and_guards():
    etf_df = pd.DataFrame([
        # +0.5% premium
        {"ts_code": "510300.SH", "trade_date": date(2026, 12, 1), "close": Decimal("4.020000"),
         "adj_factor": Decimal("1.500000"), "has_quote": True},
        # -2.0% discount
        {"ts_code": "510300.SH", "trade_date": date(2026, 12, 2), "close": Decimal("3.920000"),
         "adj_factor": None, "has_quote": True},
        # suspended row: must be skipped
        {"ts_code": "510300.SH", "trade_date": date(2026, 12, 3), "close": Decimal("4.000000"),
         "adj_factor": Decimal("1.5"), "has_quote": False},
        # extreme +50% outlier (e.g. QDII/LOF hype): retained & flagged is_outlier=True
        {"ts_code": "161129.SZ", "trade_date": date(2026, 12, 1), "close": Decimal("1.500000"),
         "adj_factor": Decimal("1.0"), "has_quote": True},
        # 100x money-ETF scale mismatch: retained & flagged is_outlier=True
        {"ts_code": "511990.SH", "trade_date": date(2026, 12, 1), "close": Decimal("100.005000"),
         "adj_factor": Decimal("1.0"), "has_quote": True},
        # unit_nav <= 0 guard: must be skipped
        {"ts_code": "150001.SZ", "trade_date": date(2026, 12, 1), "close": Decimal("0.500000"),
         "adj_factor": Decimal("1.0"), "has_quote": True},
        # close <= 0 guard: must be skipped
        {"ts_code": "150002.SZ", "trade_date": date(2026, 12, 1), "close": Decimal("0.000000"),
         "adj_factor": Decimal("1.0"), "has_quote": True},
    ])
    nav_df = pd.DataFrame([
        {"ts_code": "510300.SH", "nav_date": date(2026, 12, 1), "unit_nav": Decimal("4.000000")},
        {"ts_code": "510300.SH", "nav_date": date(2026, 12, 2), "unit_nav": Decimal("4.000000")},
        {"ts_code": "510300.SH", "nav_date": date(2026, 12, 3), "unit_nav": Decimal("4.000000")},
        {"ts_code": "161129.SZ", "nav_date": date(2026, 12, 1), "unit_nav": Decimal("1.000000")},
        {"ts_code": "511990.SH", "nav_date": date(2026, 12, 1), "unit_nav": Decimal("1.000000")},
        {"ts_code": "150001.SZ", "nav_date": date(2026, 12, 1), "unit_nav": Decimal("0.000000")},
        {"ts_code": "150002.SZ", "nav_date": date(2026, 12, 1), "unit_nav": Decimal("1.000000")},
    ])
    out = compute_premium_discount_df(etf_df, nav_df, calc_version="v1")
    assert len(out) == 4
    by_k = {(r["ts_code"], r["trade_date"]): r for _, r in out.iterrows()}

    r1 = by_k[("510300.SH", date(2026, 12, 1))]
    assert r1["premium_rate"] == Decimal("0.00500000")
    assert r1["adj_close"] == Decimal("6.030000")
    assert bool(r1["is_outlier"]) is False
    assert r1["calc_version"] == "v1"

    r2 = by_k[("510300.SH", date(2026, 12, 2))]
    assert r2["premium_rate"] == Decimal("-0.02000000")
    assert r2["adj_close"] is None
    assert bool(r2["is_outlier"]) is False

    r3 = by_k[("161129.SZ", date(2026, 12, 1))]
    assert r3["premium_rate"] == Decimal("0.50000000")
    assert bool(r3["is_outlier"]) is True

    r4 = by_k[("511990.SH", date(2026, 12, 1))]
    assert r4["premium_rate"] == Decimal("99.00500000")
    assert bool(r4["is_outlier"]) is True

    # Negative midpoint rounding: half away from zero (matches PostgreSQL round(numeric, 8))
    neg_out = compute_premium_discount_df(
        pd.DataFrame([{"ts_code": "510300.SH", "trade_date": date(2026, 12, 4),
                       "close": Decimal("199999999"), "has_quote": True}]),
        pd.DataFrame([{"ts_code": "510300.SH", "nav_date": date(2026, 12, 4),
                       "unit_nav": Decimal("200000000")}]),
    )
    # (199999999 / 200000000) - 1 = -0.000000005 -> -0.00000001
    assert neg_out.iloc[0]["premium_rate"] == Decimal("-0.00000001")


def test_null_ts_code_filtered_out_in_normalizers():
    d = pd.DataFrame([
        {"ts_code": None, "trade_date": "20261202", "close": 1.0},
        {"ts_code": float("nan"), "trade_date": "20261202", "close": 1.0},
        {"ts_code": "000300.SH", "trade_date": "20261202", "close": 4000.0},
    ])
    assert list(market.normalize_index_basic_df(d)["ts_code"]) == ["000300.SH"]
    assert list(market.normalize_index_daily_df(d)["ts_code"]) == ["000300.SH"]
    m = market.merge_fund_daily_and_adj(d, pd.DataFrame([
        {"ts_code": None, "trade_date": "20261202", "adj_factor": 1.0},
        {"ts_code": "000300.SH", "trade_date": "20261202", "adj_factor": 1.2},
    ]))
    assert list(m["ts_code"]) == ["000300.SH"]


def test_read_raw_archive_roundtrip(tmp_path: Path):
    p = tmp_path / "sample.json.gz"
    payload = {
        "api": "shibor",
        "params": {"start_date": "20260101"},
        "fetched_at": "2026-12-08T15:00:00",
        "columns": ["date", "3m"],
        "data": [["20261202", 1.395]],
    }
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh)
    meta, df = market.read_raw_archive(p)
    assert meta["api"] == "shibor"
    assert meta["params"] == {"start_date": "20260101"}
    assert len(df) == 1
    assert df.iloc[0]["3m"] == pytest.approx(1.395)


def test_collect_etf_daily_by_date_preserves_existing_cols_on_partial_day(monkeypatch):
    """Per-fund partial-day publish: quote cols and adj_factor upsert separately in one tx."""
    from contextlib import contextmanager

    captured: list[tuple[list[str], list[str]]] = []

    class _FakeEngine:
        @contextmanager
        def begin(self):
            yield object()

    def fake_query(api: str, paged: bool = False, **kw):
        assert paged is True
        if api == "fund_daily":
            return pd.DataFrame([
                {"ts_code": "510300.SH", "trade_date": kw["trade_date"], "close": 4.05,
                 "open": 4.0, "high": 4.1, "low": 3.99, "pre_close": 4.0,
                 "change": 0.05, "pct_chg": 1.25, "vol": 100.0, "amount": 40.5},
                {"ts_code": "510050.SH", "trade_date": kw["trade_date"], "close": 3.00,
                 "open": 2.98, "high": 3.01, "low": 2.97, "pre_close": 2.99,
                 "change": 0.01, "pct_chg": 0.33, "vol": 50.0, "amount": 15.0},
            ])
        # Partial fund_adj: 510300 missing (must NOT null existing factor), 159915 suspended (must NOT null quote)
        return pd.DataFrame([
            {"ts_code": "510050.SH", "trade_date": kw["trade_date"], "adj_factor": 1.45},
            {"ts_code": "159915.SZ", "trade_date": kw["trade_date"], "adj_factor": 1.00},
        ])

    def fake_upsert(table, df, conflict_cols, **kw):
        assert kw.get("conn") is not None
        captured.append((sorted(df["ts_code"].tolist()), list(df.columns)))
        return len(df)

    def fake_run_resumable(task, keys, fn, **kw):
        rows = sum(fn(k) for k in keys)
        return {"task": task, "ok": len(keys), "failed": [], "rows": rows}

    monkeypatch.setattr(market, "get_engine", lambda: _FakeEngine())
    monkeypatch.setattr(market.tsc, "query", fake_query)
    monkeypatch.setattr(market, "upsert", fake_upsert)
    monkeypatch.setattr(market, "run_resumable", fake_run_resumable)

    res = market.collect_etf_daily_by_date(["20261208"])
    assert res["ok"] == 1
    assert res["rows"] == 3  # 3 distinct (ts_code, trade_date) keys
    assert len(captured) == 2
    # Pass 1: quote columns only (no adj_factor)
    assert captured[0][0] == ["510050.SH", "510300.SH"]
    assert "adj_factor" not in captured[0][1]
    assert "close" in captured[0][1] and "has_quote" in captured[0][1]
    # Pass 2: adj_factor column only (no close / has_quote)
    assert captured[1][0] == ["159915.SZ", "510050.SH"]
    assert captured[1][1] == ["ts_code", "trade_date", "adj_factor", "source"]
