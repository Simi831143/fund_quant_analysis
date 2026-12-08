"""Offline hand-calculated unit tests for Milestone 5 metrics (`docs/metrics.md`).

Every formula in HANDOFF §7 M5 is verified against small hand-computable synthetic series,
with zero DB and zero network dependency.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest

from fund_quant.calc.metrics import (
    WINDOWS,
    MetricsConfig,
    align_rf_forward_fill,
    assign_reference_benchmark,
    compute_drawdown_stats,
    compute_fund_windows,
    compute_money_7d_series,
    compute_monthly_win_rate,
    compute_nav_window_metrics,
    compute_yearly_returns_for_fund,
    is_delisted_as_of,
    is_etf_feeder_name,
    is_money_like_fund,
    max_start_lag_days,
    resolve_merged_net_asset,
    subtract_months,
    window_target_start,
    _empty_desc,
    _r,
)


def _ords(dates: list[date]) -> np.ndarray:
    return np.asarray([d.toordinal() for d in dates], dtype=np.int64)


def test_window_target_start_month_end_and_leap_year():
    assert subtract_months(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert subtract_months(date(2024, 3, 31), 1) == date(2024, 2, 29)
    assert subtract_months(date(2024, 2, 29), 12) == date(2023, 2, 28)
    ed = date(2026, 12, 2)
    assert window_target_start(ed, "1w") == date(2026, 11, 25)
    assert window_target_start(ed, "1m") == date(2026, 11, 2)
    assert window_target_start(ed, "3m") == date(2026, 9, 2)
    assert window_target_start(ed, "6m") == date(2026, 6, 2)
    assert window_target_start(ed, "ytd") == date(2025, 12, 31)
    assert window_target_start(ed, "1y") == date(2025, 12, 2)
    assert window_target_start(ed, "2y") == date(2024, 12, 2)
    assert window_target_start(ed, "3y") == date(2023, 12, 2)
    assert window_target_start(ed, "5y") == date(2021, 12, 2)
    assert window_target_start(ed, "inception") is None


def test_assign_reference_benchmark_deterministic_no_text_parsing():
    assert assign_reference_benchmark("000001.OF", "混合型", "华夏成长混合") == ("000300.SH", "沪深300")
    assert assign_reference_benchmark("510300.SH", "股票型", "华泰柏瑞沪深300ETF") == ("000300.SH", "沪深300")
    assert assign_reference_benchmark("000015.OF", "债券型", "华夏纯债债券-A") == ("CBA00101.CS", "中债-新综合财富(总值)指数")
    assert assign_reference_benchmark("513180.SH", "股票型", "华夏恒生科技ETF(QDII)") == ("HKTECH", "恒生科技指数")
    assert assign_reference_benchmark("159920.SZ", "股票型", "华夏恒生ETF(QDII)") == ("HSI", "恒生指数")
    assert assign_reference_benchmark("513100.SH", "股票型", "国泰纳斯达克100ETF(QDII)") == ("NDX", "纳斯达克100指数")
    assert assign_reference_benchmark("513500.SH", "股票型", "博时标普500ETF(QDII)") == ("SPX", "标普500")
    # QDII bond, REITs, commodity, money & mislabeled 001041.OF -> no fixed benchmark
    assert assign_reference_benchmark("000279.OF", "债券型", "某美元债(QDII)") == (None, None)
    assert assign_reference_benchmark("508000.SH", "REITs", "华安张江产业园REIT") == (None, None)
    assert assign_reference_benchmark("518880.SH", "其他", "华安黄金易ETF") == (None, None)
    assert assign_reference_benchmark("000198.OF", "货币型", "天弘余额宝货币") == (None, None)
    assert assign_reference_benchmark("001041.OF", "债券型", "南方理财60天债券-E") == (None, None)
    assert is_money_like_fund("001041.OF", "债券型") is True
    assert is_money_like_fund("000015.OF", "债券型") is False


def test_align_rf_forward_fill_no_lookahead_backfill():
    rf_o = _ords([date(2006, 10, 8), date(2006, 10, 12)])
    rf_r = np.array([2.61, 2.70])
    tgt = _ords([date(2006, 10, 1), date(2006, 10, 8), date(2006, 10, 10), date(2006, 10, 12), date(2006, 10, 20)])
    aligned = align_rf_forward_fill(tgt, rf_o, rf_r)
    assert math.isnan(aligned[0])  # strictly NO backfill before 2006-10-08
    assert aligned[1] == pytest.approx(2.61)
    assert aligned[2] == pytest.approx(2.61)
    assert aligned[3] == pytest.approx(2.70)
    assert aligned[4] == pytest.approx(2.70)


def test_drawdown_stats_hand_calculated_cases():
    # Case 1: drop 1.2 -> 0.9 (-25%), then recover to 1.2 on day 4, finish 1.1 (-8.333...% cur)
    ds = [date(2025, 1, 1) + timedelta(days=i) for i in range(6)]
    navs = np.array([1.0, 1.2, 0.9, 1.1, 1.2, 1.1])
    mdd, pk, tr, rec, cur = compute_drawdown_stats(_ords(ds), navs)
    assert mdd == pytest.approx(-0.25)
    assert pk == ds[1]
    assert tr == ds[2]
    assert rec == ds[4]
    assert cur == pytest.approx(1.1 / 1.2 - 1.0)

    # Case 2: unrecovered drawdown with flat double peak (earliest peak wins)
    navs2 = np.array([1.0, 2.0, 2.0, 1.5, 1.8])
    mdd2, pk2, tr2, rec2, cur2 = compute_drawdown_stats(_ords(ds[:5]), navs2)
    assert mdd2 == pytest.approx(-0.25)
    assert pk2 == ds[1]
    assert tr2 == ds[3]
    assert rec2 is None
    assert cur2 == pytest.approx(-0.10)

    # Case 3: monotonically rising -> 0 drawdown
    navs3 = np.array([1.0, 1.1, 1.25])
    mdd3, pk3, tr3, rec3, cur3 = compute_drawdown_stats(_ords(ds[:3]), navs3)
    assert mdd3 == 0.0 and cur3 == 0.0
    assert pk3 == tr3 == rec3 == ds[0]


def test_return_vol_downside_sharpe_sortino_calmar_hand_calculated():
    # 5 NAV points spanning 2 exact years (730 days): 2024-01-01 .. 2025-12-31
    ds = [
        date(2024, 1, 1),
        date(2024, 7, 1),
        date(2025, 1, 1),
        date(2025, 7, 1),
        date(2025, 12, 31),
    ]
    # Exact simple returns: +0.10, -0.20, +0.25, +0.10 -> end NAV = 1.0 * 1.1 * 0.8 * 1.25 * 1.1 = 1.21
    navs = np.array([1.0, 1.1, 0.88, 1.1, 1.21])
    # Constant Shibor 3M = 2.52% -> rf_d = 0.0252 / 252 = 0.0001 per interval!
    rf_o = _ords([date(2024, 1, 1)])
    rf_r = np.array([2.52])

    m = compute_nav_window_metrics(_ords(ds), navs, window="2y", rf_ords=rf_o, rf_rates_pct=rf_r)

    exp_tot = 0.21
    cal_days = (ds[-1] - ds[0]).days  # 730
    exp_ann = (1.21 ** (365.25 / cal_days)) - 1.0
    rets = [0.10, -0.20, 0.25, 0.10]
    mean_r = sum(rets) / 4.0
    exp_std = math.sqrt(sum((x - mean_r) ** 2 for x in rets) / 3.0)
    exp_vol = exp_std * math.sqrt(252.0)
    # Downside vol: only r=-0.20 is below rf_d=0.0001; denominator is ALL N=4!
    exp_dv = math.sqrt(((-0.20 - 0.0001) ** 2) / 4.0) * math.sqrt(252.0)
    exp_rf = 0.0252
    exp_mdd = 0.88 / 1.1 - 1.0  # -0.20

    assert m["total_return"] == pytest.approx(exp_tot, abs=1e-8)
    assert m["ann_return"] == pytest.approx(exp_ann, abs=1e-8)
    assert m["volatility"] == pytest.approx(exp_vol, abs=1e-8)
    assert m["downside_vol"] == pytest.approx(exp_dv, abs=1e-8)
    assert m["max_drawdown"] == pytest.approx(exp_mdd, abs=1e-8)
    assert m["mdd_peak_date"] == ds[1]
    assert m["mdd_trough_date"] == ds[2]
    assert m["mdd_recovery_date"] == ds[3]
    assert m["current_drawdown"] == 0.0
    assert m["rf_ann_mean"] == pytest.approx(exp_rf, abs=1e-8)
    assert m["sharpe"] == pytest.approx((exp_ann - exp_rf) / exp_vol, abs=1e-6)
    assert m["sortino"] == pytest.approx((exp_ann - exp_rf) / exp_dv, abs=1e-6)
    assert m["calmar"] == pytest.approx(exp_ann / abs(exp_mdd), abs=1e-6)

    # Sub-year window: NEVER annualize (ann_return, sharpe, sortino, calmar all None)
    m_sub = compute_nav_window_metrics(_ords(ds), navs, window="6m", rf_ords=rf_o, rf_rates_pct=rf_r)
    assert m_sub["total_return"] == pytest.approx(0.21, abs=1e-8)
    assert m_sub["ann_return"] is None
    assert m_sub["sharpe"] is None
    assert m_sub["sortino"] is None
    assert m_sub["calmar"] is None


def test_1y_window_with_t1_lag_364_days_still_annualizes():
    ds = [date(2025, 12, 2), date(2026, 6, 1), date(2026, 12, 1)]  # 364 days
    navs = np.array([1.0, 1.05, 1.10])
    rf_o = _ords([date(2025, 1, 1)])
    rf_r = np.array([2.0])
    m = compute_nav_window_metrics(_ords(ds), navs, window="1y", rf_ords=rf_o, rf_rates_pct=rf_r)
    assert m["cal_days"] == 364
    assert m["ann_return"] == pytest.approx((1.10 ** (365.25 / 364.0)) - 1.0, abs=1e-8)
    assert m["sharpe"] is not None

    # Whereas `inception` with 364 days (< 365) does NOT annualize
    m_inc = compute_nav_window_metrics(_ords(ds), navs, window="inception", rf_ords=rf_o, rf_rates_pct=rf_r)
    assert m_inc["ann_return"] is None


def test_relative_benchmark_beta_alpha_te_ir_and_monthly_win_rate():
    # 6 dates spanning 1 exact year (365 days), with 1 extra non-overlapping date in benchmark
    # to confirm exact common-date intersection.
    ds = [
        date(2025, 1, 31),
        date(2025, 3, 31),
        date(2025, 6, 30),
        date(2025, 9, 30),
        date(2025, 11, 30),
        date(2026, 1, 31),
    ]
    rb = np.array([0.05, -0.02, 0.04, -0.01, 0.03])
    # Leveraged exact beta=2.0 fund: rp = 2 * rb
    rp = 2.0 * rb
    b_vals = np.concatenate([[100.0], 100.0 * np.cumprod(1.0 + rb)])
    p_vals = np.concatenate([[1.0], 1.0 * np.cumprod(1.0 + rp)])

    # Insert an extra benchmark-only holiday row
    b_ds = ds[:2] + [date(2025, 5, 1)] + ds[2:]
    b_vals_ext = np.insert(b_vals, 2, 123.45)

    rf_o = _ords([date(2025, 1, 1)])
    rf_r = np.array([2.0])  # 2% p.a.
    cfg = MetricsConfig(min_bmk_obs=4, min_win_months=3)

    m = compute_nav_window_metrics(
        _ords(ds), p_vals, window="1y",
        rf_ords=rf_o, rf_rates_pct=rf_r,
        bmk_ords=_ords(b_ds), bmk_closes=b_vals_ext, cfg=cfg,
    )
    assert m["bmk_obs_days"] == 5
    assert m["beta"] == pytest.approx(2.0, abs=1e-6)
    exp_te = float(np.std(rp - rb, ddof=1) * math.sqrt(252.0))
    assert m["tracking_error"] == pytest.approx(exp_te, abs=1e-8)
    cal = (ds[-1] - ds[0]).days  # 365
    ann_p = (p_vals[-1] / p_vals[0]) ** (365.25 / cal) - 1.0
    ann_b = (b_vals[-1] / b_vals[0]) ** (365.25 / cal) - 1.0
    exp_alpha = ann_p - (0.02 + 2.0 * (ann_b - 0.02))
    assert m["alpha"] == pytest.approx(exp_alpha, abs=1e-8)
    assert m["info_ratio"] == pytest.approx((ann_p - ann_b) / exp_te, abs=1e-6)
    # Monthly win rate: rp > rb when rb > 0 -> 3 wins out of 5 months (+0.05, +0.04, +0.03)
    assert m["monthly_win_months"] == 5
    assert m["monthly_win_rate"] == pytest.approx(3.0 / 5.0, abs=1e-8)

    # Identical fund == benchmark -> beta=1.0, te=0.0, ir=None (zero div guard), win_rate=0.0 (ties don't win)
    m_eq = compute_nav_window_metrics(
        _ords(ds), b_vals / 100.0, window="1y",
        rf_ords=rf_o, rf_rates_pct=rf_r,
        bmk_ords=_ords(ds), bmk_closes=b_vals, cfg=cfg,
    )
    assert m_eq["beta"] == pytest.approx(1.0, abs=1e-6)
    assert m_eq["tracking_error"] == 0.0
    assert m_eq["info_ratio"] is None
    assert m_eq["monthly_win_rate"] == 0.0


def test_monthly_win_rate_picks_month_end_and_rejects_short():
    ds = [
        date(2025, 1, 10), date(2025, 1, 31),
        date(2025, 2, 15), date(2025, 2, 28),
        date(2025, 3, 31),
        date(2025, 4, 30),
    ]
    # Month-ends: Jan(1.0/100), Feb(1.1/105 win), Mar(1.1/105 tie), Apr(1.0/100 lose)
    p = np.array([0.5, 1.0, 2.0, 1.1, 1.1, 1.0])
    b = np.array([99.0, 100.0, 90.0, 105.0, 105.0, 100.0])
    wr, k = compute_monthly_win_rate(_ords(ds), p, b, min_months=3)
    assert k == 3
    assert wr == pytest.approx(1.0 / 3.0)
    wr_short, k_short = compute_monthly_win_rate(_ords(ds), p, b, min_months=4)
    assert wr_short is None and k_short == 3


def test_money_7d_annualized_yield_and_par_switch_guard():
    ds = [
        date(2026, 6, 1),
        date(2026, 6, 8),   # 7d gap: 10000 -> 10003
        date(2026, 6, 16),  # 8d gap: 10003 -> 10006
        date(2026, 6, 23),  # 7d gap with 100x par reset -> MUST be skipped!
    ]
    v = np.array([10000.0, 10003.0, 10006.0, 100.06])
    yo, yv = compute_money_7d_series(_ords(ds), v)
    assert list(yo) == [ds[1].toordinal(), ds[2].toordinal()]
    assert yv[0] == pytest.approx((10003.0 / 10000.0) ** (365.0 / 7.0) - 1.0)
    assert yv[1] == pytest.approx((10006.0 / 10003.0) ** (365.0 / 8.0) - 1.0)


def test_compute_fund_windows_completeness_staleness_and_money():
    cfg = MetricsConfig()
    rf_o = _ords([date(2020, 1, 1)])
    rf_r = np.array([2.0])

    # 1. Young fund launched 2026-08-01 evaluated on 2026-12-02 (~4 months old)
    ds_young = [date(2026, 8, 1) + timedelta(days=i * 7) for i in range(18)]  # through 2026-11-28
    v_young = np.linspace(1.0, 1.08, len(ds_young))
    rows = compute_fund_windows(
        "099999.OF", _ords(ds_young), v_young,
        end_date=date(2026, 12, 2), found_date=date(2026, 8, 1),
        fund_type="股票型", invest_type="股票型", name="测试新基",
        is_money=False, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    assert len(rows) == len(WINDOWS)
    by_w = {r["window"]: r for r in rows}
    assert by_w["1w"]["is_complete"] is True
    assert by_w["1m"]["is_complete"] is True
    assert by_w["3m"]["is_complete"] is True
    assert by_w["6m"]["is_complete"] is False and by_w["6m"]["total_return"] is None
    assert by_w["ytd"]["is_complete"] is False and by_w["ytd"]["total_return"] is None
    assert by_w["1y"]["is_complete"] is False and by_w["1y"]["total_return"] is None
    assert by_w["inception"]["is_complete"] is True and by_w["inception"]["ann_return"] is None

    # 2. Delisted stale fund (last NAV 2022-06-30) -> trailing windows NULL, inception preserved
    ds_del = [date(2020, 1, 2), date(2021, 1, 4), date(2022, 6, 30)]
    v_del = np.array([1.0, 1.2, 1.5])
    rows_d = compute_fund_windows(
        "088888.OF", _ords(ds_del), v_del,
        end_date=date(2026, 12, 2), found_date=date(2020, 1, 2),
        fund_type="混合型", invest_type="混合型", name="已清盘测试基",
        is_money=False, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    by_wd = {r["window"]: r for r in rows_d}
    assert by_wd["1y"]["is_stale"] is True and by_wd["1y"]["is_complete"] is False and by_wd["1y"]["total_return"] is None
    assert by_wd["inception"]["is_stale"] is True and by_wd["inception"]["is_complete"] is True
    assert by_wd["inception"]["total_return"] == pytest.approx(0.5)

    # 3. Money fund: NAV columns MUST all be None; 7d yield populated
    ds_m = [date(2026, 5, 1) + timedelta(days=i) for i in range(43)]  # through 2026-06-12
    v_m = 10000.0 * (1.00004 ** np.arange(len(ds_m)))
    rows_m = compute_fund_windows(
        "000198.OF", _ords(ds_m), v_m,
        end_date=date(2026, 12, 2), found_date=date(2013, 5, 29),
        fund_type="货币型", invest_type="货币型", name="天弘余额宝货币",
        is_money=True, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    by_wm = {r["window"]: r for r in rows_m}
    assert by_wm["1m"]["is_complete"] is True
    assert by_wm["1m"]["total_return"] is None
    assert by_wm["1m"]["volatility"] is None
    assert by_wm["1m"]["sharpe"] is None
    assert by_wm["1m"]["money_7d_yield_latest"] == pytest.approx((1.00004 ** 365) - 1.0, abs=1e-6)
    assert by_wm["1m"]["is_stale"] is True  # 2026-06-12 is >45d before 2026-12-02


def test_compute_yearly_returns_full_vs_partial_years():
    ds = [
        date(2024, 6, 1), date(2024, 12, 31),
        date(2025, 6, 30), date(2025, 12, 31),
        date(2026, 6, 30), date(2026, 12, 2),
    ]
    vals = np.array([1.0, 1.1, 0.99, 1.32, 1.40, 1.452])
    yrs = compute_yearly_returns_for_fund(
        "000001.OF", _ords(ds), vals, is_money=False,
        peer_group="混合型|混合型", as_of_date=date(2026, 12, 2),
    )
    by_y = {r["year"]: r for r in yrs}
    # 2024: partial inception year
    assert by_y[2024]["is_full_year"] is False
    assert by_y[2024]["total_return"] == pytest.approx(0.10)
    # 2025: full year anchored on 2024-12-31 (1.1 -> 1.32 = +20%)
    assert by_y[2025]["is_full_year"] is True
    assert by_y[2025]["start_date"] == date(2024, 12, 31)
    assert by_y[2025]["total_return"] == pytest.approx(0.20)
    assert by_y[2025]["max_drawdown"] == pytest.approx(0.99 / 1.1 - 1.0)
    # 2026: current YTD year -> partial
    assert by_y[2026]["is_full_year"] is False
    assert by_y[2026]["start_date"] == date(2025, 12, 31)
    assert by_y[2026]["total_return"] == pytest.approx(1.452 / 1.32 - 1.0)


def test_resolve_merged_net_asset_regime_shift_and_mega_fund_rounding():
    # Single share -> unchanged
    assert resolve_merged_net_asset([1.5e9]) == pytest.approx(1.5e9)
    # Per-share regime (<= 2026-03-31): real 001052/006382/022958 2025-09-30 -> sum
    s_per = resolve_merged_net_asset([1_989_359_628.41, 252_485_460.37, 32_294_086.90])
    assert s_per == pytest.approx(2_274_139_175.68)
    # Merged regime (>= 2026-06-30): identical across sibling shares -> max (no triple count!)
    s_mrg = resolve_merged_net_asset([2_497_266_943.13, 2_497_266_943.13, 2_497_266_943.13])
    assert s_mrg == pytest.approx(2_497_266_943.13)
    # Unified YoY is +9.81% across all share classes (not +889% / +7,633%)
    assert (s_mrg / s_per - 1.0) == pytest.approx(0.09811525, abs=1e-6)
    # Near-equal within 1 bp -> merged; genuinely distinct (+0.5%) -> summed
    assert resolve_merged_net_asset([100_000.0, 100_005.0]) == pytest.approx(100_005.0)
    assert resolve_merged_net_asset([100_000.0, 100_500.0]) == pytest.approx(200_500.0)
    # Non-positive / empty -> None
    assert resolve_merged_net_asset([]) is None
    assert resolve_merged_net_asset([0.0, -5.0]) is None
    # Mega-fund (>= 1,000 亿 RMB) preserved with max_abs=1e19 (e.g. Yu'e Bao 7,081 亿)
    assert _r(708_152_403_144.52, 4, max_abs=1e19) == pytest.approx(708_152_403_144.52)
    assert _r(708_152_403_144.52, 4) is None  # default guard still protects ratio cols


def test_start_date_blackout_lag_guard_windows_and_yearly():
    cfg = MetricsConfig()
    assert max_start_lag_days("1w", cfg) == 14
    assert max_start_lag_days("1m", cfg) == 30
    assert max_start_lag_days("3m", cfg) == 45
    assert max_start_lag_days("1y", cfg) == 45

    rf_o = _ords([date(2018, 1, 1)])
    rf_r = np.array([2.0])

    # 006083.OF-style 8-year NAV blackout: 2018-12-31 -> 2026-11-30 -> 2026-12-01
    ds = [date(2018, 12, 31), date(2026, 11, 30), date(2026, 12, 1)]
    vals = np.array([1.0, 1.01, 1.02])
    rows = compute_fund_windows(
        "006083.OF", _ords(ds), vals,
        end_date=date(2026, 12, 2), found_date=date(2018, 6, 1),
        fund_type="债券型", invest_type="债券型", name="测试断档定开债",
        is_money=False, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    by_w = {r["window"]: r for r in rows}
    for w in ("1w", "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y"):
        assert by_w[w]["is_complete"] is False, f"{w} should be rejected due to blackout lag"
        assert by_w[w]["total_return"] is None
    assert by_w["inception"]["is_complete"] is True
    assert by_w["inception"]["total_return"] == pytest.approx(0.02)

    # Yearly return in 2026 must NOT anchor on stale 2018-12-31!
    yrs = compute_yearly_returns_for_fund(
        "006083.OF", _ords(ds), vals, is_money=False,
        peer_group="债券型|债券型", as_of_date=date(2026, 12, 2), cfg=cfg,
    )
    by_y = {r["year"]: r for r in yrs}
    assert by_y[2026]["start_date"] == date(2026, 11, 30)
    assert by_y[2026]["is_full_year"] is False
    assert by_y[2026]["total_return"] == pytest.approx(1.02 / 1.01 - 1.0)

    # Historical full-year blackout (004667.OF-style: 2018-10-17 -> 2022-06-01 .. 2022-12-31) -> NOT full year!
    ds_h = [date(2018, 10, 17), date(2022, 6, 1), date(2022, 12, 31)]
    yrs_h = compute_yearly_returns_for_fund(
        "004667.OF", _ords(ds_h), np.array([1.0, 1.05, 1.10]), is_money=False,
        peer_group="债券型|债券型", as_of_date=date(2026, 12, 2), cfg=cfg,
    )
    by_yh = {r["year"]: r for r in yrs_h}
    assert by_yh[2022]["start_date"] == date(2022, 6, 1)
    assert by_yh[2022]["is_full_year"] is False


def test_money_fund_blackout_lag_guard_windows_and_yearly():
    cfg = MetricsConfig()
    rf_o = _ords([date(2015, 1, 1)])
    rf_r = np.array([2.0])
    # Single point in 2016, blackout until 2017-04-20..2017-07-20
    ds = [date(2016, 1, 5)] + [date(2017, 4, 20) + timedelta(days=i) for i in range(92)]
    v = 10000.0 * (1.00005 ** np.arange(len(ds)))
    rows = compute_fund_windows(
        "0007831.OF", _ords(ds), v,
        end_date=date(2026, 12, 2), found_date=date(2015, 1, 1),
        fund_type="货币型", invest_type="货币型", name="测试断档货基",
        is_money=True, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    by_w = {r["window"]: r for r in rows}
    assert by_w["1m"]["is_complete"] is True
    assert by_w["6m"]["is_complete"] is False  # target 2017-01-20 vs first y7d 2017-04-27 (97d > 45d)
    assert by_w["1y"]["is_complete"] is False
    assert by_w["inception"]["is_complete"] is True

    # Money yearly starting in April (> 45d after Jan 1) must NOT be full year even with 2016 point
    ds_y = [date(2016, 12, 30)] + [date(2017, 4, 1) + timedelta(days=i) for i in range(275)]
    vy = 10000.0 * (1.00005 ** np.arange(len(ds_y)))
    yrs = compute_yearly_returns_for_fund(
        "0007831.OF", _ords(ds_y), vy, is_money=True,
        peer_group="货币型|货币型", as_of_date=date(2026, 12, 2), cfg=cfg,
    )
    by_y = {r["year"]: r for r in yrs}
    assert by_y[2017]["is_full_year"] is False

    # Sparse frozen tail row (070028.OF-style): daily through 2025-07-05, then flat row on 2026-03-31
    # Rolling 1y window MUST anchor on 2025-07-05 (last valid 7d-yield date), NOT 2026-03-31!
    ds_tail = [date(2024, 6, 1) + timedelta(days=i) for i in range(400)] + [date(2025, 12, 31), date(2026, 3, 31)]
    v_tail = np.concatenate([10000.0 * (1.00004 ** np.arange(400)), np.array([10000.0 * (1.00004 ** 399)] * 2)])
    rows_t = compute_fund_windows(
        "070028.OF", _ords(ds_tail), v_tail,
        end_date=date(2026, 12, 2), found_date=date(2024, 6, 1),
        fund_type="货币型", invest_type="货币型", name="测试尾部冻结货基",
        is_money=True, rf_ords=rf_o, rf_rates_pct=rf_r, bmk_map={},
        desc=_empty_desc(), cfg=cfg, params_dict=cfg.to_dict(),
    )
    by_wt = {r["window"]: r for r in rows_t}
    assert by_wt["1y"]["is_complete"] is True
    assert by_wt["1y"]["as_of_nav_date"] == date(2025, 7, 5)
    assert by_wt["1y"]["start_date"] == date(2024, 7, 5)
    assert by_wt["1y"]["cal_days"] == 365


def test_delisted_as_of_pit_and_etf_feeder_detection():
    ed = date(2026, 12, 2)
    assert is_delisted_as_of("L", None, None, ed) is False
    assert is_delisted_as_of("D", None, date(2026, 8, 3), ed) is True
    assert is_delisted_as_of("D", date(2026, 11, 26), None, ed) is True
    assert is_delisted_as_of("D", None, None, ed) is True
    # Historical PIT snapshot BEFORE delisting -> still active, preserve manager tenure!
    assert is_delisted_as_of("D", None, date(2026, 8, 3), date(2025, 12, 31)) is False
    assert is_delisted_as_of("D", date(2026, 12, 2), None, ed) is False

    assert is_etf_feeder_name("华夏中证500ETF联接-A") is True
    assert is_etf_feeder_name("华泰柏瑞沪深300ETF") is False
    assert is_etf_feeder_name(None) is False
