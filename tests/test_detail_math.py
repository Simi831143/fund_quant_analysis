"""Offline deterministic unit tests for single-fund investor detail math (`detail_math.py`)."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from fund_quant.dashboard.detail_math import (
    build_nav_history_rows,
    compute_bond_holdings_diff,
    compute_manager_tenure_returns,
    compute_ordinary_dca_returns,
    enrich_dividends_with_100k_est,
    manager_stint_key,
)


def test_build_nav_history_rows_uses_adj_nav_and_attaches_events():
    nav_df = pd.DataFrame({
        "nav_date": [date(2026, 9, 17), date(2026, 9, 18), date(2026, 9, 19)],
        "unit_nav": [1.0412, 1.0115, 1.0125],
        "accum_nav": [1.0412, 1.0415, 1.0425],
        "adj_nav": [1.0412, 1.0415, 1.04253],
    })
    divs_df = pd.DataFrame({"ex_date": [date(2026, 9, 18)], "div_cash": [0.03]})
    splits_df = pd.DataFrame({"split_date": [date(2026, 9, 19)], "split_ratio": [2.0]})

    rows = build_nav_history_rows(nav_df, divs_df=divs_df, splits_df=splits_df)
    assert [r["date"] for r in rows] == ["2026-09-19", "2026-09-18", "2026-09-17"]
    # Ex-dividend day reflects true positive adj return (~+0.0288%), NOT fake -2.85% unit drop!
    ex_row = rows[1]
    assert ex_row["div_cash"] == pytest.approx(0.03)
    assert ex_row["ret_basis"] == "adj"
    assert ex_row["daily_return_pct"] == pytest.approx((1.0415 / 1.0412 - 1.0) * 100.0, abs=1e-3)
    assert rows[0]["split_ratio"] == pytest.approx(2.0)
    assert rows[2]["daily_return_pct"] is None

    # adj_unreliable falls back to unit_nav and nulls adj_nav
    rows_unrel = build_nav_history_rows(nav_df, is_adj_unreliable=True)
    assert rows_unrel[1]["adj_nav"] is None
    assert rows_unrel[1]["ret_basis"] == "unit"
    assert rows_unrel[1]["daily_return_pct"] < 0


def test_build_nav_history_rows_money_fund_precedence():
    nav_df = pd.DataFrame({
        "nav_date": [date(2026, 12, 1) + timedelta(days=i) for i in range(10)],
        "adj_nav_src": [1.0 + i * 0.00005 for i in range(10)],
    })
    money_df = pd.DataFrame({
        "yield_date": [date(2026, 12, 10), date(2026, 12, 9)],
        "yield_7d_pct": [0.741, 0.755],
        "income_per_10k": [0.1999, 0.2013],
    })
    rows = build_nav_history_rows(nav_df, money_df=money_df, is_money=True)
    assert rows[0]["date"] == "2026-12-10"
    assert rows[0]["source"] == "official"
    assert rows[0]["yield_7d_pct"] == pytest.approx(0.741)
    assert rows[0]["income_per_10k"] == pytest.approx(0.1999)
    # Earlier dates without official record fall back to derived 7d yield
    assert any(r["source"] == "derived" and r["income_per_10k"] is None for r in rows)


def test_compute_ordinary_dca_returns_deterministic_arithmetic():
    # Linearly rising NAV over 400 days: lump-sum must beat monthly DCA; 5y is incomplete
    start = date(2025, 11, 1)
    dates = [start + timedelta(days=i) for i in range(410)]
    navs = [1.0 + i * 0.0005 for i in range(410)]
    as_of = dates[-1]
    res = compute_ordinary_dca_returns(dates, navs, as_of)
    by_w = {r["window"]: r for r in res}

    assert by_w["1m"]["is_complete"] is True
    assert by_w["1m"]["cadence"] == "weekly"
    assert by_w["1m"]["periods"] >= 4
    assert by_w["1y"]["is_complete"] is True
    assert by_w["1y"]["cadence"] == "monthly"
    assert by_w["1y"]["periods"] == 12
    assert 0 < by_w["1y"]["dca_return"] < by_w["1y"]["lump_return"]
    assert by_w["1y"]["diff_return"] == pytest.approx(
        by_w["1y"]["dca_return"] - by_w["1y"]["lump_return"], abs=1e-6,
    )
    assert by_w["5y"]["is_complete"] is False
    assert by_w["5y"]["dca_return"] is None


def test_compute_manager_tenure_returns_stints_and_mdd():
    nav_df = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 6, 30), date(2025, 1, 2), date(2026, 1, 2)],
        "adj_nav": [1.0, 0.90, 1.10, 1.21],
    })
    mgr_df = pd.DataFrame([
        {"name": "张三", "begin_date": date(2024, 1, 1), "end_date": None},
        {"name": "李四", "begin_date": date(2024, 1, 2), "end_date": date(2024, 6, 30)},
    ])
    res = compute_manager_tenure_returns(mgr_df, nav_df, as_of_date=date(2026, 1, 2))
    k1 = manager_stint_key("张三", date(2024, 1, 1), None)
    k2 = manager_stint_key("李四", date(2024, 1, 2), date(2024, 6, 30))
    assert res[k1]["tenure_return"] == pytest.approx(0.21, abs=1e-5)
    assert res[k1]["tenure_ann_return"] == pytest.approx(0.10, abs=1e-3)
    assert res[k1]["tenure_mdd"] == pytest.approx(-0.10, abs=1e-5)
    assert res[k2]["tenure_return"] == pytest.approx(-0.10, abs=1e-5)
    assert res[k2]["tenure_ann_return"] is None  # < 365 days


def test_compute_bond_holdings_diff_and_top5_sum():
    curr = [
        {"end_date": "2026-09-30", "bond_code": "250218", "bond_name": "25国开18", "nav_ratio": 48.04},
        {"end_date": "2026-09-30", "bond_code": "260203", "bond_name": "26国开03", "nav_ratio": 33.27},
        {"end_date": "2026-09-30", "bond_code": "220220", "bond_name": "22国开20", "nav_ratio": 2.56},
    ]
    prev = [
        {"end_date": "2026-06-30", "bond_code": "260203", "bond_name": "26国开03", "nav_ratio": 55.83},
        {"end_date": "2026-06-30", "bond_code": "220220", "bond_name": "22国开20", "nav_ratio": 3.53},
    ]
    rows, meta = compute_bond_holdings_diff(curr, prev)
    assert rows[0]["diff_status"] == "new"
    assert rows[1]["diff_status"] == "down"
    assert rows[1]["delta_ratio_pct"] == pytest.approx(-22.56, abs=1e-2)
    assert rows[2]["delta_ratio_pct"] == pytest.approx(-0.97, abs=1e-2)
    assert meta["top5_sum_pct"] == pytest.approx(83.87, abs=1e-2)
    assert meta["new_count"] == 1
    assert meta["down_count"] == 2


def test_enrich_dividends_with_100k_est_matches_exact_formula():
    nav_df = pd.DataFrame({
        "nav_date": [date(2024, 9, 13), date(2024, 9, 18)],
        "unit_nav": [1.0412, 1.0115],
    })
    divs = [{"ex_date": "2024-09-18", "div_cash": 0.03}]
    out = enrich_dividends_with_100k_est(divs, nav_df)
    assert out[0]["per_10_cash"] == pytest.approx(0.3000)
    assert out[0]["ex_unit_nav"] == pytest.approx(1.0115)
    assert out[0]["est_100k_cash"] == pytest.approx(2965.89, abs=0.01)
