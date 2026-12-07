"""Unit tests for reinvestment-adjusted NAV calculation (`compute_fund_nav_adj_v2`)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

import pandas as pd

from fund_quant.calc.nav_adj import (
    CALC_VERSION_V2,
    MARKET_CROWD_MIN,
    MarketCrowdIndex,
    compute_fund_nav_adj,
    compute_fund_nav_adj_v2,
    deduplicate_dividends,
    is_structured_subshare,
)
from fund_quant.collect.nav import _parse_cf_em_df


def _q6(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def test_no_events_identity():
    nav = pd.DataFrame({
        "ts_code": ["000001.OF"] * 3,
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0500"), Decimal("1.0200")],
    })
    out = compute_fund_nav_adj(nav)
    assert list(out.columns) == ["ts_code", "nav_date", "calc_version", "adj_factor", "adj_nav"]
    assert all(out["calc_version"] == CALC_VERSION_V2)
    assert list(out["adj_factor"]) == [Decimal("1.0000000000")] * 3
    assert list(out["adj_nav"]) == [Decimal("1.000000"), Decimal("1.050000"), Decimal("1.020000")]


def test_dividends_and_splits_hand_calculated():
    """Hand-crafted 6-day sequence with dividends, ignored 预案, split (1.5), and reverse split (0.5)."""
    nav = pd.DataFrame({
        "ts_code": ["TEST.OF"] * 6,
        "nav_date": [
            date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4),
            date(2024, 1, 5), date(2024, 1, 8), date(2024, 1, 9),
        ],
        "unit_nav": [
            Decimal("1.0000"), Decimal("1.2000"), Decimal("1.1000"),
            Decimal("0.8000"), Decimal("1.6000"), Decimal("1.5000"),
        ],
    })
    divs = pd.DataFrame({
        "record_date": [date(2024, 1, 4), date(2024, 1, 4), date(2024, 1, 4), date(2024, 1, 9)],
        "ex_date": [date(2024, 1, 4), date(2024, 1, 4), date(2024, 1, 4), date(2024, 1, 9)],
        "div_cash": [Decimal("0.10"), Decimal("0.10"), Decimal("0.50"), Decimal("0.20")],
        "div_proc": ["实施", "实施", "预案", "实施"],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 1, 5), date(2024, 1, 8)],
        "split_ratio": [Decimal("1.5"), Decimal("0.5")],
    })

    out, issues, unreliable = compute_fund_nav_adj_v2(nav, divs, splits)
    assert not unreliable
    assert issues == []

    f3 = Decimal("12") / Decimal("11")
    f4 = Decimal("18") / Decimal("11")
    f5 = Decimal("9") / Decimal("11")
    f6 = Decimal("51") / Decimal("55")
    expected_adj = [
        _q6(Decimal("1.0000")),
        _q6(Decimal("1.2000")),
        _q6(Decimal("1.1000") * f3),
        _q6(Decimal("0.8000") * f4),
        _q6(Decimal("1.6000") * f5),
        _q6(Decimal("1.5000") * f6),
    ]
    assert list(out["adj_nav"]) == expected_adj


def test_event_on_weekend_anchors_to_next_nav_date():
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 5), date(2024, 1, 8)],  # Fri, Mon
        "unit_nav": [Decimal("1.5000"), Decimal("1.0000")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 1, 6)],
        "split_ratio": [Decimal("1.5")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits)
    assert not unreliable
    assert not any(i["rule"] in ("split_date_shifted", "split_unmatched") for i in issues)
    assert list(out["adj_nav"]) == [Decimal("1.500000"), Decimal("1.500000")]


def test_events_before_or_on_first_nav_date_ignored():
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 10), date(2024, 1, 11)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0100")],
    })
    divs = pd.DataFrame({
        "ex_date": [date(2024, 1, 1), date(2024, 1, 10)],
        "div_cash": [Decimal("0.20"), Decimal("0.10")],
        "div_proc": ["实施", "实施"],
    })
    out = compute_fund_nav_adj(nav, div_df=divs)
    assert list(out["adj_factor"]) == [Decimal("1.0000000000"), Decimal("1.0000000000")]
    assert list(out["adj_nav"]) == [Decimal("1.000000"), Decimal("1.010000")]


def test_net_ex_date_preferred_over_ex_date():
    nav = pd.DataFrame({
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [Decimal("2.0000"), Decimal("1.8000"), Decimal("1.8000")],
    })
    divs = pd.DataFrame({
        "ex_date": [date(2024, 1, 4)],
        "net_ex_date": [date(2024, 1, 3)],
        "div_cash": [Decimal("0.20")],
        "div_proc": ["实施"],
    })
    out = compute_fund_nav_adj(nav, div_df=divs, use_net_ex_date=True)
    assert list(out["adj_nav"]) == [Decimal("2.000000"), Decimal("2.000000"), Decimal("2.000000")]


def test_c3_correction_dividend_same_ex_date_different_amount():
    """C3-1: Correction announcement (same record_date/ex_date, newer ann_date with updated div_cash).
    Mirrors 003406.OF 2020-06-22 (0.013 superseded by 0.017): ONLY 0.017 must be applied.
    """
    nav = pd.DataFrame({
        "ts_code": ["003406.OF"] * 3,
        "nav_date": [date(2020, 6, 19), date(2020, 6, 22), date(2020, 6, 23)],
        "unit_nav": [Decimal("1.0200"), Decimal("1.0030"), Decimal("1.0040")],
        "accum_nav": [Decimal("1.1000"), Decimal("1.1000"), Decimal("1.1010")],
    })
    divs = pd.DataFrame({
        "ann_date": [date(2020, 6, 18), date(2020, 6, 20)],
        "imp_anndate": [date(2020, 6, 18), date(2020, 6, 20)],
        "record_date": [date(2020, 6, 22), date(2020, 6, 22)],
        "ex_date": [date(2020, 6, 22), date(2020, 6, 22)],
        "net_ex_date": [None, date(2020, 6, 22)],
        "div_cash": [Decimal("0.0130"), Decimal("0.0170")],
        "div_proc": ["实施", "实施"],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, divs)
    assert not unreliable
    assert not any(i["rule"] == "dividend_conflict" for i in issues)
    # Only 0.017 applied: 1.0030 * (1 + 0.0170 / 1.0030) = 1.020000 (0% return on flat day!)
    assert list(out["adj_nav"]) == [
        Decimal("1.020000"),
        Decimal("1.020000"),
        _q6(Decimal("1.0040") * (Decimal("1") + Decimal("0.0170") / Decimal("1.0030"))),
    ]


def test_c3_null_net_ex_date_duplicate_different_ex_date():
    """C3-2: Same dividend split across two rows (one with net_ex_date=T, one with net_ex_date=None & ex_date=T+1).
    Mirrors 006939.OF 2021-12-28/29 (0.207): MUST count once on net_ex_date=2021-12-28.
    """
    nav = pd.DataFrame({
        "ts_code": ["006939.OF"] * 3,
        "nav_date": [date(2021, 12, 27), date(2021, 12, 28), date(2021, 12, 29)],
        "unit_nav": [Decimal("1.5070"), Decimal("1.3000"), Decimal("1.3000")],
        "accum_nav": [Decimal("1.5070"), Decimal("1.5070"), Decimal("1.5070")],
    })
    divs = pd.DataFrame({
        "ann_date": [date(2021, 12, 24), date(2021, 12, 24)],
        "imp_anndate": [date(2021, 12, 24), date(2021, 12, 24)],
        "record_date": [date(2021, 12, 28), date(2021, 12, 28)],
        "ex_date": [date(2021, 12, 28), date(2021, 12, 29)],
        "net_ex_date": [date(2021, 12, 28), None],
        "div_cash": [Decimal("0.2070"), Decimal("0.2070")],
        "div_proc": ["实施", "实施"],
    })
    evs = deduplicate_dividends(divs)
    assert len(evs) == 1
    assert evs[0].eff_date == date(2021, 12, 28)
    assert evs[0].div_cash == Decimal("0.2070")

    out, issues, unreliable = compute_fund_nav_adj_v2(nav, divs)
    assert not unreliable
    assert issues == []
    assert list(out["adj_nav"]) == [Decimal("1.507000"), Decimal("1.507000"), Decimal("1.507000")]


def test_c3_dividend_conflict_logged_when_accum_diff_mismatch():
    """Q1: When Delta(accum_nav - unit_nav) disagrees with div_cash, emit `dividend_conflict`
    AND quarantine the entire fund as `adj_unreliable` with NULL adj_factor & adj_nav.
    """
    nav = pd.DataFrame({
        "ts_code": ["BAD_DIV.OF"] * 2,
        "nav_date": [date(2024, 5, 10), date(2024, 5, 13)],
        "unit_nav": [Decimal("1.1000"), Decimal("1.0000")],
        "accum_nav": [Decimal("1.1000"), Decimal("1.0500")],  # delta(accum-unit)=0.05 != div_cash 0.10
    })
    divs = pd.DataFrame({
        "record_date": [date(2024, 5, 13)],
        "ex_date": [date(2024, 5, 13)],
        "net_ex_date": [date(2024, 5, 13)],
        "div_cash": [Decimal("0.1000")],
        "div_proc": ["实施"],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, divs)
    assert unreliable
    assert any(i["rule"] == "dividend_conflict" and i["date"] == date(2024, 5, 13) for i in issues)
    assert any(i["rule"] == "adj_unreliable" and "dividend_conflict" in i["detail"] for i in issues)
    assert len(out) == 2
    assert out["adj_factor"].isna().all()
    assert out["adj_nav"].isna().all()


def test_c3_split_nav_changes_next_day_shifted():
    """C3-3a: Split dated T, but unit_nav jumps by 1/ratio on T+1 (mirrors 518890.SH 2020-09-21/22)."""
    nav = pd.DataFrame({
        "ts_code": ["518890.SH"] * 4,
        "nav_date": [date(2020, 9, 18), date(2020, 9, 21), date(2020, 9, 22), date(2020, 9, 25)],
        "unit_nav": [Decimal("0.9981"), Decimal("0.9978"), Decimal("4.0716"), Decimal("4.0189")],
        "adj_nav_src": [Decimal("0.9981"), Decimal("0.9978"), Decimal("0.979752"), Decimal("0.967071")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2020, 9, 21)],
        "split_ratio": [Decimal("0.24063079")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits, fund_type="股票型")
    assert not unreliable
    assert any(i["rule"] == "split_date_shifted" and i["date"] == date(2020, 9, 21) for i in issues)
    assert not any(i["rule"] in ("split_unmatched", "adj_self_jump") for i in issues)
    # 2020-09-21 stays 0.997800 (no -76% cliff!), 2020-09-22 becomes 4.0716 * 0.24063079 = 0.979752
    assert out.loc[out["nav_date"] == date(2020, 9, 21), "adj_nav"].iloc[0] == Decimal("0.997800")
    assert out.loc[out["nav_date"] == date(2020, 9, 22), "adj_nav"].iloc[0] == Decimal("0.979752")


def test_c3_split_on_first_nav_date_shifted_to_day2():
    """C3-3b: Split dated on first_nav_date with jump on T+1 (mirrors 511520.SH 2022-08-19/22)."""
    nav = pd.DataFrame({
        "ts_code": ["511520.SH"] * 3,
        "nav_date": [date(2022, 8, 19), date(2022, 8, 22), date(2022, 8, 26)],
        "unit_nav": [Decimal("1.0000"), Decimal("100.0056"), Decimal("100.0072")],
        "adj_nav_src": [Decimal("1.0000"), Decimal("1.000056"), Decimal("1.000072")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2022, 8, 19)],
        "split_ratio": [Decimal("0.01")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits, fund_type="债券型")
    assert not unreliable
    assert any(i["rule"] == "split_date_shifted" and i["date"] == date(2022, 8, 19) for i in issues)
    assert list(out["adj_nav"]) == [Decimal("1.000000"), Decimal("1.000056"), Decimal("1.000072")]


def test_c3_split_unmatched_marks_unreliable_and_nulls_adj():
    """When neither T nor T+1 matches 1/ratio, log split_unmatched + adj_unreliable and emit NULL adj_nav."""
    nav = pd.DataFrame({
        "ts_code": ["UNMATCH.OF"] * 3,
        "nav_date": [date(2024, 3, 1), date(2024, 3, 4), date(2024, 3, 5)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0050"), Decimal("1.0020")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 3, 4)],
        "split_ratio": [Decimal("2.0")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits, fund_type="股票型")
    assert unreliable
    rules = {i["rule"] for i in issues}
    assert "split_unmatched" in rules
    assert "adj_unreliable" in rules
    # 1:1 nav_date alignment preserved, but adj_nav/adj_factor are NULL so broken curve is never emitted
    assert len(out) == 3
    assert out["adj_nav"].isna().all()
    assert out["adj_factor"].isna().all()


def test_c3_blank_ratio_split_preserved_and_flagged():
    """C3-4: Blank-ratio splits are preserved by _parse_cf_em_df as split_ratio=NULL and flagged split_ratio_missing."""
    raw = pd.DataFrame({
        "序号": [1, 2],
        "基金代码": ["000277", "161725"],
        "基金简称": ["博时双月薪债券A", "招商中证白酒"],
        "拆分折算日": [date(2026, 6, 3), date(2020, 8, 26)],
        "拆分类型": ["份额折算", "份额折算"],
        "拆分折算": [None, 1.498173],
    })
    parsed, _, blank_cnt = _parse_cf_em_df(raw, {"000277": ["000277.OF"], "161725": ["161725.SZ"]})
    assert blank_cnt == 1
    assert len(parsed) == 2
    row_null = parsed[parsed["ts_code"] == "000277.OF"].iloc[0]
    assert pd.isna(row_null["split_ratio"])

    nav = pd.DataFrame({
        "ts_code": ["000277.OF"] * 3,
        "nav_date": [date(2026, 6, 2), date(2026, 6, 3), date(2026, 6, 4)],
        "unit_nav": [Decimal("1.0200"), Decimal("1.0000"), Decimal("1.0005")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2026, 6, 3)],
        "split_ratio": [None],
        "raw_ratio": [None],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits, fund_type="债券型")
    assert unreliable
    rules = {i["rule"] for i in issues}
    assert "split_ratio_missing" in rules
    assert "adj_unreliable" in rules
    assert out["adj_nav"].isna().all()


def test_structured_subshare_classification():
    assert is_structured_subshare("150304.SZ", "华安创业板50指数分级-B")
    assert is_structured_subshare("502041.SH", "长盛上证50指数分级-A")
    assert is_structured_subshare("000093.OF", "信诚新双盈分级债券-B")
    assert not is_structured_subshare("161725.SZ", "招商中证白酒指数-A")
    assert not is_structured_subshare("502040.SH", "长盛上证50指数(LOF)")
    assert not is_structured_subshare("150002.SZ", "大成优选封闭")


def test_p4_small_split_flat_nav_rejected_by_proportional_tolerance():
    """P4: ratio=1.10 (|ln r|=0.0953 < 0.15) with flat unit_nav must NOT falsely match."""
    nav = pd.DataFrame({
        "ts_code": ["FLAT110.OF"] * 3,
        "nav_date": [date(2024, 4, 1), date(2024, 4, 2), date(2024, 4, 3)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0000"), Decimal("1.0000")],
        "accum_nav": [Decimal("1.0000"), Decimal("1.0000"), Decimal("1.0000")],
    })
    splits = pd.DataFrame({
        "split_date": [date(2024, 4, 2)],
        "split_ratio": [Decimal("1.10")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, split_df=splits, fund_type="股票型")
    assert unreliable
    rules = {i["rule"] for i in issues}
    assert "split_unmatched" in rules
    assert "adj_unreliable" in rules
    assert out["adj_nav"].isna().all()


def test_p4_small_split_corroborated_by_accum_nav_on_volatile_day():
    """P4: Tiny 0.5% conversion on a -1.5% equity day is corroborated by accum_nav delta,
    whereas an unchanged accum_nav on the same day is rejected.
    """
    splits = pd.DataFrame({
        "split_date": [date(2024, 6, 4)],
        "split_ratio": [Decimal("1.0050")],
    })
    # Genuine split: unit drops -2.0% (-1.5% market - 0.5% split); accum drops -1.5%, so delta(a-u)=+0.0049
    nav_real = pd.DataFrame({
        "ts_code": ["SMALL_OK.SZ"] * 3,
        "nav_date": [date(2024, 6, 3), date(2024, 6, 4), date(2024, 6, 5)],
        "unit_nav": [Decimal("1.0000"), Decimal("0.9800"), Decimal("0.9900")],
        "accum_nav": [Decimal("1.5000"), Decimal("1.4849"), Decimal("1.4949")],
    })
    out_ok, iss_ok, unrel_ok = compute_fund_nav_adj_v2(nav_real, split_df=splits, fund_type="股票型")
    assert not unrel_ok
    assert not any(i["rule"] == "split_unmatched" for i in iss_ok)
    assert out_ok["adj_nav"].notna().all()

    # Fake split: accum drops exact same -0.0200 as unit (delta(a-u)=0) -> must be rejected!
    nav_fake = pd.DataFrame({
        "ts_code": ["SMALL_FAKE.SZ"] * 3,
        "nav_date": [date(2024, 6, 3), date(2024, 6, 4), date(2024, 6, 5)],
        "unit_nav": [Decimal("1.0000"), Decimal("0.9800"), Decimal("0.9900")],
        "accum_nav": [Decimal("1.5000"), Decimal("1.4800"), Decimal("1.4900")],
    })
    out_bad, iss_bad, unrel_bad = compute_fund_nav_adj_v2(nav_fake, split_df=splits, fund_type="股票型")
    assert unrel_bad
    assert any(i["rule"] == "split_unmatched" for i in iss_bad)
    assert out_bad["adj_nav"].isna().all()


def test_p5_money_fund_marked_na_null_adj():
    """P5: Money market funds are N/A for adj_nav: preserve 1:1 rows with NULL adj_factor & adj_nav."""
    nav = pd.DataFrame({
        "ts_code": ["000198.OF"] * 3,
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0000"), Decimal("1.0000")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, fund_type="货币型", fund_name="天弘余额宝货币")
    assert not unreliable
    assert issues == []
    assert len(out) == 3
    assert out["adj_factor"].isna().all()
    assert out["adj_nav"].isna().all()


def test_short_term_wealth_bond_marked_na_null_adj():
    """M2-fix2: Short-term wealth-management bond funds (`短期理财债券型`) use amortized cost and are N/A."""
    nav = pd.DataFrame({
        "ts_code": ["550016.OF"] * 3,
        "nav_date": [date(2016, 1, 4), date(2016, 1, 5), date(2016, 1, 6)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0000"), Decimal("1.0000")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, fund_type="短期理财债券型", fund_name="信诚理财7日盈A")
    assert not unreliable
    assert issues == []
    assert len(out) == 3
    assert out["adj_factor"].isna().all()
    assert out["adj_nav"].isna().all()


def test_q2_nav_spike_marks_unreliable_and_nulls_adj():
    """Q2: Single-day raw unit_nav V-spike (|r1|>10%, |r2|>10%, opposite signs, |r_net|<20%*min)
    flags `nav_spike` + `adj_unreliable` and emits NULL adj_nav (including 10%-15% V-spikes).
    """
    # Case 1: 12% V-reversal (between 10% and 15%, previously missed by equity 15% nav_jump)
    nav_12 = pd.DataFrame({
        "ts_code": ["SPIKE12.OF"] * 4,
        "nav_date": [date(2024, 10, 7), date(2024, 10, 8), date(2024, 10, 9), date(2024, 10, 10)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.1250"), Decimal("1.0050"), Decimal("1.0100")],
    })
    out, issues, unreliable = compute_fund_nav_adj_v2(nav_12, fund_type="股票型")
    assert unreliable
    assert any(i["rule"] == "nav_spike" and i["date"] == date(2024, 10, 8) for i in issues)
    assert any(i["rule"] == "adj_unreliable" and "nav_spike" in i["detail"] for i in issues)
    assert not any(i["rule"] == "nav_level_shift" for i in issues)
    assert out["adj_nav"].isna().all()
    assert out["adj_factor"].isna().all()

    # Case 2: Large glitch (mirrors 012061.OF 0.1545 -> 0.9988 -> 0.1543)
    nav_big = pd.DataFrame({
        "ts_code": ["012061.OF"] * 3,
        "nav_date": [date(2021, 8, 2), date(2021, 8, 3), date(2021, 8, 4)],
        "unit_nav": [Decimal("0.1545"), Decimal("0.9988"), Decimal("0.1543")],
    })
    out_b, iss_b, unrel_b = compute_fund_nav_adj_v2(nav_big, fund_type="股票型")
    assert unrel_b
    assert any(i["rule"] == "nav_spike" and i["date"] == date(2021, 8, 3) for i in iss_b)
    assert not any(i["rule"] == "nav_level_shift" for i in iss_b)
    assert out_b["adj_nav"].isna().all()

    # Case 3: Negative case - partial pullback where |r_net| >= 20% * min(|r1|, |r2|) does NOT trigger nav_spike
    nav_ok = pd.DataFrame({
        "ts_code": ["NOSPIKE.OF"] * 3,
        "nav_date": [date(2024, 10, 7), date(2024, 10, 8), date(2024, 10, 9)],
        # r1 = +20%, r2 = -12.5% -> u_next=1.05, r_net = +5% >= 0.20 * 12.5% = 2.5%
        "unit_nav": [Decimal("1.0000"), Decimal("1.2000"), Decimal("1.0500")],
    })
    out_ok, iss_ok, unrel_ok = compute_fund_nav_adj_v2(nav_ok, fund_type="股票型")
    assert not unrel_ok
    assert not any(i["rule"] == "nav_spike" for i in iss_ok)
    assert out_ok["adj_nav"].notna().all()


def test_q3_nav_level_shift_thresholds_by_fund_type():
    """Q3: Permanent adj_nav jump exceeding threshold (bond 8%, REITs 15%, equity/mixed/other 25%)
    marks fund `adj_unreliable` with NULL adj_nav and logs `nav_level_shift`.
    """
    # Bond +10% (>8% threshold) mid-series -> quarantined
    nav_bond = pd.DataFrame({
        "ts_code": ["BOND_JMP.OF"] * 4,
        "nav_date": [date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 9), date(2026, 10, 10)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0010"), Decimal("1.1011"), Decimal("1.1020")],
    })
    out_b, iss_b, unrel_b = compute_fund_nav_adj_v2(nav_bond, fund_type="债券型")
    assert unrel_b
    assert any(i["rule"] == "nav_level_shift" and i["date"] == date(2026, 10, 9) for i in iss_b)
    assert any(i["rule"] == "adj_unreliable" and "nav_level_shift" in i["detail"] for i in iss_b)
    assert out_b["adj_nav"].isna().all()

    # REITs +18% (>15% threshold) -> quarantined; +12% (<=15%) -> reliable
    nav_reit_bad = pd.DataFrame({
        "ts_code": ["508068.SH"] * 2,
        "nav_date": [date(2024, 12, 31), date(2025, 6, 30)],
        "unit_nav": [Decimal("3.0000"), Decimal("3.5400")],
    })
    out_rb, iss_rb, unrel_rb = compute_fund_nav_adj_v2(nav_reit_bad, fund_type="REITs")
    assert unrel_rb
    assert any(i["rule"] == "nav_level_shift" for i in iss_rb)
    assert out_rb["adj_nav"].isna().all()

    # Equity +26% (>25%) mid-series -> quarantined; +20% (<=25%) -> reliable
    nav_eq_bad = pd.DataFrame({
        "ts_code": ["EQ_JMP.OF"] * 4,
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0100"), Decimal("1.2726"), Decimal("1.2750")],
    })
    out_eb, iss_eb, unrel_eb = compute_fund_nav_adj_v2(nav_eq_bad, fund_type="混合型")
    assert unrel_eb
    assert any(i["rule"] == "nav_level_shift" and i["date"] == date(2024, 1, 4) for i in iss_eb)
    assert out_eb["adj_nav"].isna().all()

    nav_eq_ok = pd.DataFrame({
        "ts_code": ["EQ_OK.OF"] * 3,
        "nav_date": [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.2000"), Decimal("1.2100")],
    })
    out_eo, iss_eo, unrel_eo = compute_fund_nav_adj_v2(nav_eq_ok, fund_type="股票型")
    assert not unrel_eo
    assert not any(i["rule"] == "nav_level_shift" for i in iss_eo)
    assert out_eo["adj_nav"].notna().all()


def test_fix3_market_crowd_exempts_spike_when_40_peers_and_isolates_when_2_peers():
    """M2-fix3 §6.1: Same-day 40 peers moving +12% / next day -11% -> exempt (`market_move_exempt`);
    when only 2 peers -> isolated (`nav_spike` + `adj_unreliable` + NULL).
    """
    d0, d1, d2, d3 = date(2024, 9, 30), date(2024, 10, 8), date(2024, 10, 9), date(2024, 10, 10)
    nav = pd.DataFrame({
        "ts_code": ["MKT_EQ.OF"] * 4,
        "nav_date": [d0, d1, d2, d3],
        "unit_nav": [Decimal("1.0000"), Decimal("1.1200"), Decimal("0.9968"), Decimal("1.0050")],
    })
    # 40 peers + self = 41 records on d1 (+12%) and d2 (-11%)
    ci_40 = MarketCrowdIndex.from_date_returns(
        [(d1, 0.12)] * 41 + [(d2, -0.11)] * 41
    )
    out_ex, iss_ex, unrel_ex = compute_fund_nav_adj_v2(nav, fund_type="股票型", crowd_index=ci_40)
    assert not unrel_ex
    assert out_ex["adj_nav"].notna().all()
    assert not any(i["rule"] == "nav_spike" for i in iss_ex)
    ex_iss = [i for i in iss_ex if i["rule"] == "market_move_exempt" and i["date"] == d1]
    assert len(ex_iss) == 1
    assert "orig_rule=nav_spike" in ex_iss[0]["detail"]
    assert "crowd1=40" in ex_iss[0]["detail"] and "crowd2=40" in ex_iss[0]["detail"]

    # Only 2 peers + self = 3 records -> crowd=2 < 30 -> isolated!
    ci_2 = MarketCrowdIndex.from_date_returns(
        [(d1, 0.12)] * 3 + [(d2, -0.11)] * 3
    )
    out_iso, iss_iso, unrel_iso = compute_fund_nav_adj_v2(nav, fund_type="股票型", crowd_index=ci_2)
    assert unrel_iso
    assert out_iso["adj_nav"].isna().all()
    assert any(i["rule"] == "nav_spike" and i["date"] == d1 for i in iss_iso)
    assert not any(i["rule"] == "market_move_exempt" for i in iss_iso)


def test_fix3_level_shift_crowd_exemption_and_unrecorded_split_guard():
    """M2-fix3 §6.1: Level shift positive & negative crowd exemption + unrecorded split guard (2100071.OF)."""
    d0, d1, d2 = date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30)
    nav_bond = pd.DataFrame({
        "ts_code": ["003382.OF"] * 3,
        "nav_date": [d0, d1, d2],
        "unit_nav": [Decimal("1.2000"), Decimal("1.3428"), Decimal("1.3440")],
        "accum_nav": [Decimal("1.2000"), Decimal("1.3428"), Decimal("1.3440")],
    })
    # Positive: 50 peers move >= +6% on d1 -> exempted
    ci_50 = MarketCrowdIndex.from_date_returns([(d1, 0.08)] * 50 + [(d1, 0.119)])
    out_ok, iss_ok, unrel_ok = compute_fund_nav_adj_v2(nav_bond, fund_type="债券型", crowd_index=ci_50)
    assert not unrel_ok
    assert out_ok["adj_nav"].notna().all()
    assert any(i["rule"] == "market_move_exempt" and "orig_rule=nav_level_shift" in i["detail"] for i in iss_ok)

    # Negative: only 5 peers -> isolated
    ci_5 = MarketCrowdIndex.from_date_returns([(d1, 0.08)] * 5 + [(d1, 0.119)])
    out_bad, iss_bad, unrel_bad = compute_fund_nav_adj_v2(nav_bond, fund_type="债券型", crowd_index=ci_5)
    assert unrel_bad
    assert out_bad["adj_nav"].isna().all()
    assert any(i["rule"] == "nav_level_shift" and i["date"] == d1 for i in iss_bad)

    # Unrecorded split guard (mirrors 2100071.OF 2015-07-08): unit drops -34.6% to 1.0 while accum drops -4.9%
    # Even if 35 leveraged peers fell >= 17.3%, MUST NOT be exempted as a market move!
    d_sp0, d_sp1 = date(2015, 7, 7), date(2015, 7, 8)
    nav_unrec = pd.DataFrame({
        "ts_code": ["2100071.OF"] * 2,
        "nav_date": [d_sp0, d_sp1],
        "unit_nav": [Decimal("1.5291"), Decimal("1.0000")],
        "accum_nav": [Decimal("1.5291"), Decimal("1.4540")],
    })
    ci_crash = MarketCrowdIndex.from_date_returns([(d_sp1, -0.22)] * 35 + [(d_sp1, -0.346)])
    out_ur, iss_ur, unrel_ur = compute_fund_nav_adj_v2(nav_unrec, fund_type="股票型", crowd_index=ci_crash)
    assert unrel_ur
    assert out_ur["adj_nav"].isna().all()
    assert any(i["rule"] == "nav_level_shift" and "unrecorded_event=True" in i["detail"] for i in iss_ur)
    assert not any(i["rule"] == "market_move_exempt" for i in iss_ur)


def test_fix3_multi_reason_stays_isolated_and_no_detail_truncation():
    """M2-fix3 §6.1 & §5.4: Exempted jump + dividend_conflict stays isolated, and adj_unreliable detail keeps ALL reasons."""
    d0, d1, d2, d3 = date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)
    nav = pd.DataFrame({
        "ts_code": ["MULTI.OF"] * 4,
        "nav_date": [d0, d1, d2, d3],
        "unit_nav": [Decimal("1.2000"), Decimal("1.3200"), Decimal("1.2700"), Decimal("1.2710")],
        "accum_nav": [Decimal("1.2000"), Decimal("1.3200"), Decimal("1.2800"), Decimal("1.2810")],
    })
    divs = pd.DataFrame({
        "record_date": [d2], "ex_date": [d2], "net_ex_date": [d2],
        "div_cash": [Decimal("0.1000")], "div_proc": ["实施"],
    })
    # d1 (+10% bond) has crowd=40 (exempted!), but d2 has dividend_conflict -> MUST stay isolated!
    ci = MarketCrowdIndex.from_date_returns([(d1, 0.08)] * 40 + [(d1, 0.10)])
    out, issues, unreliable = compute_fund_nav_adj_v2(nav, divs, fund_type="债券型", crowd_index=ci)
    assert unreliable
    assert out["adj_nav"].isna().all()
    assert any(i["rule"] == "market_move_exempt" and i["date"] == d1 for i in issues)
    assert any(i["rule"] == "dividend_conflict" and i["date"] == d2 for i in issues)
    assert any(i["rule"] == "adj_unreliable" and "dividend_conflict" in i["detail"] for i in issues)

    # Also check >10 unreliable reasons are NOT truncated (§5.4)
    dates_many = [date(2024, 1, 2 + k) for k in range(25)]
    vals_many = [Decimal("1.2000")]
    for k in range(1, 25):
        vals_many.append(vals_many[-1] * (Decimal("1.15") if k % 2 == 1 else Decimal("1.0001")))
    nav_many = pd.DataFrame({"ts_code": ["MANY.OF"] * 25, "nav_date": dates_many, "unit_nav": vals_many})
    _, iss_many, unrel_many = compute_fund_nav_adj_v2(nav_many, fund_type="债券型")
    assert unrel_many
    unrel_det = [i["detail"] for i in iss_many if i["rule"] == "adj_unreliable"][0]
    assert unrel_det.count("nav_level_shift@") == 12  # >10, not truncated to 10!


def test_fix3_q4_split_and_dividend_at_found_vs_code_reuse_and_pre_1to7d():
    """M2-fix3 §6.1: All 4 Q4 cases using v2 factor logic (`adj_jump`)."""
    # 1. Matched split at found_date -> transformation_date (share_conversion_at_found), continuous!
    nav_sp = pd.DataFrame({
        "ts_code": ["880007.OF"] * 3,
        "nav_date": [date(2020, 10, 1), date(2020, 10, 12), date(2020, 10, 13)],
        "unit_nav": [Decimal("1.3500"), Decimal("1.3770"), Decimal("1.0000")],
        "accum_nav": [Decimal("2.4220"), Decimal("2.4490"), Decimal("2.4575")],
    })
    spl_sp = pd.DataFrame({"split_date": [date(2020, 10, 13)], "split_ratio": [Decimal("1.38546565")]})
    out_sp, iss_sp, unrel_sp = compute_fund_nav_adj_v2(
        nav_sp, split_df=spl_sp, fund_type="混合型", found_date=date(2020, 10, 13),
    )
    assert not unrel_sp
    assert out_sp["adj_nav"].notna().all()  # NOT truncated
    pre_sp = [i for i in iss_sp if i["rule"] == "pre_inception_nav"][0]
    assert "category=transformation_date" in pre_sp["detail"]
    assert "sub=share_conversion_at_found" in pre_sp["detail"]

    # 2. Matched dividend at found_date -> transformation_date (dividend_at_found), continuous!
    nav_dv = pd.DataFrame({
        "ts_code": ["519662.OF"] * 3,
        "nav_date": [date(2019, 6, 10), date(2019, 6, 24), date(2019, 6, 25)],
        "unit_nav": [Decimal("1.4600"), Decimal("1.4620"), Decimal("1.3139")],
        "accum_nav": [Decimal("1.7360"), Decimal("1.7380"), Decimal("1.7379")],
    })
    div_dv = pd.DataFrame({
        "record_date": [date(2019, 6, 25)], "ex_date": [date(2019, 6, 25)],
        "net_ex_date": [date(2019, 6, 25)], "div_cash": [Decimal("0.1480")], "div_proc": ["实施"],
    })
    out_dv, iss_dv, unrel_dv = compute_fund_nav_adj_v2(
        nav_dv, div_df=div_dv, fund_type="债券型", found_date=date(2019, 6, 25),
    )
    assert not unrel_dv
    assert out_dv["adj_nav"].notna().all()  # NOT truncated
    pre_dv = [i for i in iss_dv if i["rule"] == "pre_inception_nav"][0]
    assert "category=transformation_date" in pre_dv["detail"]
    assert "sub=dividend_at_found" in pre_dv["detail"]

    # 3. gap > 30d -> code_reuse_or_reset, pre-found NULL, post starts at adj_factor=1!
    nav_cr = pd.DataFrame({
        "ts_code": ["161022.OF"] * 4,
        "nav_date": [date(2020, 12, 31), date(2021, 1, 13), date(2024, 1, 31), date(2024, 2, 1)],
        "unit_nav": [Decimal("1.3000"), Decimal("1.2950"), Decimal("0.5794"), Decimal("0.5849")],
    })
    out_cr, iss_cr, unrel_cr = compute_fund_nav_adj_v2(
        nav_cr, fund_type="股票型", found_date=date(2024, 1, 31),
    )
    assert not unrel_cr
    assert out_cr["adj_nav"].iloc[:2].isna().all()
    assert out_cr["adj_factor"].iloc[:2].isna().all()
    assert out_cr["adj_factor"].iloc[2] == Decimal("1.0000000000")
    assert out_cr["adj_nav"].iloc[2] == Decimal("0.579400")
    pre_cr = [i for i in iss_cr if i["rule"] == "pre_inception_nav"][0]
    assert "category=code_reuse_or_reset" in pre_cr["detail"]

    # 4. pre_found_1to7d -> pre-found NULL, post starts at adj_factor=1!
    nav_p1 = pd.DataFrame({
        "ts_code": ["508012.SH"] * 3,
        "nav_date": [date(2024, 12, 16), date(2024, 12, 17), date(2025, 6, 30)],
        "unit_nav": [Decimal("1.0000"), Decimal("3.2000"), Decimal("3.1566")],
    })
    out_p1, iss_p1, unrel_p1 = compute_fund_nav_adj_v2(
        nav_p1, fund_type="REITs", found_date=date(2024, 12, 17),
    )
    assert not unrel_p1
    assert pd.isna(out_p1["adj_nav"].iloc[0])
    assert out_p1["adj_factor"].iloc[1] == Decimal("1.0000000000")
    assert out_p1["adj_nav"].iloc[1] == Decimal("3.200000")
    pre_p1 = [i for i in iss_p1 if i["rule"] == "pre_inception_nav"][0]
    assert "category=pre_found_1to7d" in pre_p1["detail"]


def test_fix3_first_row_placeholder_1_to_1_5_recovers_and_keeps_1to1():
    """M2-fix3.1 §4: First-row 1.0 placeholder rule (gap > 365d OR event-adjusted |r| > Q3 thr)."""
    # 1. 1.0 -> 40 days later +0.5%: does NOT hit, row 0 retained
    nav_40d = pd.DataFrame({
        "ts_code": ["200002.OF"] * 3,
        "nav_date": [date(2005, 1, 10), date(2005, 2, 19), date(2005, 2, 20)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0050"), Decimal("1.0080")],
    })
    out_40, iss_40, unrel_40 = compute_fund_nav_adj_v2(
        nav_40d, fund_type="混合型", found_date=date(2005, 1, 10),
    )
    assert not unrel_40
    assert len(out_40) == 3
    assert out_40["adj_factor"].iloc[0] == Decimal("1.0000000000")
    assert out_40["adj_nav"].iloc[0] == Decimal("1.000000")
    assert out_40["adj_nav"].iloc[1] == Decimal("1.005000")
    assert not any(i["rule"] == "first_row_placeholder" for i in iss_40)

    # Boundary: exact 365-day gap +0.5% does NOT hit (strict > 365)
    nav_365d = pd.DataFrame({
        "ts_code": ["002105.OF"] * 2,
        "nav_date": [date(2017, 1, 10), date(2018, 1, 10)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0050")],
    })
    out_365, iss_365, unrel_365 = compute_fund_nav_adj_v2(
        nav_365d, fund_type="债券型", found_date=date(2017, 1, 10),
    )
    assert not unrel_365
    assert out_365["adj_nav"].iloc[0] == Decimal("1.000000")
    assert not any(i["rule"] == "first_row_placeholder" for i in iss_365)

    # 2. 1.0 -> 400 days later +0.5%: HITS (gap > 365d), row 0 NULL, factor restarts at 1
    nav_400d = pd.DataFrame({
        "ts_code": ["002839.OF"] * 3,
        "nav_date": [date(2017, 1, 10), date(2018, 2, 14), date(2018, 2, 15)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.0050"), Decimal("1.0080")],
    })
    out_400, iss_400, unrel_400 = compute_fund_nav_adj_v2(
        nav_400d, fund_type="债券型", found_date=date(2017, 1, 10),
    )
    assert not unrel_400
    assert len(out_400) == 3
    assert pd.isna(out_400["adj_factor"].iloc[0]) and pd.isna(out_400["adj_nav"].iloc[0])
    assert out_400["adj_factor"].iloc[1] == Decimal("1.0000000000")
    assert out_400["adj_nav"].iloc[1] == Decimal("1.005000")
    assert any(i["rule"] == "first_row_placeholder" and i["date"] == date(2017, 1, 10) for i in iss_400)

    # 3. 1.0 -> 3 days later +51.42%: HITS (|r| > Q3 thr), row 0 NULL, reliable
    nav_jump = pd.DataFrame({
        "ts_code": ["011148.OF"] * 3,
        "nav_date": [date(2021, 1, 15), date(2021, 1, 18), date(2021, 1, 19)],
        "unit_nav": [Decimal("1.0000"), Decimal("1.5142"), Decimal("1.4790")],
    })
    out_j, iss_j, unrel_j = compute_fund_nav_adj_v2(
        nav_jump, fund_type="混合型", found_date=date(2021, 1, 15),
    )
    assert not unrel_j
    assert len(out_j) == 3
    assert pd.isna(out_j["adj_factor"].iloc[0]) and pd.isna(out_j["adj_nav"].iloc[0])
    assert out_j["adj_factor"].iloc[1] == Decimal("1.0000000000")
    assert out_j["adj_nav"].iloc[1] == Decimal("1.514200")
    assert out_j["adj_nav"].iloc[2] == Decimal("1.479000")
    assert any(i["rule"] == "first_row_placeholder" and i["date"] == date(2021, 1, 15) for i in iss_j)
    assert not any(i["rule"] == "nav_level_shift" for i in iss_j)

    # 4. 1.0 -> next day 100:1 reverse split (split_ratio=0.01): does NOT hit, row 0 retained
    nav_rs = pd.DataFrame({
        "ts_code": ["511520.SH"] * 3,
        "nav_date": [date(2022, 7, 1), date(2022, 7, 2), date(2022, 7, 3)],
        "unit_nav": [Decimal("1.0000"), Decimal("100.0056"), Decimal("100.0200")],
        "accum_nav": [Decimal("1.0000"), Decimal("1.0001"), Decimal("1.0002")],
    })
    spl_rs = pd.DataFrame({
        "ts_code": ["511520.SH"],
        "split_date": [date(2022, 7, 2)],
        "split_ratio": [Decimal("0.010000")],
        "raw_ratio": ["1:0.01"],
    })
    out_rs, iss_rs, unrel_rs = compute_fund_nav_adj_v2(
        nav_rs, split_df=spl_rs, fund_type="债券型", found_date=date(2022, 7, 1),
    )
    assert not unrel_rs
    assert len(out_rs) == 3
    assert out_rs["adj_factor"].iloc[0] == Decimal("1.0000000000")
    assert out_rs["adj_nav"].iloc[0] == Decimal("1.000000")
    assert out_rs["adj_factor"].iloc[1] == Decimal("0.0100000000")
    assert out_rs["adj_nav"].iloc[1] == Decimal("1.000056")
    assert not any(i["rule"] == "first_row_placeholder" for i in iss_rs)
    assert not any(i["rule"] == "nav_level_shift" for i in iss_rs)

    # 5. Real-world 511520.SH pattern: 100:1 reverse split recorded ON row 0 (found_date),
    #    auto-shifted to row 1 (`split_date_shifted`); must NOT trigger first_row_placeholder.
    nav_rs_d0 = pd.DataFrame({
        "ts_code": ["511520.SH"] * 3,
        "nav_date": [date(2022, 8, 19), date(2022, 8, 22), date(2022, 8, 26)],
        "unit_nav": [Decimal("1.000000"), Decimal("100.005600"), Decimal("100.007200")],
        "accum_nav": [Decimal("1.000000"), Decimal("1.000000"), Decimal("1.000100")],
    })
    spl_rs_d0 = pd.DataFrame({
        "ts_code": ["511520.SH"],
        "split_date": [date(2022, 8, 19)],
        "split_ratio": [Decimal("0.01000000")],
        "raw_ratio": ["0.00999999995922865"],
    })
    out_d0, iss_d0, unrel_d0 = compute_fund_nav_adj_v2(
        nav_rs_d0, split_df=spl_rs_d0, fund_type="债券型", found_date=date(2022, 8, 19),
    )
    assert not unrel_d0
    assert len(out_d0) == 3
    assert out_d0["adj_factor"].iloc[0] == Decimal("1.0000000000")
    assert out_d0["adj_nav"].iloc[0] == Decimal("1.000000")
    assert out_d0["adj_factor"].iloc[1] == Decimal("0.0100000000")
    assert out_d0["adj_nav"].iloc[1] == Decimal("1.000056")
    assert out_d0["adj_factor"].iloc[2] == Decimal("0.0100000000")
    assert out_d0["adj_nav"].iloc[2] == Decimal("1.000072")
    assert any(i["rule"] == "split_date_shifted" and i["date"] == date(2022, 8, 19) for i in iss_d0)
    assert not any(i["rule"] == "first_row_placeholder" for i in iss_d0)
    assert not any(i["rule"] == "nav_level_shift" for i in iss_d0)
