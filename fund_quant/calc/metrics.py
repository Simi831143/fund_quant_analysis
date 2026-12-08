"""Milestone 5 deterministic versioned fund metrics engine (`docs/metrics.md`).

Strict compliance with HANDOFF §0 & §7 M5:
- Stage 1 deterministic mathematical calculations ONLY (zero scoring, ranking models,
  fund-picking, prediction, or trading logic).
- NAV input: `fund_nav_adj` with `calc_version='v2'` (`adj_nav IS NOT NULL AND adj_nav > 0`);
  the 1,063 M2-isolated `adj_unreliable` funds are automatically excluded.
- Daily returns computed strictly on the fund's own consecutive NAV dates (no forward-fill).
- Fixed deterministic benchmark mapping from `(fund_type, legal name tags)` — NEVER parses
  `fund.benchmark` text.
- Risk-free rate: Shibor 3M forward-filled onto fund dates (zero back-fill before 2006-10-08).
- Money-market / amortized-cost funds (`货币型`, `短期理财债券型`, `001041.OF`): no NAV metrics;
  instead rolling 7-day annualized yield mean & latest derived from compounded `adj_nav_src`.
- PIT descriptive fields (`ann_date` / `ann_date_est <= end_date`).
- Survivorship-bias free: delisted funds retained in `fund_yearly_return` (ranked in full
  calendar years) and `fund_metrics(window='inception')` (excluded from live trailing-window
  peer rankings when stale).
"""
from __future__ import annotations

import calendar
import logging
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..collect.upsert import upsert
from ..db import get_engine
from ..models import FundMetrics, FundYearlyReturn

log = logging.getLogger(__name__)

DEFAULT_CALC_VERSION = "v1"
DEFAULT_NAV_ADJ_VERSION = "v2"

WINDOWS: tuple[str, ...] = (
    "1w", "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y", "inception",
)
SUB_YEAR_WINDOWS: frozenset[str] = frozenset({"1w", "1m", "3m", "6m"})
YEAR_PLUS_WINDOWS: frozenset[str] = frozenset({"1y", "2y", "3y", "5y"})
MIN_ANNUALIZE_DAYS_NAMED_1Y = 320  # permits T+1/weekly NAV lag (<=45d) on 1y window, e.g. 364d

TRADING_DAYS_PER_YEAR = 252.0
CAL_DAYS_PER_YEAR = 365.25
MONEY_DAYS_PER_YEAR = 365.0
SQRT_252 = math.sqrt(TRADING_DAYS_PER_YEAR)

DEFAULT_MAX_STALE_DAYS = 45
DEFAULT_MAX_START_LAG_1W = 14
DEFAULT_MAX_START_LAG_1M = 30
DEFAULT_MIN_BMK_OBS = 20
DEFAULT_MIN_WIN_MONTHS = 3
MONEY_7D_MIN_GAP_DAYS = 5
MONEY_7D_MAX_GAP_DAYS = 14
MONEY_7D_MAX_ABS_STEP = 0.05  # guards 1 -> 100 par-value switches (e.g. 003816.OF)
NET_ASSET_MERGE_EQ_TOL = 1e-4  # <= 1 bp across sibling shares => already whole-fund merged
TOP10_SCAN_SUBSET_THRESHOLD = 200  # above 200 funds, single-pass parallel seq scan is faster

MONEY_FUND_TYPES: frozenset[str] = frozenset({"货币型", "短期理财债券型"})
KNOWN_AMORTIZED_CODES: frozenset[str] = frozenset({"001041.OF"})  # documented M2/M3 mislabeled short-term wealth bond

BENCHMARK_NAMES: dict[str, str] = {
    "000300.SH": "沪深300",
    "CBA00101.CS": "中债-新综合财富(总值)指数",
    "HKTECH": "恒生科技指数",
    "HSI": "恒生指数",
    "NDX": "纳斯达克100指数",
    "SPX": "标普500",
}

_HK_RE = re.compile(r"(恒生|港股|香港|H股|中国互联|港美)")
_NDX_RE = re.compile(r"(纳斯达克|纳指)")
_EPS_DEN = 1e-12
_EPS_VAR = 1e-16
_MAX_RATIO_ABS = 1e9


@dataclass(frozen=True)
class MetricsConfig:
    calc_version: str = DEFAULT_CALC_VERSION
    nav_adj_version: str = DEFAULT_NAV_ADJ_VERSION
    rf_type: str = "shibor"
    rf_tenor: str = "3m"
    rf_source: str = "tushare"
    trading_days_per_year: int = 252
    cal_days_per_year: float = 365.25
    money_days_per_year: int = 365
    max_stale_days: int = DEFAULT_MAX_STALE_DAYS
    max_start_lag_1w: int = DEFAULT_MAX_START_LAG_1W
    max_start_lag_1m: int = DEFAULT_MAX_START_LAG_1M
    min_bmk_obs: int = DEFAULT_MIN_BMK_OBS
    min_win_months: int = DEFAULT_MIN_WIN_MONTHS
    money_7d_min_gap_days: int = MONEY_7D_MIN_GAP_DAYS
    money_7d_max_gap_days: int = MONEY_7D_MAX_GAP_DAYS
    money_7d_max_abs_step: float = MONEY_7D_MAX_ABS_STEP

    def to_dict(self) -> dict:
        return {
            "calc_version": self.calc_version,
            "nav_adj_version": self.nav_adj_version,
            "rf_type": self.rf_type,
            "rf_tenor": self.rf_tenor,
            "rf_source": self.rf_source,
            "trading_days_per_year": self.trading_days_per_year,
            "cal_days_per_year": self.cal_days_per_year,
            "money_days_per_year": self.money_days_per_year,
            "max_stale_days": self.max_stale_days,
            "max_start_lag_1w": self.max_start_lag_1w,
            "max_start_lag_1m": self.max_start_lag_1m,
            "min_bmk_obs": self.min_bmk_obs,
            "min_win_months": self.min_win_months,
            "money_7d_min_gap_days": self.money_7d_min_gap_days,
            "money_7d_max_gap_days": self.money_7d_max_gap_days,
            "money_7d_max_abs_step": self.money_7d_max_abs_step,
        }


# ---------------------------------------------------------------------
# Pure deterministic helpers (all offline unit-testable)
# ---------------------------------------------------------------------


def _is_annualize_eligible(window: str, cal_days: int) -> bool:
    if window in SUB_YEAR_WINDOWS:
        return False
    if window in YEAR_PLUS_WINDOWS:
        return cal_days >= MIN_ANNUALIZE_DAYS_NAMED_1Y
    return cal_days >= 365


def _r(val: float | None, digits: int = 8, *, max_abs: float = 1e11) -> float | None:
    if val is None or not math.isfinite(val) or abs(val) >= max_abs:
        return None
    out = round(float(val), digits)
    return 0.0 if out == 0.0 else out


def max_start_lag_days(window: str, cfg: MetricsConfig | None = None) -> int:
    """Maximum allowed gap (calendar days) between target start and actual matched start date."""
    c = cfg or MetricsConfig()
    if window == "1w":
        return c.max_start_lag_1w
    if window == "1m":
        return c.max_start_lag_1m
    return c.max_stale_days


def resolve_merged_net_asset(
    vals: Iterable[float],
    *,
    eq_tol: float = NET_ASSET_MERGE_EQ_TOL,
) -> float | None:
    """Unify Tushare multi-share `net_asset` into whole-fund merged NAV (RMB).

    Tushare switched `fund_share_scale.net_asset` from per-share (<= 2026-03-31, 99.95% distinct)
    to whole-fund merged (>= 2026-06-30, 100.00% identical across sibling shares; also true for a
    subset of pre-2020 funds). When all sibling values agree within `eq_tol` (default 1 bp), take
    `max(vals)`; otherwise sum them to obtain the consistent whole-fund merged net asset.
    """
    pos = [float(v) for v in vals if v is not None and math.isfinite(v) and float(v) > 0.0]
    if not pos:
        return None
    if len(pos) == 1:
        return pos[0]
    mn = min(pos)
    mx = max(pos)
    if mx / mn <= 1.0 + eq_tol:
        return mx
    return sum(pos)


def is_etf_feeder_name(name: str | None) -> bool:
    """True for ETF feeder funds (联接基金), whose Tushare stock holdings copy the master ETF."""
    return "联接" in (name or "")


def is_delisted_as_of(
    status: str | None,
    delist_date: date | None,
    due_date: date | None,
    end_date: date,
) -> bool:
    """True when a fund has status='D' and closed strictly prior to `end_date` (PIT-safe)."""
    if status != "D":
        return False
    close_dates = [d for d in (delist_date, due_date) if d is not None]
    if not close_dates:
        return True
    return min(close_dates) < end_date


def _safe_div(num: float | None, den: float | None, *, eps: float = _EPS_DEN,
              max_abs: float = _MAX_RATIO_ABS) -> float | None:
    if num is None or den is None:
        return None
    if not (math.isfinite(num) and math.isfinite(den)) or abs(den) <= eps:
        return None
    q = num / den
    if not math.isfinite(q) or abs(q) > max_abs:
        return None
    return q


def subtract_months(d: date, months: int) -> date:
    """Subtract `months` calendar months, clamping day to target month's last day."""
    total = d.year * 12 + (d.month - 1) - months
    y, m0 = divmod(total, 12)
    m = m0 + 1
    last_day = calendar.monthrange(y, m)[1]
    return date(y, m, min(d.day, last_day))


def window_target_start(end_date: date, window: str) -> date | None:
    """Return target starting date `<= end_date` for `window`, or `None` for `'inception'`."""
    if window == "1w":
        return end_date - timedelta(days=7)
    if window == "1m":
        return subtract_months(end_date, 1)
    if window == "3m":
        return subtract_months(end_date, 3)
    if window == "6m":
        return subtract_months(end_date, 6)
    if window == "ytd":
        return date(end_date.year - 1, 12, 31)
    if window == "1y":
        return subtract_months(end_date, 12)
    if window == "2y":
        return subtract_months(end_date, 24)
    if window == "3y":
        return subtract_months(end_date, 36)
    if window == "5y":
        return subtract_months(end_date, 60)
    if window == "inception":
        return None
    raise ValueError(f"Unknown window: {window!r}")


def is_money_like_fund(ts_code: str, fund_type: str | None) -> bool:
    """Deterministic classification for money-market / amortized-cost short-term wealth funds."""
    return (fund_type in MONEY_FUND_TYPES) or (ts_code in KNOWN_AMORTIZED_CODES)


def make_peer_group(fund_type: str | None, invest_type: str | None) -> str:
    ft = (fund_type or "").strip() or "未知"
    it = (invest_type or "").strip() or "未知"
    return f"{ft}|{it}"


def assign_reference_benchmark(
    ts_code: str,
    fund_type: str | None,
    name: str | None,
) -> tuple[str | None, str | None]:
    """Deterministic fixed benchmark mapping (NEVER parses `fund.benchmark` text, HANDOFF §7 M5)."""
    if is_money_like_fund(ts_code, fund_type):
        return (None, None)
    nm = name or ""
    is_qdii = "qdii" in nm.lower()
    if fund_type in ("股票型", "混合型"):
        if not is_qdii:
            return ("000300.SH", BENCHMARK_NAMES["000300.SH"])
        if "恒生科技" in nm:
            return ("HKTECH", BENCHMARK_NAMES["HKTECH"])
        if _HK_RE.search(nm):
            return ("HSI", BENCHMARK_NAMES["HSI"])
        if _NDX_RE.search(nm):
            return ("NDX", BENCHMARK_NAMES["NDX"])
        return ("SPX", BENCHMARK_NAMES["SPX"])
    if fund_type == "债券型":
        if is_qdii:
            return (None, None)
        return ("CBA00101.CS", BENCHMARK_NAMES["CBA00101.CS"])
    # REITs, 其他 (commodity/gold/oil futures), NULL fund_type
    return (None, None)


def align_rf_forward_fill(
    target_ords: np.ndarray,
    rf_ords: np.ndarray,
    rf_rates_pct: np.ndarray,
) -> np.ndarray:
    """Forward-fill annualized risk-free rate (%) onto `target_ords`; NaN before first rf date."""
    n = len(target_ords)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0 or len(rf_ords) == 0:
        return out
    idx = np.searchsorted(rf_ords, target_ords, side="right") - 1
    valid = idx >= 0
    out[valid] = rf_rates_pct[idx[valid]]
    return out


def compute_drawdown_stats(
    ords: np.ndarray,
    navs: np.ndarray,
) -> tuple[float, date, date, date | None, float]:
    """Compute `(max_drawdown, peak_date, trough_date, recovery_date, current_drawdown)`.

    `ords` and `navs` must be non-empty, sorted strictly ascending by date, with `navs > 0`.
    """
    cummax = np.maximum.accumulate(navs)
    dd = navs / cummax - 1.0
    trough_idx = int(np.argmin(dd))
    mdd = float(dd[trough_idx])
    cur_dd = float(dd[-1])
    if mdd >= -1e-15:
        d0 = date.fromordinal(int(ords[0]))
        return (0.0, d0, d0, d0, 0.0 if cur_dd >= -1e-15 else cur_dd)

    peak_val = float(cummax[trough_idx])
    # Earliest index <= trough_idx achieving peak_val
    peak_idx = int(np.argmax(navs[:trough_idx + 1] >= peak_val - 1e-15 * max(1.0, peak_val)))
    peak_d = date.fromordinal(int(ords[peak_idx]))
    trough_d = date.fromordinal(int(ords[trough_idx]))

    # Earliest index > trough_idx within the window where nav >= peak_val
    rec_d: date | None = None
    if trough_idx + 1 < len(navs):
        after = navs[trough_idx + 1:]
        hits = np.flatnonzero(after >= peak_val - 1e-15 * max(1.0, peak_val))
        if len(hits) > 0:
            rec_d = date.fromordinal(int(ords[trough_idx + 1 + int(hits[0])]))

    return (mdd, peak_d, trough_d, rec_d, 0.0 if cur_dd >= -1e-15 else cur_dd)


def compute_monthly_win_rate(
    common_ords: np.ndarray,
    p_vals: np.ndarray,
    b_vals: np.ndarray,
    *,
    min_months: int = DEFAULT_MIN_WIN_MONTHS,
) -> tuple[float | None, int | None]:
    """Fraction of consecutive aligned calendar months where fund return > benchmark return."""
    if len(common_ords) < 2:
        return (None, None)
    # Keep last observation in each (year, month)
    mo_p: list[float] = []
    mo_b: list[float] = []
    last_ym: tuple[int, int] | None = None
    for o, pv, bv in zip(common_ords.tolist(), p_vals.tolist(), b_vals.tolist()):
        d = date.fromordinal(o)
        ym = (d.year, d.month)
        if ym == last_ym:
            mo_p[-1] = pv
            mo_b[-1] = bv
        else:
            last_ym = ym
            mo_p.append(pv)
            mo_b.append(bv)
    k = len(mo_p) - 1
    if k < min_months:
        return (None, k if k > 0 else None)
    pa = np.asarray(mo_p, dtype=np.float64)
    ba = np.asarray(mo_b, dtype=np.float64)
    rp = pa[1:] / pa[:-1] - 1.0
    rb = ba[1:] / ba[:-1] - 1.0
    wins = int(np.sum(rp > rb + _EPS_DEN))
    return (wins / k, k)


def compute_nav_window_metrics(
    ords: np.ndarray,
    navs: np.ndarray,
    *,
    window: str,
    rf_ords: np.ndarray,
    rf_rates_pct: np.ndarray,
    bmk_ords: np.ndarray | None = None,
    bmk_closes: np.ndarray | None = None,
    cfg: MetricsConfig | None = None,
) -> dict:
    """Compute all single-window NAV return/risk & relative-benchmark metrics on sliced arrays.

    Expects `ords` strictly sorted ascending, `len(ords) >= 2`, all `navs > 0`.
    """
    cfg = cfg or MetricsConfig()
    td_yr = float(cfg.trading_days_per_year)
    sqrt_td = math.sqrt(td_yr)
    cal_yr = float(cfg.cal_days_per_year)

    d_start = date.fromordinal(int(ords[0]))
    d_end = date.fromordinal(int(ords[-1]))
    cal_days = int(ords[-1] - ords[0])
    obs_days = len(ords)

    total_ret = float(navs[-1] / navs[0] - 1.0)
    allow_ann = _is_annualize_eligible(window, cal_days) and (1.0 + total_ret > 0.0)
    ann_ret: float | None = None
    if allow_ann:
        try:
            ar = (1.0 + total_ret) ** (cal_yr / cal_days) - 1.0
            if math.isfinite(ar) and abs(ar) < 1e10:
                ann_ret = float(ar)
        except OverflowError:
            ann_ret = None

    rets = navs[1:] / navs[:-1] - 1.0
    n_ret = len(rets)
    vol: float | None = None
    if n_ret >= 2:
        v = float(np.std(rets, ddof=1) * sqrt_td)
        vol = 0.0 if abs(v) <= _EPS_DEN else v

    # Forward-fill Shibor 3M onto return dates (never back-fill prior to first rf date)
    rf_pct = align_rf_forward_fill(ords[1:], rf_ords, rf_rates_pct)
    rf_valid = np.isfinite(rf_pct)
    rf_ann_mean: float | None = None
    downside_vol: float | None = None
    if int(np.sum(rf_valid)) >= 1:
        rf_dec = rf_pct[rf_valid] / 100.0
        rf_ann_mean = float(np.mean(rf_dec))
        if int(np.sum(rf_valid)) >= 2:
            rf_d = rf_dec / td_yr
            excess_neg = np.minimum(rets[rf_valid] - rf_d, 0.0)
            dv = float(math.sqrt(float(np.mean(excess_neg * excess_neg))) * sqrt_td)
            downside_vol = 0.0 if abs(dv) <= _EPS_DEN else dv

    mdd, peak_d, trough_d, rec_d, cur_dd = compute_drawdown_stats(ords, navs)

    sharpe = _safe_div(
        (ann_ret - rf_ann_mean) if (ann_ret is not None and rf_ann_mean is not None) else None,
        vol,
    )
    sortino = _safe_div(
        (ann_ret - rf_ann_mean) if (ann_ret is not None and rf_ann_mean is not None) else None,
        downside_vol,
    )
    calmar = _safe_div(ann_ret, abs(mdd) if mdd < -_EPS_DEN else None)

    # Relative-to-benchmark metrics on exact common date intersection
    bmk_obs: int | None = None
    bmk_ret: float | None = None
    beta: float | None = None
    alpha: float | None = None
    te: float | None = None
    ir: float | None = None
    win_rate: float | None = None
    win_months: int | None = None

    if bmk_ords is not None and bmk_closes is not None and len(bmk_ords) > 0:
        # Slice benchmark to [ords[0], ords[-1]] first for fast intersect1d
        lo = int(np.searchsorted(bmk_ords, ords[0], side="left"))
        hi = int(np.searchsorted(bmk_ords, ords[-1], side="right"))
        if hi - lo >= 2:
            bo = bmk_ords[lo:hi]
            bc = bmk_closes[lo:hi]
            common, idx_p, idx_b = np.intersect1d(ords, bo, assume_unique=True, return_indices=True)
            if len(common) >= 2:
                pv = navs[idx_p]
                bv = bc[idx_b]
                m = len(common) - 1
                bmk_obs = m
                bmk_ret = float(bv[-1] / bv[0] - 1.0)
                if m >= cfg.min_bmk_obs:
                    rp = pv[1:] / pv[:-1] - 1.0
                    rb = bv[1:] / bv[:-1] - 1.0
                    var_b = float(np.var(rb, ddof=1))
                    if var_b > _EPS_VAR:
                        cov_pb = float(np.cov(rp, rb, ddof=1)[0, 1])
                        beta = _safe_div(cov_pb, var_b, eps=_EPS_VAR)
                    diff = rp - rb
                    te_val = float(np.std(diff, ddof=1) * sqrt_td)
                    te = 0.0 if abs(te_val) <= _EPS_DEN else te_val

                    aligned_cal = int(common[-1] - common[0])
                    if _is_annualize_eligible(window, aligned_cal):
                        ret_p_al = float(pv[-1] / pv[0] - 1.0)
                        ret_b_al = bmk_ret
                        if (1.0 + ret_p_al > 0.0) and (1.0 + ret_b_al > 0.0):
                            try:
                                ann_p_al = (1.0 + ret_p_al) ** (cal_yr / aligned_cal) - 1.0
                                ann_b_al = (1.0 + ret_b_al) ** (cal_yr / aligned_cal) - 1.0
                            except OverflowError:
                                ann_p_al = ann_b_al = float("nan")
                            if math.isfinite(ann_p_al) and math.isfinite(ann_b_al):
                                rf_al = align_rf_forward_fill(common[1:], rf_ords, rf_rates_pct)
                                rf_al_v = rf_al[np.isfinite(rf_al)]
                                if beta is not None and len(rf_al_v) >= 1:
                                    rf_m_al = float(np.mean(rf_al_v) / 100.0)
                                    a_val = ann_p_al - (rf_m_al + beta * (ann_b_al - rf_m_al))
                                    if math.isfinite(a_val) and abs(a_val) < 1e10:
                                        alpha = float(a_val)
                                ir = _safe_div(ann_p_al - ann_b_al, te)

                win_rate, win_months = compute_monthly_win_rate(
                    common, pv, bv, min_months=cfg.min_win_months,
                )

    return {
        "start_date": d_start,
        "as_of_nav_date": d_end,
        "cal_days": cal_days,
        "obs_days": obs_days,
        "total_return": _r(total_ret, 8),
        "ann_return": _r(ann_ret, 8),
        "volatility": _r(vol, 8),
        "downside_vol": _r(downside_vol, 8),
        "max_drawdown": _r(mdd, 8),
        "mdd_peak_date": peak_d,
        "mdd_trough_date": trough_d,
        "mdd_recovery_date": rec_d,
        "current_drawdown": _r(cur_dd, 8),
        "rf_ann_mean": _r(rf_ann_mean, 8),
        "sharpe": _r(sharpe, 6),
        "sortino": _r(sortino, 6),
        "calmar": _r(calmar, 6),
        "bmk_obs_days": bmk_obs,
        "bmk_return": _r(bmk_ret, 8),
        "beta": _r(beta, 6),
        "alpha": _r(alpha, 8),
        "tracking_error": _r(te, 8),
        "info_ratio": _r(ir, 6),
        "monthly_win_rate": _r(win_rate, 8),
        "monthly_win_months": win_months,
    }


def compute_money_7d_series(
    ords: np.ndarray,
    adj_src: np.ndarray,
    *,
    cfg: MetricsConfig | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute rolling 7-day annualized yield (decimal ratio) from compounded `adj_nav_src`.

    Formula (`docs/metrics.md` §5):
        s = latest nav_date <= t - 7 days
        y7d_t = (v_t / v_s) ** (365 / (t - s).days) - 1
    filtered to `min_gap <= (t - s).days <= max_gap` and `|v_t / v_s - 1| <= max_abs_step`.
    """
    cfg = cfg or MetricsConfig()
    if len(ords) < 2:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)
    targets = ords - 7
    s_idx = np.searchsorted(ords, targets, side="right") - 1
    valid = s_idx >= 0
    if not np.any(valid):
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)

    t_pos = np.flatnonzero(valid)
    s_pos = s_idx[t_pos]
    gaps = ords[t_pos] - ords[s_pos]
    ok_gap = (gaps >= cfg.money_7d_min_gap_days) & (gaps <= cfg.money_7d_max_gap_days)
    t_pos = t_pos[ok_gap]
    s_pos = s_pos[ok_gap]
    gaps = gaps[ok_gap].astype(np.float64)
    if len(t_pos) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)

    vt = adj_src[t_pos]
    vs = adj_src[s_pos]
    ratio = vt / vs
    ok_val = (vs > 0.0) & (vt > 0.0) & np.isfinite(ratio) & (np.abs(ratio - 1.0) <= cfg.money_7d_max_abs_step)
    t_pos = t_pos[ok_val]
    ratio = ratio[ok_val]
    gaps = gaps[ok_val]
    if len(t_pos) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)

    y7d = np.power(ratio, float(cfg.money_days_per_year) / gaps) - 1.0
    fin = np.isfinite(y7d)
    return ords[t_pos[fin]], y7d[fin]


def compute_yearly_returns_for_fund(
    ts_code: str,
    ords: np.ndarray,
    vals: np.ndarray,
    *,
    is_money: bool,
    peer_group: str,
    as_of_date: date,
    cfg: MetricsConfig | None = None,
) -> list[dict]:
    """Compute calendar-year rows for `fund_yearly_return` from a fund's full series `<= as_of_date`."""
    cfg = cfg or MetricsConfig()
    if len(ords) < 2:
        return []
    first_y = date.fromordinal(int(ords[0])).year
    last_y = min(date.fromordinal(int(ords[-1])).year, as_of_date.year)
    out: list[dict] = []

    if is_money:
        y_ords, y_vals = compute_money_7d_series(ords, vals, cfg=cfg)
        if len(y_ords) == 0:
            return []
        for yr in range(first_y, last_y + 1):
            lo_ord = date(yr, 1, 1).toordinal()
            hi_ord = min(date(yr, 12, 31), as_of_date).toordinal()
            i0 = int(np.searchsorted(y_ords, lo_ord, side="left"))
            i1 = int(np.searchsorted(y_ords, hi_ord, side="right"))
            if i1 - i0 < 1:
                continue
            sd = date.fromordinal(int(y_ords[i0]))
            ed = date.fromordinal(int(y_ords[i1 - 1]))
            # Full year: had prior-year NAV, started within max_stale_days of Jan 1, and reached >= Dec 15
            has_prior = int(ords[0]) <= date(yr - 1, 12, 31).toordinal()
            near_jan1 = (sd - date(yr, 1, 1)).days <= cfg.max_stale_days
            is_full = has_prior and near_jan1 and (yr < as_of_date.year) and (ed >= date(yr, 12, 15))
            out.append({
                "ts_code": ts_code,
                "year": yr,
                "calc_version": cfg.calc_version,
                "is_money_fund": True,
                "is_full_year": is_full,
                "start_date": sd,
                "end_date": ed,
                "cal_days": (ed - sd).days,
                "obs_days": i1 - i0,
                "total_return": None,
                "volatility": None,
                "max_drawdown": None,
                "money_7d_yield_mean": _r(float(np.mean(y_vals[i0:i1])), 8),
                "peer_group": peer_group,
                "peer_rank": None,
                "peer_count": None,
                "peer_percentile": None,
                "as_of_date": as_of_date,
            })
        return out

    sqrt_td = math.sqrt(float(cfg.trading_days_per_year))
    for yr in range(first_y, last_y + 1):
        prev_ye = date(yr - 1, 12, 31).toordinal()
        jan1 = date(yr, 1, 1).toordinal()
        hi_ord = min(date(yr, 12, 31), as_of_date).toordinal()
        i_end = int(np.searchsorted(ords, hi_ord, side="right")) - 1
        if i_end < 0 or ords[i_end] < jan1:
            continue
        i_prev = int(np.searchsorted(ords, prev_ye, side="right")) - 1
        has_fresh_prev = i_prev >= 0 and (prev_ye - int(ords[i_prev])) <= cfg.max_stale_days
        if has_fresh_prev:
            i_start = i_prev
        else:
            i_start = int(np.searchsorted(ords, jan1, side="left"))
        if i_start >= i_end:
            continue
        sub_o = ords[i_start:i_end + 1]
        sub_v = vals[i_start:i_end + 1]
        sd = date.fromordinal(int(sub_o[0]))
        ed = date.fromordinal(int(sub_o[-1]))
        is_full = has_fresh_prev and (yr < as_of_date.year) and (ed >= date(yr, 12, 15))
        tot_r = float(sub_v[-1] / sub_v[0] - 1.0)
        rets = sub_v[1:] / sub_v[:-1] - 1.0
        vol: float | None = None
        if len(rets) >= 2:
            v = float(np.std(rets, ddof=1) * sqrt_td)
            vol = 0.0 if abs(v) <= _EPS_DEN else v
        mdd, _, _, _, _ = compute_drawdown_stats(sub_o, sub_v)
        out.append({
            "ts_code": ts_code,
            "year": yr,
            "calc_version": cfg.calc_version,
            "is_money_fund": False,
            "is_full_year": is_full,
            "start_date": sd,
            "end_date": ed,
            "cal_days": (ed - sd).days,
            "obs_days": len(sub_o),
            "total_return": _r(tot_r, 8),
            "volatility": _r(vol, 8),
            "max_drawdown": _r(mdd, 8),
            "money_7d_yield_mean": None,
            "peer_group": peer_group,
            "peer_rank": None,
            "peer_count": None,
            "peer_percentile": None,
            "as_of_date": as_of_date,
        })
    return out


def compute_fund_windows(
    ts_code: str,
    ords: np.ndarray,
    vals: np.ndarray,
    *,
    end_date: date,
    found_date: date | None,
    fund_type: str | None,
    invest_type: str | None,
    name: str | None,
    is_money: bool,
    rf_ords: np.ndarray,
    rf_rates_pct: np.ndarray,
    bmk_map: dict[str, tuple[np.ndarray, np.ndarray]],
    desc: dict,
    cfg: MetricsConfig,
    params_dict: dict,
) -> list[dict]:
    """Build all 10 `fund_metrics` row dicts for one fund at `end_date`."""
    bmk_code, bmk_name = assign_reference_benchmark(ts_code, fund_type, name)
    bmk_ords, bmk_closes = bmk_map.get(bmk_code, (None, None)) if bmk_code else (None, None)
    peer_group = make_peer_group(fund_type, invest_type)
    end_ord = end_date.toordinal()
    found_ord = found_date.toordinal() if found_date is not None else None

    # Truncate defensively to <= end_date
    hi = int(np.searchsorted(ords, end_ord, side="right"))
    ords = ords[:hi]
    vals = vals[:hi]
    if len(ords) == 0:
        return []

    last_ord = int(ords[-1])
    last_d = date.fromordinal(last_ord)
    is_stale = (end_ord - last_ord) > cfg.max_stale_days

    base_common = {
        "ts_code": ts_code,
        "end_date": end_date,
        "calc_version": cfg.calc_version,
        "is_money_fund": is_money,
        "is_stale": is_stale,
        "benchmark_code": bmk_code,
        "benchmark_name": bmk_name,
        "peer_group": peer_group,
        "peer_rank": None,
        "peer_count": None,
        "peer_percentile": None,
        **desc,
        "calc_params": params_dict,
    }
    empty_nav = {
        "start_date": None,
        "as_of_nav_date": last_d,
        "cal_days": None,
        "obs_days": None,
        "total_return": None,
        "ann_return": None,
        "volatility": None,
        "downside_vol": None,
        "max_drawdown": None,
        "mdd_peak_date": None,
        "mdd_trough_date": None,
        "mdd_recovery_date": None,
        "current_drawdown": None,
        "rf_ann_mean": None,
        "sharpe": None,
        "sortino": None,
        "calmar": None,
        "bmk_obs_days": None,
        "bmk_return": None,
        "beta": None,
        "alpha": None,
        "tracking_error": None,
        "info_ratio": None,
        "monthly_win_rate": None,
        "monthly_win_months": None,
        "money_7d_yield_mean": None,
        "money_7d_yield_latest": None,
    }

    rows: list[dict] = []

    if is_money:
        y_ords, y_vals = compute_money_7d_series(ords, vals, cfg=cfg)
        first_ord = int(ords[0])
        y_last_d = date.fromordinal(int(y_ords[-1])) if len(y_ords) > 0 else last_d
        mon_stale = (end_ord - int(y_ords[-1])) > cfg.max_stale_days if len(y_ords) > 0 else is_stale
        for win in WINDOWS:
            rec = {**base_common, **empty_nav, "is_stale": mon_stale, "window": win, "is_complete": False}
            if len(y_ords) == 0:
                rows.append(rec)
                continue
            if win == "inception":
                rec.update({
                    "is_complete": True,
                    "start_date": date.fromordinal(int(y_ords[0])),
                    "as_of_nav_date": y_last_d,
                    "cal_days": int(y_ords[-1] - y_ords[0]),
                    "obs_days": len(y_ords),
                    "money_7d_yield_mean": _r(float(np.mean(y_vals)), 8),
                    "money_7d_yield_latest": _r(float(y_vals[-1]), 8),
                })
                rows.append(rec)
                continue
            # Anchor money-fund rolling windows at the latest VALID 7d-yield date `y_last_d`
            # (handles both Tushare's 2026-06-12 feed freeze and sparse frozen liquidation tail rows
            # such as 000856.OF / 070028.OF where raw NAV lags past the final valid 7d-yield date).
            tgt = window_target_start(y_last_d, win)
            assert tgt is not None
            tgt_ord = tgt.toordinal()
            if first_ord > tgt_ord or (found_ord is not None and found_ord > tgt_ord):
                rows.append(rec)
                continue
            i0 = int(np.searchsorted(y_ords, tgt_ord, side="left"))
            if i0 < len(y_ords) and (int(y_ords[i0]) - tgt_ord) <= max_start_lag_days(win, cfg):
                sub_o = y_ords[i0:]
                sub_y = y_vals[i0:]
                rec.update({
                    "is_complete": True,
                    "start_date": date.fromordinal(int(sub_o[0])),
                    "as_of_nav_date": date.fromordinal(int(sub_o[-1])),
                    "cal_days": int(sub_o[-1] - sub_o[0]),
                    "obs_days": len(sub_o),
                    "money_7d_yield_mean": _r(float(np.mean(sub_y)), 8),
                    "money_7d_yield_latest": _r(float(sub_y[-1]), 8),
                })
            rows.append(rec)
        return rows

    # Regular NAV funds (`fund_nav_adj v2`)
    first_ord = int(ords[0])
    for win in WINDOWS:
        rec = {**base_common, **empty_nav, "window": win, "is_complete": False}
        if win == "inception":
            if len(ords) >= 2 and ords[0] < ords[-1]:
                m = compute_nav_window_metrics(
                    ords, vals, window=win,
                    rf_ords=rf_ords, rf_rates_pct=rf_rates_pct,
                    bmk_ords=bmk_ords, bmk_closes=bmk_closes, cfg=cfg,
                )
                rec.update(m)
                rec["is_complete"] = True
            rows.append(rec)
            continue

        if is_stale:
            rows.append(rec)
            continue
        tgt = window_target_start(end_date, win)
        assert tgt is not None
        tgt_ord = tgt.toordinal()
        if first_ord > tgt_ord or (found_ord is not None and found_ord > tgt_ord):
            rows.append(rec)
            continue
        i_start = int(np.searchsorted(ords, tgt_ord, side="right")) - 1
        if (
            i_start < 0
            or i_start >= len(ords) - 1
            or (tgt_ord - int(ords[i_start])) > max_start_lag_days(win, cfg)
        ):
            rows.append(rec)
            continue
        m = compute_nav_window_metrics(
            ords[i_start:], vals[i_start:], window=win,
            rf_ords=rf_ords, rf_rates_pct=rf_rates_pct,
            bmk_ords=bmk_ords, bmk_closes=bmk_closes, cfg=cfg,
        )
        rec.update(m)
        rec["is_complete"] = True
        rows.append(rec)
    return rows


# ---------------------------------------------------------------------
# Database loaders & PIT descriptive snapshot
# ---------------------------------------------------------------------


def _empty_desc() -> dict:
    return {
        "mgmt_fee_pct": None,
        "cust_fee_pct": None,
        "sales_fee_pct": None,
        "total_fee_rate_pct": None,
        "sales_fee_known": False,
        "top10_holding_ratio": None,
        "top10_report_date": None,
        "mgr_tenure_years": None,
        "mgr_count": None,
        "mgr_has_null_begin": False,
        "latest_net_asset": None,
        "latest_scale_date": None,
        "scale_change_qoq": None,
        "scale_change_yoy": None,
    }


def _load_benchmarks_and_rf(
    eng: Engine,
    end_date: date,
    cfg: MetricsConfig,
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], np.ndarray, np.ndarray]:
    bmk_codes = sorted(BENCHMARK_NAMES.keys())
    bmk_map: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT ts_code, trade_date, close::float8
            FROM index_daily
            WHERE ts_code = ANY(:codes)
              AND trade_date <= :ed
              AND close IS NOT NULL AND close > 0
            ORDER BY ts_code, trade_date
        """), {"codes": bmk_codes, "ed": end_date}).fetchall()
        grouped_o: dict[str, list[int]] = defaultdict(list)
        grouped_v: dict[str, list[float]] = defaultdict(list)
        for tc, td, cl in rows:
            grouped_o[tc].append(td.toordinal())
            grouped_v[tc].append(float(cl))
        for tc in grouped_o:
            bmk_map[tc] = (
                np.asarray(grouped_o[tc], dtype=np.int64),
                np.asarray(grouped_v[tc], dtype=np.float64),
            )

        rf_rows = c.execute(text("""
            SELECT rate_date, rate::float8
            FROM risk_free_rate
            WHERE rate_type = :rt AND tenor = :ten AND source = :src
              AND rate_date <= :ed AND rate IS NOT NULL
            ORDER BY rate_date
        """), {"rt": cfg.rf_type, "ten": cfg.rf_tenor, "src": cfg.rf_source, "ed": end_date}).fetchall()
    rf_ords = np.asarray([d.toordinal() for d, _ in rf_rows], dtype=np.int64)
    rf_rates = np.asarray([float(v) for _, v in rf_rows], dtype=np.float64)
    return bmk_map, rf_ords, rf_rates


def _load_pit_descriptive_base(
    eng: Engine,
    end_date: date,
    fund_rows: list[tuple],
) -> tuple[dict[str, dict], dict[tuple[str, date], float]]:
    """Pre-load PIT fee rates, manager tenure & unified whole-fund merged scale in 4 fast SQL queries.

    `fund_rows` rows contain:
      `(ts_code, name, fund_type, invest_type, status, found_date, m_fee, c_fee, main_code, delist_date, due_date)`.
    """
    desc_map: dict[str, dict] = {}
    fund_fees: dict[str, tuple[float | None, float | None]] = {}
    delisted_set: set[str] = set()
    target_group: dict[str, str] = {}
    for tc, _nm, _ft, _it, st, _fd, m_fee, c_fee, mc, dlist_d, due_d in fund_rows:
        desc_map[tc] = _empty_desc()
        fund_fees[tc] = (
            float(m_fee) if m_fee is not None else None,
            float(c_fee) if c_fee is not None else None,
        )
        if is_delisted_as_of(st, dlist_d, due_d, end_date):
            delisted_set.add(tc)
        target_group[tc] = mc or tc

    with eng.connect() as c:
        # 1. AkShare scalar operating fees (fallback for null m_fee/c_fee + sales service fee)
        ak_fees: dict[str, dict[str, float]] = defaultdict(dict)
        for tc, ft, rate in c.execute(text("""
            SELECT DISTINCT ON (ts_code, fee_type) ts_code, fee_type, rate::float8
            FROM fund_fee_schedule
            WHERE source = 'akshare'
              AND fee_type IN ('管理费', '托管费', '销售服务费')
              AND rate IS NOT NULL
            ORDER BY ts_code, fee_type, fetched_at DESC
        """)).fetchall():
            ak_fees[tc][ft] = float(rate)

        for tc, d in desc_map.items():
            mf, cf = fund_fees[tc]
            akf = ak_fees.get(tc, {})
            if mf is None and "管理费" in akf:
                mf = akf["管理费"]
            if cf is None and "托管费" in akf:
                cf = akf["托管费"]
            sf = akf.get("销售服务费")
            d["mgmt_fee_pct"] = _r(mf, 4)
            d["cust_fee_pct"] = _r(cf, 4)
            d["sales_fee_pct"] = _r(sf, 4)
            d["sales_fee_known"] = sf is not None
            if mf is not None and cf is not None:
                d["total_fee_rate_pct"] = _r(mf + cf + (sf if sf is not None else 0.0), 4)

        # 2. Active managers at `end_date` (excluding begin_date IS NULL from tenure per HANDOFF §4,
        #    and suppressing ghost unclosed rows on funds already delisted prior to `end_date`)
        mgr_rows = c.execute(text("""
            SELECT ts_code,
                   count(*) AS active_cnt,
                   min(begin_date) FILTER (WHERE begin_date IS NOT NULL) AS earliest_begin,
                   bool_or(begin_date IS NULL) AS has_null_begin
            FROM fund_manager
            WHERE (begin_date IS NULL OR begin_date <= :ed)
              AND (end_date IS NULL OR end_date >= :ed)
            GROUP BY ts_code
        """), {"ed": end_date}).fetchall()
        for tc, cnt, eb, hnb in mgr_rows:
            if tc in desc_map and tc not in delisted_set:
                desc_map[tc]["mgr_count"] = int(cnt)
                desc_map[tc]["mgr_has_null_begin"] = bool(hnb)
                if eb is not None:
                    desc_map[tc]["mgr_tenure_years"] = _r((end_date - eb).days / CAL_DAYS_PER_YEAR, 4)

        # 3. Full ts_code -> main_code lineage map so even single-fund recomputes merge all siblings
        all_group: dict[str, str] = {
            tc: (mc or tc)
            for tc, mc in c.execute(text("SELECT ts_code, main_code FROM fund")).fetchall()
        }

        # 4. PIT net_asset from `fund_share_scale` (source='tushare', net_asset > 0)
        #    Unified to whole-fund merged NAV via `resolve_merged_net_asset` to bridge Tushare's
        #    regime shift (<= 2026-03-31 per-share vs >= 2026-06-30 whole-fund merged).
        scale_rows = c.execute(text("""
            SELECT ts_code, end_date, net_asset::float8
            FROM fund_share_scale
            WHERE source = 'tushare'
              AND ts_code != 'MARKET'
              AND net_asset IS NOT NULL AND net_asset > 0
              AND COALESCE(ann_date, ann_date_est, end_date) <= :ed
            ORDER BY end_date, ts_code
        """), {"ed": end_date}).fetchall()

    grp_vals: dict[tuple[str, date], list[float]] = defaultdict(list)
    own_last_date: dict[str, date] = {}
    own_last_q_date: dict[str, date] = {}
    q_md = {(3, 31), (6, 30), (9, 30), (12, 31)}
    for tc, ed, na in scale_rows:
        fna = float(na)
        gk = all_group.get(tc, tc)
        grp_vals[(gk, ed)].append(fna)
        if tc in desc_map:
            prev_d = own_last_date.get(tc)
            if prev_d is None or ed > prev_d:
                own_last_date[tc] = ed
            if (ed.month, ed.day) in q_md:
                prev_qd = own_last_q_date.get(tc)
                if prev_qd is None or ed > prev_qd:
                    own_last_q_date[tc] = ed

    merged_na: dict[tuple[str, date], float] = {}
    q_by_group: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for (gk, ed), vals in grp_vals.items():
        mna = resolve_merged_net_asset(vals)
        if mna is None:
            continue
        merged_na[(gk, ed)] = mna
        if (ed.month, ed.day) in q_md:
            q_by_group[gk].append((ed, mna))
    for gk in q_by_group:
        q_by_group[gk].sort(key=lambda x: x[0])

    # Numeric(24, 4) stores up to 1e20 - 1; pass max_abs=1e19 so >= 1,000 亿 mega-funds are never nulled!
    for tc, d in desc_map.items():
        gk = target_group[tc]
        lqd = own_last_q_date.get(tc)
        if lqd is not None:
            pts = [p for p in q_by_group.get(gk, ()) if p[0] <= lqd]
            if pts:
                ld, lna = pts[-1]
                d["latest_net_asset"] = _r(lna, 4, max_abs=1e19)
                d["latest_scale_date"] = ld
                # Prior quarter-end: gap in [60, 130] days (pick closest to 91d)
                best_q: tuple[int, float] | None = None
                # Year-ago quarter-end: gap in [330, 400] days (pick closest to 365d)
                best_y: tuple[int, float] | None = None
                for pdt, pna in pts[:-1]:
                    gap = (ld - pdt).days
                    if 60 <= gap <= 130:
                        err = abs(gap - 91)
                        if best_q is None or err < best_q[0]:
                            best_q = (err, pna)
                    if 330 <= gap <= 400:
                        err = abs(gap - 365)
                        if best_y is None or err < best_y[0]:
                            best_y = (err, pna)
                if best_q is not None and best_q[1] > 0:
                    d["scale_change_qoq"] = _r(_safe_div(lna - best_q[1], best_q[1], max_abs=1e10), 8)
                if best_y is not None and best_y[1] > 0:
                    d["scale_change_yoy"] = _r(_safe_div(lna - best_y[1], best_y[1], max_abs=1e10), 8)
                continue
        ld_any = own_last_date.get(tc)
        if ld_any is not None:
            mna = merged_na.get((gk, ld_any))
            if mna is not None:
                d["latest_net_asset"] = _r(mna, 4, max_abs=1e19)
                d["latest_scale_date"] = ld_any

    return desc_map, merged_na


def _populate_top10_ratios(
    eng: Engine,
    codes: list[str] | None,
    end_date: date,
    desc_map: dict[str, dict],
    merged_na: dict[tuple[str, date], float],
    group_by_code: dict[str, str],
    name_by_code: dict[str, str | None],
) -> None:
    """Populate PIT `top10_holding_ratio` & `top10_report_date` for target funds.

    Uses a single parallel sequential scan over `is_top10 = true` rows when computing > 200 funds
    (~18s vs ~187s+ of random index probes), and indexed `ts_code = ANY(:codes)` for small subsets.
    Computes `sum(top10 mkv * unit_mult) / merged_net_asset` (`tushare`=1, `akshare`=10000),
    validating `0 <= ratio <= 1.00`, and suppressing Tushare ETF feeder funds (`%联接%`) where
    Tushare copies the master ETF's stock `mkv` onto the smaller feeder fund.
    """
    if codes is not None and not codes:
        return

    best: dict[str, tuple[tuple[date, int, date], str, float | None, float | None]] = {}
    min_d = date(1900, 1, 1)

    if codes is not None and len(codes) <= TOP10_SCAN_SUBSET_THRESHOLD:
        sql = text("""
            SELECT ts_code, end_date, ann_date, source,
                   sum(mkv)::float8 AS top10_mkv,
                   sum(stk_mkv_ratio)::float8 AS sum_ratio
            FROM fund_stock_holding
            WHERE ts_code = ANY(:codes)
              AND is_top10 = true
              AND COALESCE(ann_date, ann_date_est) <= :ed
            GROUP BY ts_code, end_date, ann_date, source
        """)
        params: dict = {"codes": codes, "ed": end_date}
    else:
        # Single-pass scan aggregated per report; picks latest PIT report per ts_code in Python
        # so PostgreSQL avoids sorting all 23M rows.
        sql = text("""
            SELECT ts_code, end_date, ann_date, source,
                   sum(mkv)::float8 AS top10_mkv,
                   sum(stk_mkv_ratio)::float8 AS sum_ratio
            FROM fund_stock_holding
            WHERE is_top10 = true
              AND COALESCE(ann_date, ann_date_est) <= :ed
            GROUP BY ts_code, end_date, ann_date, source
        """)
        params = {"ed": end_date}

    with eng.connect() as c:
        result = c.execute(sql, params)
        while True:
            chunk = result.fetchmany(50_000)
            if not chunk:
                break
            for tc, rep_d, ann_d, src, t10_mkv, sum_ratio in chunk:
                if tc not in desc_map:
                    continue
                rank_key = (rep_d, 1 if src == "tushare" else 0, ann_d or min_d)
                prev = best.get(tc)
                if prev is None or rank_key > prev[0]:
                    best[tc] = (rank_key, src, t10_mkv, sum_ratio)

    for tc, ((rep_d, _, _), src, t10_mkv, sum_ratio) in best.items():
        d = desc_map[tc]
        if src == "tushare" and is_etf_feeder_name(name_by_code.get(tc)):
            d["top10_report_date"] = None
            d["top10_holding_ratio"] = None
            continue
        d["top10_report_date"] = rep_d
        ratio: float | None = None
        gk = group_by_code.get(tc, tc)
        na = merged_na.get((gk, rep_d))
        if t10_mkv is not None and t10_mkv >= 0 and na is not None and na > 0:
            mult = 10000.0 if src == "akshare" else 1.0
            cand = (float(t10_mkv) * mult) / na
            if 0.0 <= cand <= 1.0:
                ratio = cand
        if ratio is None and src == "akshare" and sum_ratio is not None:
            cand = float(sum_ratio) / 100.0
            if 0.0 <= cand <= 1.0:
                ratio = cand
        d["top10_holding_ratio"] = _r(ratio, 8)


def update_peer_rankings(
    eng: Engine,
    *,
    end_date: date,
    calc_version: str = DEFAULT_CALC_VERSION,
    max_stale_days: int = DEFAULT_MAX_STALE_DAYS,
    update_yearly: bool = True,
) -> dict:
    """Compute exact competition `RANK()` & `peer_percentile = rank / count` in PostgreSQL."""
    t0 = time.time()
    with eng.begin() as c:
        # Reset first so reruns clear any previously ranked rows that became stale/incomplete
        c.execute(text("""
            UPDATE fund_metrics
            SET peer_rank = NULL, peer_count = NULL, peer_percentile = NULL
            WHERE end_date = :ed AND calc_version = :ver
        """), {"ed": end_date, "ver": calc_version})

        # Non-money funds: complete & non-stale & total_return IS NOT NULL
        r_nav = c.execute(text("""
            WITH ranked AS (
                SELECT ts_code, "window",
                       RANK() OVER (
                           PARTITION BY "window", peer_group
                           ORDER BY total_return DESC
                       ) AS rnk,
                       COUNT(*) OVER (
                           PARTITION BY "window", peer_group
                       ) AS cnt
                FROM fund_metrics
                WHERE end_date = :ed
                  AND calc_version = :ver
                  AND is_money_fund = false
                  AND is_complete = true
                  AND is_stale = false
                  AND total_return IS NOT NULL
            )
            UPDATE fund_metrics m
            SET peer_rank = r.rnk,
                peer_count = r.cnt,
                peer_percentile = round(r.rnk::numeric / r.cnt::numeric, 8)
            FROM ranked r
            WHERE m.ts_code = r.ts_code
              AND m."window" = r."window"
              AND m.end_date = :ed
              AND m.calc_version = :ver
        """), {"ed": end_date, "ver": calc_version}).rowcount

        # Money-market funds: dynamic reference date = median as_of_nav_date of live money funds
        # (automatically equals end_date historically and 2026-06-12 when Tushare froze money feed)
        money_ref = c.execute(text("""
            SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY m.as_of_nav_date)
            FROM fund_metrics m
            JOIN fund f ON f.ts_code = m.ts_code
            WHERE m.end_date = :ed
              AND m.calc_version = :ver
              AND m."window" = 'inception'
              AND m.is_money_fund = true
              AND f.status = 'L'
              AND m.as_of_nav_date IS NOT NULL
        """), {"ed": end_date, "ver": calc_version}).scalar()
        r_mon = 0
        if money_ref is not None:
            cutoff = money_ref - timedelta(days=max_stale_days)
            r_mon = c.execute(text("""
                WITH ranked AS (
                    SELECT ts_code, "window",
                           RANK() OVER (
                               PARTITION BY "window", peer_group
                               ORDER BY money_7d_yield_mean DESC
                           ) AS rnk,
                           COUNT(*) OVER (
                               PARTITION BY "window", peer_group
                           ) AS cnt
                    FROM fund_metrics
                    WHERE end_date = :ed
                      AND calc_version = :ver
                      AND is_money_fund = true
                      AND is_complete = true
                      AND money_7d_yield_mean IS NOT NULL
                      AND as_of_nav_date >= :cutoff
                )
                UPDATE fund_metrics m
                SET peer_rank = r.rnk,
                    peer_count = r.cnt,
                    peer_percentile = round(r.rnk::numeric / r.cnt::numeric, 8)
                FROM ranked r
                WHERE m.ts_code = r.ts_code
                  AND m."window" = r."window"
                  AND m.end_date = :ed
                  AND m.calc_version = :ver
            """), {"ed": end_date, "ver": calc_version, "cutoff": cutoff}).rowcount

        r_yr_nav = 0
        r_yr_mon = 0
        if update_yearly:
            c.execute(text("""
                UPDATE fund_yearly_return
                SET peer_rank = NULL, peer_count = NULL, peer_percentile = NULL
                WHERE calc_version = :ver
            """), {"ver": calc_version})
            r_yr_nav = c.execute(text("""
                WITH ranked AS (
                    SELECT ts_code, year,
                           RANK() OVER (
                               PARTITION BY year, peer_group
                               ORDER BY total_return DESC
                           ) AS rnk,
                           COUNT(*) OVER (
                               PARTITION BY year, peer_group
                           ) AS cnt
                    FROM fund_yearly_return
                    WHERE calc_version = :ver
                      AND is_money_fund = false
                      AND is_full_year = true
                      AND total_return IS NOT NULL
                )
                UPDATE fund_yearly_return y
                SET peer_rank = r.rnk,
                    peer_count = r.cnt,
                    peer_percentile = round(r.rnk::numeric / r.cnt::numeric, 8)
                FROM ranked r
                WHERE y.ts_code = r.ts_code
                  AND y.year = r.year
                  AND y.calc_version = :ver
            """), {"ver": calc_version}).rowcount
            r_yr_mon = c.execute(text("""
                WITH ranked AS (
                    SELECT ts_code, year,
                           RANK() OVER (
                               PARTITION BY year, peer_group
                               ORDER BY money_7d_yield_mean DESC
                           ) AS rnk,
                           COUNT(*) OVER (
                               PARTITION BY year, peer_group
                           ) AS cnt
                    FROM fund_yearly_return
                    WHERE calc_version = :ver
                      AND is_money_fund = true
                      AND is_full_year = true
                      AND money_7d_yield_mean IS NOT NULL
                )
                UPDATE fund_yearly_return y
                SET peer_rank = r.rnk,
                    peer_count = r.cnt,
                    peer_percentile = round(r.rnk::numeric / r.cnt::numeric, 8)
                FROM ranked r
                WHERE y.ts_code = r.ts_code
                  AND y.year = r.year
                  AND y.calc_version = :ver
            """), {"ver": calc_version}).rowcount

    res = {
        "metrics_ranked_nav": int(r_nav or 0),
        "metrics_ranked_money": int(r_mon or 0),
        "money_ref_date": str(money_ref) if money_ref else None,
        "yearly_ranked_nav": int(r_yr_nav or 0),
        "yearly_ranked_money": int(r_yr_mon or 0),
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("update_peer_rankings done: %s", res)
    return res


def calculate_m5_metrics_all(
    *,
    end_date: date | None = None,
    codes: Iterable[str] | None = None,
    calc_version: str = DEFAULT_CALC_VERSION,
    batch_size: int = 500,
    compute_yearly: bool = True,
    compute_peers: bool = True,
    engine: Engine | None = None,
) -> dict:
    """End-to-end deterministic calculation for `fund_metrics` and `fund_yearly_return`."""
    t0 = time.time()
    eng = engine or get_engine()
    cfg = MetricsConfig(calc_version=calc_version)
    params_dict = cfg.to_dict()

    with eng.connect() as c:
        if end_date is None:
            end_date = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
            if end_date is None:
                raise RuntimeError("fund_nav is empty; cannot determine default end_date")
        if codes is None:
            fund_rows = c.execute(text("""
                SELECT ts_code, name, fund_type, invest_type, status, found_date,
                       m_fee, c_fee, main_code, delist_date, due_date
                FROM fund
                ORDER BY ts_code
            """)).fetchall()
        else:
            cl = sorted({str(x).strip() for x in codes if str(x).strip()})
            fund_rows = c.execute(text("""
                SELECT ts_code, name, fund_type, invest_type, status, found_date,
                       m_fee, c_fee, main_code, delist_date, due_date
                FROM fund
                WHERE ts_code = ANY(:codes)
                ORDER BY ts_code
            """), {"codes": cl}).fetchall()

    log.info("M5 start: end_date=%s calc_version=%s total_funds=%d", end_date, calc_version, len(fund_rows))

    t_ref = time.time()
    bmk_map, rf_ords, rf_rates = _load_benchmarks_and_rf(eng, end_date, cfg)
    log.info(
        "Loaded %d benchmarks & %d Shibor 3M points (%.1fs)",
        len(bmk_map), len(rf_ords), time.time() - t_ref,
    )

    t_desc = time.time()
    desc_map, merged_na = _load_pit_descriptive_base(eng, end_date, fund_rows)
    log.info("Loaded PIT fees/managers/scales for %d funds (%.1fs)", len(desc_map), time.time() - t_desc)

    meta_by_code = {r[0]: r for r in fund_rows}
    group_by_code = {r[0]: (r[8] or r[0]) for r in fund_rows}
    name_by_code = {r[0]: r[1] for r in fund_rows}
    money_codes = [r[0] for r in fund_rows if is_money_like_fund(r[0], r[2])]
    nav_codes = [r[0] for r in fund_rows if not is_money_like_fund(r[0], r[2])]

    # Populate top-10 holding ratio for non-money funds (single-pass full scan or indexed subset)
    t_h = time.time()
    _populate_top10_ratios(
        eng,
        None if codes is None else nav_codes,
        end_date,
        desc_map,
        merged_na,
        group_by_code,
        name_by_code,
    )
    log.info("Loaded PIT top-10 stock holding ratios (%.1fs)", time.time() - t_h)

    metrics_buf: list[dict] = []
    yearly_buf: list[dict] = []
    metrics_sent = 0
    yearly_sent = 0
    nav_funds_written = 0
    money_funds_written = 0
    _peer_cols = ["peer_rank", "peer_count", "peer_percentile"]

    def _flush(force_flush: bool = False) -> None:
        nonlocal metrics_buf, yearly_buf, metrics_sent, yearly_sent
        if metrics_buf and (force_flush or len(metrics_buf) >= 20_000):
            dfm = pd.DataFrame(metrics_buf)
            if not compute_peers:
                dfm = dfm.drop(columns=_peer_cols, errors="ignore")
            with eng.begin() as conn:
                metrics_sent += upsert(
                    FundMetrics.__table__, dfm,
                    ["ts_code", "end_date", "window", "calc_version"], conn=conn,
                )
            metrics_buf = []
        if yearly_buf and (force_flush or len(yearly_buf) >= 20_000):
            dfy = pd.DataFrame(yearly_buf)
            if not compute_peers:
                dfy = dfy.drop(columns=_peer_cols, errors="ignore")
            with eng.begin() as conn:
                yearly_sent += upsert(
                    FundYearlyReturn.__table__, dfy,
                    ["ts_code", "year", "calc_version"], conn=conn,
                )
            yearly_buf = []

    # 1. Regular NAV funds from `fund_nav_adj` (calc_version='v2', adj_nav IS NOT NULL)
    for start in range(0, len(nav_codes), batch_size):
        batch = nav_codes[start:start + batch_size]
        with eng.connect() as c:
            qrows = c.execute(text("""
                SELECT ts_code, nav_date, adj_nav::float8
                FROM fund_nav_adj
                WHERE ts_code = ANY(:codes)
                  AND calc_version = :nver
                  AND nav_date <= :ed
                  AND adj_nav IS NOT NULL AND adj_nav > 0
                ORDER BY ts_code, nav_date
            """), {"codes": batch, "nver": cfg.nav_adj_version, "ed": end_date}).fetchall()

        grp_o: dict[str, list[int]] = defaultdict(list)
        grp_v: dict[str, list[float]] = defaultdict(list)
        for tc, nd, av in qrows:
            grp_o[tc].append(nd.toordinal())
            grp_v[tc].append(float(av))

        for tc in batch:
            ol = grp_o.get(tc)
            if not ol:
                continue
            _, nm, ft, it, _st, fd, _, _, _, _, _ = meta_by_code[tc]
            oa = np.asarray(ol, dtype=np.int64)
            va = np.asarray(grp_v[tc], dtype=np.float64)
            mrows = compute_fund_windows(
                tc, oa, va,
                end_date=end_date, found_date=fd, fund_type=ft, invest_type=it, name=nm,
                is_money=False, rf_ords=rf_ords, rf_rates_pct=rf_rates, bmk_map=bmk_map,
                desc=desc_map[tc], cfg=cfg, params_dict=params_dict,
            )
            if mrows:
                nav_funds_written += 1
                metrics_buf.extend(mrows)
            if compute_yearly:
                yearly_buf.extend(compute_yearly_returns_for_fund(
                    tc, oa, va, is_money=False, peer_group=make_peer_group(ft, it),
                    as_of_date=end_date, cfg=cfg,
                ))

        _flush()
        done = min(start + batch_size, len(nav_codes))
        if done % 2000 == 0 or done == len(nav_codes):
            log.info(
                "NAV funds progress %d/%d | written=%d metrics_sent=%d yearly_sent=%d (%.1fs)",
                done, len(nav_codes), nav_funds_written, metrics_sent, yearly_sent, time.time() - t0,
            )

    # 2. Money-market / amortized-cost funds from `fund_nav.adj_nav_src`
    for start in range(0, len(money_codes), batch_size):
        batch = money_codes[start:start + batch_size]
        with eng.connect() as c:
            qrows = c.execute(text("""
                SELECT ts_code, nav_date, adj_nav_src::float8
                FROM fund_nav
                WHERE ts_code = ANY(:codes)
                  AND nav_date <= :ed
                  AND adj_nav_src IS NOT NULL AND adj_nav_src > 0
                ORDER BY ts_code, nav_date
            """), {"codes": batch, "ed": end_date}).fetchall()

        grp_o = defaultdict(list)
        grp_v = defaultdict(list)
        for tc, nd, av in qrows:
            grp_o[tc].append(nd.toordinal())
            grp_v[tc].append(float(av))

        for tc in batch:
            ol = grp_o.get(tc)
            if not ol:
                continue
            _, nm, ft, it, _st, fd, _, _, _, _, _ = meta_by_code[tc]
            oa = np.asarray(ol, dtype=np.int64)
            va = np.asarray(grp_v[tc], dtype=np.float64)
            mrows = compute_fund_windows(
                tc, oa, va,
                end_date=end_date, found_date=fd, fund_type=ft, invest_type=it, name=nm,
                is_money=True, rf_ords=rf_ords, rf_rates_pct=rf_rates, bmk_map=bmk_map,
                desc=desc_map[tc], cfg=cfg, params_dict=params_dict,
            )
            if mrows:
                money_funds_written += 1
                metrics_buf.extend(mrows)
            if compute_yearly:
                yearly_buf.extend(compute_yearly_returns_for_fund(
                    tc, oa, va, is_money=True, peer_group=make_peer_group(ft, it),
                    as_of_date=end_date, cfg=cfg,
                ))
        _flush()

    _flush(force_flush=True)
    log.info(
        "Metrics & yearly upsert done: nav_funds=%d money_funds=%d metrics_rows=%d yearly_rows=%d (%.1fs)",
        nav_funds_written, money_funds_written, metrics_sent, yearly_sent, time.time() - t0,
    )

    peer_stats: dict = {}
    if compute_peers:
        peer_stats = update_peer_rankings(
            eng, end_date=end_date, calc_version=calc_version,
            max_stale_days=cfg.max_stale_days, update_yearly=compute_yearly,
        )

    summary = {
        "end_date": str(end_date),
        "calc_version": calc_version,
        "calc_params": params_dict,
        "total_funds_scanned": len(fund_rows),
        "nav_funds_written": nav_funds_written,
        "money_funds_written": money_funds_written,
        "metrics_rows_upserted": metrics_sent,
        "yearly_rows_upserted": yearly_sent,
        "peer_rankings": peer_stats,
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("M5 done in %.1fs: nav=%d money=%d metrics=%d yearly=%d",
             summary["elapsed_s"], nav_funds_written, money_funds_written, metrics_sent, yearly_sent)
    return summary
