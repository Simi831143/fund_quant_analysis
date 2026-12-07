"""Unit tests for M2 data quality validation rules (including C1 rules)."""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from fund_quant.calc.nav_adj import MarketCrowdIndex
from fund_quant.calc.validate_m2 import classify_pre_inception_nav, validate_single_fund


def _cal(n_days: int = 30):
    days = []
    d = date(2024, 1, 2)
    while len(days) < n_days:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days, {dt: i for i, dt in enumerate(days)}


def test_adj_ret_mismatch_and_jump_and_accum_rules():
    cal, idx = _cal(10)
    meta = {
        "name": "测试债券基金A",
        "fund_type": "债券型",
        "invest_type": "纯债型",
        "sub_type": "契约型开放式",
        "market": "O",
        "status": "L",
        "found_date": date(2020, 1, 1),
        "purc_startdate": date(2020, 2, 1),
        "delist_date": None,
        "benchmark": "中债综合指数",
    }
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "unit_nav": [1.0000, 1.0010, 1.0500, 1.0510],    # +4.9% jump on Jan 4 (>3% bond thr, no event)
        "accum_nav": [1.0000, 1.0010, 1.1500, 1.1510],   # +0.10 unexplained accum_nav jump on Jan 4
        "adj_nav_src": [1.0000, 1.0010, 1.0400, 1.0410], # differs from calc adj_nav (1.0500) on Jan 4
    })
    adj = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "adj_nav": [1.0000, 1.0010, 1.0500, 1.0510],
    })
    issues = validate_single_fund(
        "TESTB.OF", meta, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx
    )
    rules = {(i["rule"], i["date"]) for i in issues}
    assert ("adj_nav_ret_mismatch", date(2024, 1, 4)) in rules
    assert ("nav_jump_without_event", date(2024, 1, 4)) in rules
    assert ("accum_nav_mismatch", date(2024, 1, 4)) in rules
    assert ("accum_nav_mismatch", date(2024, 1, 5)) not in rules


def test_jump_suppressed_on_split_date():
    cal, idx = _cal(10)
    meta = {
        "name": "测试股票基金",
        "fund_type": "股票型",
        "invest_type": "指数型",
        "sub_type": "契约型开放式",
        "market": "O",
        "status": "L",
        "found_date": date(2020, 1, 1),
        "purc_startdate": date(2020, 2, 1),
        "delist_date": None,
        "benchmark": "沪深300",
    }
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3)],
        "unit_nav": [1.5000, 1.0000],
        "accum_nav": [1.5000, 1.5000],
        "adj_nav_src": [1.5000, 1.5000],
    })
    adj = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3)],
        "adj_nav": [1.5000, 1.5000],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 1, 3)],
        "split_ratio": [1.5],
    })
    issues = validate_single_fund("TESTS.OF", meta, nav, adj, pd.DataFrame(), splits, cal, idx)
    rules = {i["rule"] for i in issues}
    assert "nav_jump_without_event" not in rules
    assert "adj_nav_ret_mismatch" not in rules


def test_missing_nav_distinguishes_daily_vs_qdii():
    cal, idx = _cal(10)
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 8), date(2024, 1, 9)],
        "unit_nav": [1.0, 1.0, 1.0, 1.0],
        "accum_nav": [1.0, 1.0, 1.0, 1.0],
        "adj_nav_src": [1.0, 1.0, 1.0, 1.0],
    })
    adj = pd.DataFrame({"nav_date": nav["nav_date"], "adj_nav": [1.0, 1.0, 1.0, 1.0]})
    base_meta = {
        "fund_type": "股票型",
        "invest_type": "主动",
        "sub_type": "契约型开放式",
        "market": "O",
        "status": "L",
        "found_date": date(2020, 1, 1),
        "purc_startdate": date(2020, 2, 1),
        "delist_date": None,
        "benchmark": "",
    }
    daily_issues = validate_single_fund(
        "DAILY.OF", {**base_meta, "name": "普通股票A"}, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx
    )
    assert any(i["rule"] == "missing_nav_daily" and i["date"] == date(2024, 1, 4) for i in daily_issues)

    qdii_issues = validate_single_fund(
        "QDII.OF", {**base_meta, "name": "纳斯达克100(QDII)"}, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx
    )
    assert not any(i["rule"].startswith("missing_nav") for i in qdii_issues)


def test_c1_live_fund_nav_stale_by_frequency_and_adj_self_jump():
    cal, idx = _cal(25)
    ref_d = cal[-1]  # 25th trading day
    nav = pd.DataFrame({
        "nav_date": [cal[0], cal[1]],  # lags ref_d by 23 trading days
        "unit_nav": [1.0000, 1.5000],
        "accum_nav": [1.0000, 1.5000],
        "adj_nav_src": [1.0000, 1.0100],
    })
    adj = pd.DataFrame({
        "nav_date": [cal[0], cal[1]],
        "adj_nav": [1.0000, 1.5000],  # +50% calc vs +1% src -> triggers adj_self_jump!
    })
    # Daily equity fund -> stale (>10 td) + adj_self_jump
    meta_eq = {
        "name": "普通权益", "fund_type": "股票型", "invest_type": "主动", "sub_type": "契约型开放式",
        "market": "O", "status": "L", "found_date": date(2020, 1, 1), "purc_startdate": date(2020, 2, 1),
        "delist_date": None, "benchmark": "",
    }
    iss_eq = validate_single_fund(
        "STALE.OF", meta_eq, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx, market_ref_date=ref_d
    )
    assert any(i["rule"] == "live_fund_nav_stale" and "freq=daily" in i["detail"] for i in iss_eq)
    assert any(i["rule"] == "adj_self_jump" and i["date"] == cal[1] for i in iss_eq)

    # Periodic exchange C-REIT -> 23 trading days lag is NOT stale (threshold 150 td)
    meta_reit = {**meta_eq, "name": "某高速公路REIT", "fund_type": "REITs", "market": "E"}
    iss_reit = validate_single_fund(
        "508001.SH", meta_reit, nav, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), cal, idx, market_ref_date=ref_d
    )
    assert not any(i["rule"] == "live_fund_nav_stale" for i in iss_reit)

    # Money fund -> stale (>10 td) with freq=money
    meta_mny = {**meta_eq, "name": "测试货币A", "fund_type": "货币型"}
    iss_mny = validate_single_fund(
        "MNY.OF", meta_mny, nav, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), cal, idx, market_ref_date=ref_d
    )
    assert any(i["rule"] == "live_fund_nav_stale" and "freq=money" in i["detail"] for i in iss_mny)


def test_p5_nav_jump_matches_shifted_split_effective_date():
    """P5: When split_date=T shifts to effective date T+1, T+1 jump must NOT trigger nav_jump_without_event,
    while an unrelated jump on T (when split actually happened on T+1) IS flagged.
    """
    cal, idx = _cal(10)
    meta = {
        "name": "测试黄金ETF",
        "fund_type": "股票型",
        "invest_type": "被动指数型",
        "sub_type": "契约型开放式",
        "market": "E",
        "status": "L",
        "found_date": date(2020, 1, 1),
        "purc_startdate": date(2020, 2, 1),
        "delist_date": None,
        "benchmark": "",
    }
    # Case 1: Flat on T (Jan 3), 4.15x reverse-split jump on T+1 (Jan 4) matching ratio=0.24063079
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "unit_nav": [0.9981, 0.9978, 4.0716, 4.0189],
        "accum_nav": [0.9981, 0.9978, 0.9798, 0.9671],
        "adj_nav_src": [0.9981, 0.9978, 0.979752, 0.967071],
    })
    adj = pd.DataFrame({
        "nav_date": nav["nav_date"],
        "adj_nav": [0.9981, 0.9978, 0.979752, 0.967071],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 1, 3)],
        "split_ratio": [0.24063079],
    })
    issues = validate_single_fund("518890.SH", meta, nav, adj, pd.DataFrame(), splits, cal, idx)
    jump_dates = {i["date"] for i in issues if i["rule"] == "nav_jump_without_event"}
    assert date(2024, 1, 4) not in jump_dates

    # Case 2: Unrelated +25% jump on T (Jan 3) while split actually executes on T+1 (Jan 4)
    nav2 = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [1.0000, 1.2500, 5.1947],  # Jan 3: +25% (>15% thr); Jan 4: 1.25 / 0.24063079 = 5.1947
        "accum_nav": [1.0000, 1.2500, 1.2500],
        "adj_nav_src": [1.0000, 1.2500, 1.2500],
    })
    adj2 = pd.DataFrame({"nav_date": nav2["nav_date"], "adj_nav": [1.0000, 1.2500, 1.2500]})
    issues2 = validate_single_fund("518890.SH", meta, nav2, adj2, pd.DataFrame(), splits, cal, idx)
    jump_dates2 = {i["date"] for i in issues2 if i["rule"] == "nav_jump_without_event"}
    assert date(2024, 1, 3) in jump_dates2
    assert date(2024, 1, 4) not in jump_dates2


def test_q2_nav_spike_closes_10_to_15_pct_equity_blind_spot():
    """Q2: A 12% single-day equity V-reversal falls below the 15% single-day `nav_jump` threshold,
    so `validate_single_fund` must catch it via `nav_spike`.
    """
    cal, idx = _cal(10)
    meta = {
        "name": "测试创业板指数A", "fund_type": "股票型", "invest_type": "被动指数型",
        "sub_type": "契约型开放式", "market": "O", "status": "L",
        "found_date": date(2020, 1, 1), "purc_startdate": date(2020, 2, 1),
        "delist_date": None, "benchmark": "",
    }
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "unit_nav": [1.0000, 1.1250, 1.0040, 1.0060],  # +12.5% then -10.76%, net +0.4% < 20%*10.76%
        "accum_nav": [1.0000, 1.1250, 1.0040, 1.0060],
        "adj_nav_src": [1.0000, 1.1250, 1.0040, 1.0060],
    })
    adj = pd.DataFrame({"nav_date": nav["nav_date"], "adj_nav": [None] * 4})
    issues = validate_single_fund("SPIKE_EQ.OF", meta, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx)
    rules = {(i["rule"], i["date"]) for i in issues}
    assert ("nav_spike", date(2024, 1, 3)) in rules
    assert ("nav_jump_without_event", date(2024, 1, 3)) not in rules  # confirms why 15% nav_jump missed it


def test_q3_nav_level_shift_detected_in_validate():
    """Q3: `validate_single_fund` logs `nav_level_shift` when non-null adj_nav jumps > fund-type threshold."""
    cal, idx = _cal(10)
    meta = {
        "name": "测试纯债C", "fund_type": "债券型", "invest_type": "纯债型",
        "sub_type": "契约型开放式", "market": "O", "status": "L",
        "found_date": date(2020, 1, 1), "purc_startdate": date(2020, 2, 1),
        "delist_date": None, "benchmark": "",
    }
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [1.0000, 1.1200, 1.1210],
        "accum_nav": [1.0000, 1.1200, 1.1210],
        "adj_nav_src": [1.0000, 1.1200, 1.1210],
    })
    adj = pd.DataFrame({"nav_date": nav["nav_date"], "adj_nav": [1.0000, 1.1200, 1.1210]})
    issues = validate_single_fund("BOND_LS.OF", meta, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx)
    assert any(i["rule"] == "nav_level_shift" and i["date"] == date(2024, 1, 3) for i in issues)


def test_q4_pre_inception_nav_classification():
    """Q4: Deterministic classification of pre-inception NAV rows into 3 buckets + validate_single_fund emit."""
    # Bucket 1: code_reuse_or_reset (multi-year gap, mirrors 161022.OF)
    r1 = classify_pre_inception_nav(
        "161022.OF", date(2024, 1, 31), date(2014, 1, 2), date(2021, 1, 13),
        1717, 2.2380, date(2024, 1, 31), 1.0000,
    )
    assert r1["rule"] == "pre_inception_nav"
    assert "category=code_reuse_or_reset" in r1["detail"]
    assert "sub=gap_gt30d_code_reuse" in r1["detail"]

    # Bucket 2: transformation_date (continuous across found_date, mirrors 161725.SZ)
    r2 = classify_pre_inception_nav(
        "161725.SZ", date(2021, 1, 1), date(2015, 5, 29), date(2020, 12, 31),
        1366, 1.4266, date(2021, 1, 4), 1.4734, has_sibling=True,
    )
    assert "category=transformation_date" in r2["detail"]
    assert "sub=structured_or_lof_conversion" in r2["detail"]

    # Bucket 3: pre_found_1to7d (1-day par 1.0 placeholder)
    r3 = classify_pre_inception_nav(
        "020001.OF", date(2024, 6, 5), date(2024, 6, 4), date(2024, 6, 4),
        1, 1.0000, date(2024, 6, 5), 1.0001,
    )
    assert "category=pre_found_1to7d" in r3["detail"]
    assert "sub=1d_par_1.0" in r3["detail"]

    # Also verify validate_single_fund emits pre_inception_nav automatically
    cal, idx = _cal(10)
    meta = {
        "name": "测试转型基金", "fund_type": "股票型", "invest_type": "指数",
        "sub_type": "契约型开放式", "market": "O", "status": "L",
        "found_date": date(2024, 1, 4), "purc_startdate": date(2024, 1, 5),
        "delist_date": None, "benchmark": "", "has_sibling": False,
    }
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "unit_nav": [1.0000, 1.0010, 1.0020],
        "accum_nav": [1.0000, 1.0010, 1.0020],
        "adj_nav_src": [1.0000, 1.0010, 1.0020],
    })
    adj = pd.DataFrame({"nav_date": nav["nav_date"], "adj_nav": [1.0000, 1.0010, 1.0020]})
    issues = validate_single_fund("PRE1D.OF", meta, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx)
    assert any(
        i["rule"] == "pre_inception_nav" and "category=pre_found_1to7d" in i["detail"]
        for i in issues
    )


def test_fix3_validate_single_fund_market_crowd_exemption():
    """M2-fix3 §1.3: `validate_single_fund` shares `MarketCrowdIndex` with `nav_adj` and emits `market_move_exempt`."""
    cal, idx = _cal(10)
    d0, d1, d2, d3 = cal[0], cal[1], cal[2], cal[3]
    meta = {
        "name": "测试创业板A", "fund_type": "股票型", "invest_type": "指数",
        "sub_type": "契约型开放式", "market": "O", "status": "L",
        "found_date": date(2020, 1, 1), "purc_startdate": date(2020, 2, 1),
        "delist_date": None, "benchmark": "",
    }
    nav = pd.DataFrame({
        "nav_date": [d0, d1, d2, d3],
        "unit_nav": [1.0000, 1.1200, 0.9968, 1.0020],
        "accum_nav": [1.0000, 1.1200, 0.9968, 1.0020],
        "adj_nav_src": [1.0000, 1.1200, 0.9968, 1.0020],
    })
    adj = pd.DataFrame({"nav_date": nav["nav_date"], "adj_nav": nav["unit_nav"]})
    ci = MarketCrowdIndex.from_date_returns([(d1, 0.12)] * 41 + [(d2, -0.11)] * 41)
    issues = validate_single_fund("MKT_VAL.OF", meta, nav, adj, pd.DataFrame(), pd.DataFrame(), cal, idx, crowd_index=ci)
    assert any(i["rule"] == "market_move_exempt" and i["date"] == d1 for i in issues)
    assert not any(i["rule"] == "nav_spike" for i in issues)
