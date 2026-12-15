"""Pure stateless deterministic fund metrics mathematics (`docs/metrics.md`).

Zero database, SQLAlchemy, I/O, or network dependencies — 100% offline unit-testable.
Imported directly by both `fund_quant.calc.metrics` (batch engine) and read-only
`fund_quant.dashboard` transforms/repositories.
"""
from __future__ import annotations

import calendar
import math
import re
from datetime import date, timedelta

from dataclasses import dataclass

import numpy as np

from ..domain import (
    DEFAULT_CALC_VERSION,
    DEFAULT_NAV_ADJ_VERSION,
    SUB_YEAR_WINDOWS,
    WINDOWS,
    YEAR_PLUS_WINDOWS,
    is_money_like_fund,
)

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


def merge_money_7d_series(
    derived_ords: np.ndarray,
    derived_vals: np.ndarray,
    official_ords: np.ndarray | None,
    official_vals: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Merge official `fund_money_yield` 7d yields (decimal ratio) with `adj_nav_src`-derived series.

    Precedence:
    - Official published 7d yields win on any overlapping date (exact AkShare/Eastmoney series).
    - `adj_nav_src`-derived yields fill any historical dates absent from `fund_money_yield`
      (e.g. delisted funds, floating-NAV money funds, or pre-history gaps).
    Returns strictly ascending `(ords, vals)` with finite values only.
    """
    has_off = official_ords is not None and official_vals is not None and len(official_ords) > 0
    if not has_off:
        return derived_ords, derived_vals

    merged: dict[int, float] = {}
    if len(derived_ords) > 0:
        for o, v in zip(derived_ords.tolist(), derived_vals.tolist()):
            if math.isfinite(v):
                merged[int(o)] = float(v)
    assert official_ords is not None and official_vals is not None
    for o, v in zip(official_ords.tolist(), official_vals.tolist()):
        if math.isfinite(v):
            merged[int(o)] = float(v)
    if not merged:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)
    keys = sorted(merged.keys())
    return (
        np.asarray(keys, dtype=np.int64),
        np.asarray([merged[k] for k in keys], dtype=np.float64),
    )


def compute_yearly_returns_for_fund(
    ts_code: str,
    ords: np.ndarray,
    vals: np.ndarray,
    *,
    is_money: bool,
    peer_group: str,
    as_of_date: date,
    cfg: MetricsConfig | None = None,
    official_y_ords: np.ndarray | None = None,
    official_y_vals: np.ndarray | None = None,
) -> list[dict]:
    """Compute calendar-year rows for `fund_yearly_return` from a fund's full series `<= as_of_date`."""
    cfg = cfg or MetricsConfig()
    out: list[dict] = []

    if is_money:
        as_of_ord = as_of_date.toordinal()
        off_o: np.ndarray | None = None
        off_v: np.ndarray | None = None
        if official_y_ords is not None and official_y_vals is not None and len(official_y_ords) > 0:
            hi_off = int(np.searchsorted(official_y_ords, as_of_ord, side="right"))
            off_o = official_y_ords[:hi_off]
            off_v = official_y_vals[:hi_off]
        d_ords, d_vals = compute_money_7d_series(ords, vals, cfg=cfg) if len(ords) >= 2 else (
            np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64),
        )
        y_ords, y_vals = merge_money_7d_series(d_ords, d_vals, off_o, off_v)
        if len(y_ords) == 0:
            return []
        earliest_ord = min(int(ords[0]), int(y_ords[0])) if len(ords) > 0 else int(y_ords[0])
        first_y = date.fromordinal(int(y_ords[0])).year
        last_y = min(date.fromordinal(int(y_ords[-1])).year, as_of_date.year)
        for yr in range(first_y, last_y + 1):
            lo_ord = date(yr, 1, 1).toordinal()
            hi_ord = min(date(yr, 12, 31), as_of_date).toordinal()
            i0 = int(np.searchsorted(y_ords, lo_ord, side="left"))
            i1 = int(np.searchsorted(y_ords, hi_ord, side="right"))
            if i1 - i0 < 1:
                continue
            sd = date.fromordinal(int(y_ords[i0]))
            ed = date.fromordinal(int(y_ords[i1 - 1]))
            # Full year: had prior-year data, started within max_stale_days of Jan 1, and reached >= Dec 15
            has_prior = earliest_ord <= date(yr - 1, 12, 31).toordinal()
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

    if len(ords) < 2:
        return []
    first_y = date.fromordinal(int(ords[0])).year
    last_y = min(date.fromordinal(int(ords[-1])).year, as_of_date.year)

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


_NULL_NAV_FIELDS: dict[str, None] = {
    "start_date": None,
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


def _build_base_metric_row(
    ts_code: str,
    *,
    end_date: date,
    as_of_nav_date: date,
    is_money: bool,
    is_stale: bool,
    bmk_code: str | None,
    bmk_name: str | None,
    peer_group: str,
    desc: dict,
    cfg: MetricsConfig,
    params_dict: dict,
) -> dict:
    return {
        "ts_code": ts_code,
        "end_date": end_date,
        "calc_version": cfg.calc_version,
        "is_money_fund": is_money,
        "is_complete": False,
        "is_stale": is_stale,
        "as_of_nav_date": as_of_nav_date,
        **_NULL_NAV_FIELDS,
        "benchmark_code": bmk_code,
        "benchmark_name": bmk_name,
        "peer_group": peer_group,
        "peer_rank": None,
        "peer_count": None,
        "peer_percentile": None,
        **desc,
        "calc_params": params_dict,
    }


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
    official_y_ords: np.ndarray | None = None,
    official_y_vals: np.ndarray | None = None,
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
    off_o: np.ndarray | None = None
    off_v: np.ndarray | None = None
    if official_y_ords is not None and official_y_vals is not None and len(official_y_ords) > 0:
        hi_off = int(np.searchsorted(official_y_ords, end_ord, side="right"))
        off_o = official_y_ords[:hi_off]
        off_v = official_y_vals[:hi_off]

    has_off = is_money and off_o is not None and len(off_o) > 0
    if len(ords) == 0 and not has_off:
        return []

    last_ord = int(ords[-1]) if len(ords) > 0 else int(off_o[-1])  # type: ignore[index]
    last_d = date.fromordinal(last_ord)
    is_stale = (end_ord - last_ord) > cfg.max_stale_days

    base_row = _build_base_metric_row(
        ts_code,
        end_date=end_date,
        as_of_nav_date=last_d,
        is_money=is_money,
        is_stale=is_stale,
        bmk_code=bmk_code,
        bmk_name=bmk_name,
        peer_group=peer_group,
        desc=desc,
        cfg=cfg,
        params_dict=params_dict,
    )

    rows: list[dict] = []

    if is_money:
        d_ords, d_vals = compute_money_7d_series(ords, vals, cfg=cfg) if len(ords) >= 2 else (
            np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64),
        )
        y_ords, y_vals = merge_money_7d_series(d_ords, d_vals, off_o, off_v)
        if len(ords) > 0 and len(y_ords) > 0:
            first_ord = min(int(ords[0]), int(y_ords[0]))
        elif len(y_ords) > 0:
            first_ord = int(y_ords[0])
        else:
            first_ord = int(ords[0])
        y_last_d = date.fromordinal(int(y_ords[-1])) if len(y_ords) > 0 else last_d
        mon_stale = (end_ord - int(y_ords[-1])) > cfg.max_stale_days if len(y_ords) > 0 else is_stale
        for win in WINDOWS:
            rec = {
                **base_row,
                "as_of_nav_date": y_last_d,
                "is_stale": mon_stale,
                "window": win,
            }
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
        rec = {**base_row, "window": win}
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


def build_unreliable_descriptive_rows(
    ts_code: str,
    *,
    end_date: date,
    last_raw_nav_date: date,
    fund_type: str | None,
    invest_type: str | None,
    name: str | None,
    desc: dict,
    cfg: MetricsConfig,
    params_dict: dict,
) -> list[dict]:
    """Emit 10 PIT descriptive-only rows (`is_complete=False`, all return/risk/rank NULL).

    Used for `adj_unreliable` non-money funds (which have `adj_nav = NULL` in `fund_nav_adj`
    per HANDOFF §0.9) so investors can still inspect and filter their scale, fees, manager
    tenure, and top-10 concentration without ever exposing unreliable return/risk numbers.
    """
    bmk_code, bmk_name = assign_reference_benchmark(ts_code, fund_type, name)
    peer_group = make_peer_group(fund_type, invest_type)
    base = _build_base_metric_row(
        ts_code,
        end_date=end_date,
        as_of_nav_date=last_raw_nav_date,
        is_money=False,
        is_stale=(end_date - last_raw_nav_date).days > cfg.max_stale_days,
        bmk_code=bmk_code,
        bmk_name=bmk_name,
        peer_group=peer_group,
        desc=desc,
        cfg=cfg,
        params_dict=params_dict,
    )
    return [{**base, "window": win} for win in WINDOWS]


