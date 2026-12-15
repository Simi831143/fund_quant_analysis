"""Reinvestment-adjusted NAV calculation (`fund_nav_adj`, calc_version='v2').

Formula (HANDOFF Section 7 M2):
    adj_nav_t = unit_nav_t * prod_{ex_date_i <= t} (1 + div_cash_i / unit_nav(ex_date_i))
                           * prod_{split_date_j <= t} split_ratio_j

v2 refinements (post-M2 audit):
- B1 Dividend deduplication & verification:
  * Filter to implemented rows (`div_proc == '实施'`, or unspecified in synthetic tests) with `div_cash > 0`.
  * Group by `(ts_code, record_date)` when `record_date` is present, else `(ts_code, base_date, div_cash)`
    (fallback `(ts_code, eff_date, div_cash)` if both are NULL).
  * Keep the latest `ann_date` row per group (tie-break: `imp_anndate` desc, `net_ex_date IS NOT NULL`,
    `ex_date IS NOT NULL`), ensuring correction announcements supersede originals and preventing
    null-`net_ex_date` duplicates from double-counting across adjacent days.
  * Effective date = `net_ex_date` if non-null else `ex_date`.
  * Verify each applied dividend against `Delta(accum_nav - unit_nav) ~= div_cash` (or split-adjusted
    equivalent when `cum_split != 1`); mismatches and ambiguous same-`ann_date` cash ties are recorded
    as `data_quality_issue(rule='dividend_conflict')`.
- B2 Deterministic split date alignment (uses only raw `unit_nav`, `accum_nav`, and `split_ratio`):
  * Base absolute log-error ceiling `base_tol` by fund type:
      - equity / mixed / REITs / other: 0.15
      - bond: 0.05
      - money: 0.02 (money funds are N/A for adj_nav; see below)
  * Proportional tolerance (P4):
      `err = |ln((u_k + div_k) / u_{k-1}) - ln(1 / ratio)| = |ln((u_k + div_k) * ratio / u_{k-1})|`
      Primary `unit_nav` match requires:
          `err < 0.5 * |ln(ratio)|`  AND  `err <= base_tol`
      (effective tolerance `min(base_tol, 0.5 * |ln(ratio)|)`), so an unchanged NAV (`err = |ln(ratio)|`)
      can NEVER falsely match even when `|ln(ratio)| < base_tol`.
  * Small / volatile-day `accum_nav` corroboration:
      When `err <= base_tol` (no unexplained cliff) but daily market volatility exceeds `0.5 * |ln(ratio)|`
      on a small conversion (e.g. 0.4%–3% regular conversion on an equity fund), estimate the fund's local
      `accum_nav` slope `S = median(da / du)` over up to 15 preceding non-dividend days and check the
      market-noise-free accounting identity:
          `obs = (a_k - a_{k-1}) - S * ((u_k + div_k) - u_{k-1})`,  `exp = S * u_k * (ratio - 1)`
      Corroborated iff `|obs - exp| < 0.5 * |exp|` AND `|obs - exp| <= max(0.0015, 0.25 * |exp|)`
      (unchanged `accum_nav` gives `obs = 0`, which ALWAYS fails `< 0.5 * |exp|`).
  * Test `split_date` (or earliest `nav_date >= split_date`); if it fails (or `split_date == first_date`
    and `T+1` matches, or `accum_nav` corroborates `T+1` rather than `T`), shift to `T+1` and record
    `rule='split_date_shifted'`.
  * If neither `T` nor `T+1` matches, record `rule='split_unmatched'` and mark fund `adj_unreliable`.
  * Blank-ratio splits (`split_ratio IS NULL`) are recorded as `rule='split_ratio_missing'`, and mark
    the fund `adj_unreliable` if `split_date` falls within the observed NAV range.
- Money market & short-term wealth-management bond funds (`fund_type in ('货币型', '短期理财债券型')`, P5/M2-fix2):
  * Per HANDOFF §7 M5, amortized-cost funds (`unit_nav` constant `1.0000`, daily yield settled as 7-day
    annualized yield / 万份收益 rather than dividends) do not use NAV-based return metrics.
  * In `v2`, they are explicitly marked **N/A (不适用)**: 1-to-1 `(ts_code, nav_date)` rows are preserved
    in `fund_nav_adj` with `adj_factor = NULL, adj_nav = NULL`, preventing downstream consumers from
    reading a misleading flat `1.000000` (0%-return) series.
- B4 & Q1–Q3 Unreliable funds (`rule='adj_unreliable'`):
  * Structured fund sub-shares (分级基金子份额), funds with `split_unmatched`, funds with in-range
    `split_ratio_missing`, funds with `dividend_conflict` (Q1), funds with single-day raw `unit_nav`
    V-spikes `nav_spike` (Q2), funds with permanent adjusted-NAV jumps `nav_level_shift` exceeding
    Q3 thresholds (equity/mixed/other 25%, bond 8%, REITs 15%), and funds exhibiting `adj_self_jump`
    (`|r_calc| > 25%` while `|r_src| < 5%`) are marked `rule='adj_unreliable'` and written to
    `fund_nav_adj (v2)` with `adj_factor = NULL, adj_nav = NULL` so downstream M5 excludes them and
    never consumes a broken curve while preserving strict 1-to-1 `(ts_code, nav_date)` correspondence.
"""
from __future__ import annotations

import logging
import math
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from typing import Iterable

import pandas as pd
from sqlalchemy import select, text

from ..db import get_engine
from ..domain import MONEY_FUND_TYPES
from ..models import DataQualityIssue, Fund, FundDividend, FundNav, FundNavAdj, FundSplit
from ..persistence import upsert

log = logging.getLogger(__name__)

CALC_VERSION_V1 = "v1"
CALC_VERSION_V2 = "v2"
DEFAULT_CALC_VERSION = CALC_VERSION_V2
IMPLEMENTED_DIV_PROCS = frozenset({"实施"})
AMORTIZED_COST_FUND_TYPES = MONEY_FUND_TYPES

# Deterministic tolerances for B1 / B2 / B4 / P4 / Q2 / Q3 / fix3
DIV_ACCUM_ABS_TOL = 0.002
DIV_ACCUM_REL_TOL = 0.05
SPLIT_MATCH_TOL_EQUITY = 0.15
SPLIT_MATCH_TOL_BOND = 0.05
SPLIT_MATCH_TOL_MONEY = 0.02
SPLIT_REL_LOG_TOL = 0.5         # P4: |ln(actual) - ln(1/ratio)| < 0.5 * |ln(ratio)|
SPLIT_ACCUM_ABS_TOL = 0.0015    # P4: accum_nav residual absolute rounding tolerance
SPLIT_ACCUM_REL_TOL = 0.25      # P4: accum_nav residual relative tolerance (must also be < 0.5 * |exp|)
SELF_JUMP_CALC_THR = 0.25
SELF_JUMP_SRC_THR = 0.05
SPIKE_LEG_THR = 0.10            # Q2: |r1| > 10% and |r2| > 10% with opposite signs
SPIKE_NET_RATIO = 0.20          # Q2: |r_net| < 20% * min(|r1|, |r2|)
LEVEL_SHIFT_THR_EQUITY = 0.25   # Q3: equity / mixed / other / unknown
LEVEL_SHIFT_THR_BOND = 0.08     # Q3: bond
LEVEL_SHIFT_THR_REITS = 0.15    # Q3: REITs
MARKET_CROWD_MIN = 30           # fix3 §1.1: min peer funds moving >= 0.5*|r| same direction on date d
FIRST_ROW_PLACEHOLDER_GAP_DAYS = 365  # fix3.1 §1: unit_nav=1.0 followed by >365d gap (or >Q3 jump)
UNRECORDED_EVENT_ACCUM_DIFF_THR = 0.10  # fix3: guard against exempting unrecorded splits/dividends

_Q_FACTOR = Decimal("0.0000000001")  # Numeric(24, 10)
_Q_NAV = Decimal("0.000001")         # Numeric(20, 6)
_ONE = Decimal("1")
_ZERO = Decimal("0")
_MIN_DATE = date(1900, 1, 1)


def _to_dec(v) -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return None if v.is_nan() or v.is_infinite() else v
    if pd.isna(v):
        return None
    d = Decimal(str(v))
    return None if d.is_nan() or d.is_infinite() else d


def _to_date(v) -> date | None:
    if v is None or pd.isna(v):
        return None
    if isinstance(v, date) and not hasattr(v, "hour"):
        return v
    return pd.to_datetime(v).date()


def split_match_tol(fund_type: str | None) -> float:
    if fund_type == "债券型":
        return SPLIT_MATCH_TOL_BOND
    if fund_type in AMORTIZED_COST_FUND_TYPES:
        return SPLIT_MATCH_TOL_MONEY
    return SPLIT_MATCH_TOL_EQUITY


def level_shift_threshold(fund_type: str | None) -> float:
    """Q3 adjusted-NAV single-day jump threshold by fund type."""
    if fund_type == "债券型":
        return LEVEL_SHIFT_THR_BOND
    if fund_type == "REITs":
        return LEVEL_SHIFT_THR_REITS
    return LEVEL_SHIFT_THR_EQUITY


class MarketCrowdIndex:
    """Cross-sectional raw `unit_nav` return index for market resonance exemption (M2-fix3 §1).

    Sample: all funds in `fund_nav` whose `fund_type` is NOT in `{'货币型', '短期理财债券型'}`
    (including `fund_type IS NULL` and orphan codes). For each fund ordered by `nav_date`,
    consecutive positive `unit_nav` observations produce `r = u_t / u_{t-1} - 1` (no gap limit).

    Stores sorted positive returns (`pos_by_date[d]`) and sorted absolute negative returns
    (`neg_by_date[d]`) so `crowd(d, r)` runs in O(log N) per query without querying DB per fund.
    """

    def __init__(
        self,
        pos_by_date: dict[date, list[float]],
        neg_by_date: dict[date, list[float]],
        *,
        min_abs_r: float = 0.0,
    ) -> None:
        self.pos_by_date = pos_by_date
        self.neg_by_date = neg_by_date
        self.min_abs_r = min_abs_r

    @classmethod
    def from_date_returns(
        cls,
        records: Iterable[tuple[date, float]],
        *,
        min_abs_r: float = 0.0,
    ) -> "MarketCrowdIndex":
        pos: dict[date, list[float]] = defaultdict(list)
        neg: dict[date, list[float]] = defaultdict(list)
        for d, r in records:
            if r > 0.0:
                if r >= min_abs_r:
                    pos[d].append(float(r))
            elif r < 0.0:
                ar = -float(r)
                if ar >= min_abs_r:
                    neg[d].append(ar)
        for d in pos:
            pos[d].sort()
        for d in neg:
            neg[d].sort()
        return cls(dict(pos), dict(neg), min_abs_r=min_abs_r)

    def crowd(
        self,
        d: date,
        r: float,
        *,
        self_raw_r: float | None = None,
        self_in_sample: bool = True,
    ) -> int:
        """Count OTHER sample funds on date `d` with `sign(r_other) == sign(r)` and `|r_other| >= 0.5 * |r|`."""
        if r == 0.0:
            return 0
        thr = 0.5 * abs(r)
        arr = self.pos_by_date.get(d) if r > 0.0 else self.neg_by_date.get(d)
        if not arr:
            return 0
        cnt = len(arr) - bisect_left(arr, thr)
        if self_in_sample and self_raw_r is not None and self_raw_r != 0.0:
            if (self_raw_r > 0.0) == (r > 0.0) and abs(self_raw_r) >= thr:
                cnt -= 1
        return max(0, cnt)


def build_market_crowd_index(eng=None, *, min_abs_r: float = 0.03) -> MarketCrowdIndex:
    """Build cross-sectional `MarketCrowdIndex` once via a single Parallel Seq Scan on `fund_nav`.

    Filtering `|r| >= 0.03` keeps every query with `|r| >= 0.06` (minimum Q2/Q3 threshold is 8%,
    so `0.5 * |r| >= 4% >= 3%`) 100% bit-exact while keeping RAM usage around ~15 MB.
    """
    eng = eng or get_engine()
    pos: dict[date, list[float]] = defaultdict(list)
    neg: dict[date, list[float]] = defaultdict(list)
    rows_loaded = 0
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        res = c.execute(text("""
            WITH s AS (
                SELECT n.ts_code, n.nav_date, n.unit_nav::double precision AS u,
                       LAG(n.unit_nav::double precision) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS u_prev
                FROM fund_nav n
                LEFT JOIN fund f ON f.ts_code = n.ts_code
                WHERE n.unit_nav IS NOT NULL AND n.unit_nav > 0
                  AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
            )
            SELECT nav_date, u / u_prev - 1.0 AS r
            FROM s
            WHERE u_prev IS NOT NULL AND ABS(u / u_prev - 1.0) >= :min_abs_r
        """), {"min_abs_r": min_abs_r})
        for d, r in res:
            rows_loaded += 1
            if r > 0.0:
                pos[d].append(float(r))
            elif r < 0.0:
                neg[d].append(-float(r))
    for d in pos:
        pos[d].sort()
    for d in neg:
        neg[d].sort()
    log.info(
        "build_market_crowd_index done rows=%d (min_abs_r=%.2f) pos_dates=%d neg_dates=%d",
        rows_loaded, min_abs_r, len(pos), len(neg),
    )
    return MarketCrowdIndex(dict(pos), dict(neg), min_abs_r=min_abs_r)


def _is_unrecorded_event_jump(
    u_prev: float,
    u_curr: float,
    a_prev: float | None,
    a_curr: float | None,
    *,
    cum_split: float = 1.0,
    has_matched_event: bool = False,
) -> bool:
    """Detect an unrecorded split/dividend jump (e.g. `unit_nav` resets to 1.0 while `accum_nav`
    stays continuous, as on 2100071.OF 2015-07-08) so it is NEVER falsely exempted as a market move.

    Checks BOTH return divergence `|r_a - r_u| > 10%` AND additive/multiplicative `accum_nav`
    residual `min(|da - du|, |da / cum_split - du|) / u_prev > 10%`, so genuine market moves on
    high-cumulative-dividend funds (where `da == du` even though `r_a < r_u`) are NEVER blocked.
    """
    if has_matched_event or a_prev is None or a_curr is None or u_prev <= 0.0 or a_prev <= 0.0:
        return False
    r_u = u_curr / u_prev - 1.0
    r_a = a_curr / a_prev - 1.0
    if abs(r_a - r_u) <= UNRECORDED_EVENT_ACCUM_DIFF_THR:
        return False
    du = u_curr - u_prev
    da = a_curr - a_prev
    err_add = abs(da - du) / u_prev
    err_mul = abs(da / cum_split - du) / u_prev if abs(cum_split) > 1e-6 else err_add
    return min(err_add, err_mul) > UNRECORDED_EVENT_ACCUM_DIFF_THR


def detect_nav_spikes(
    nav_dates: list[date],
    unit_navs: list[Decimal | None],
    *,
    ts_code: str,
    accum_navs: list[Decimal | None] | None = None,
    crowd_index: MarketCrowdIndex | None = None,
    self_in_sample: bool = True,
    crowd_min: int = MARKET_CROWD_MIN,
) -> tuple[list[dict], list[dict], set[date], set[date]]:
    """Q2 single-day raw `unit_nav` spike detector with M2-fix3 market resonance exemption.

    Flags middle point `i` of consecutive positive observations `(u_{i-1}, u_i, u_{i+1})` when:
      - `r1 = u_i / u_{i-1} - 1` and `r2 = u_{i+1} / u_i - 1` have opposite signs (`r1 * r2 < 0`),
      - `|r1| > 10%` and `|r2| > 10%`,
      - `|r_net| = |u_{i+1} / u_{i-1} - 1| < 20% * min(|r1|, |r2|)`.

    When `crowd_index` is supplied and `min(crowd(d_i, r1), crowd(d_{i+1}, r2)) >= crowd_min`
    (and not an unrecorded split/dividend jump), emits `market_move_exempt` instead of `nav_spike`.

    Returns `(spike_issues, exempt_issues, unexempted_spike_dates, unexempted_recovery_dates)`.
    """
    valid: list[tuple[date, float, float | None]] = []
    acc_iter = accum_navs if accum_navs is not None else [None] * len(nav_dates)
    for d, u, a in zip(nav_dates, unit_navs, acc_iter):
        if d is not None and u is not None and u > _ZERO:
            a_f = float(a) if (a is not None and a > _ZERO) else None
            valid.append((d, float(u), a_f))

    spike_issues: list[dict] = []
    exempt_issues: list[dict] = []
    spike_dates: set[date] = set()
    recovery_dates: set[date] = set()
    for i in range(1, len(valid) - 1):
        d_prev, u_prev, a_prev = valid[i - 1]
        d_curr, u_curr, a_curr = valid[i]
        d_next, u_next, _a_next = valid[i + 1]
        r1 = u_curr / u_prev - 1.0
        r2 = u_next / u_curr - 1.0
        if r1 * r2 >= 0.0:
            continue
        if abs(r1) <= SPIKE_LEG_THR or abs(r2) <= SPIKE_LEG_THR:
            continue
        r_net = u_next / u_prev - 1.0
        if abs(r_net) >= SPIKE_NET_RATIO * min(abs(r1), abs(r2)):
            continue

        unrec = _is_unrecorded_event_jump(u_prev, u_curr, a_prev, a_curr)
        c1: int | None = None
        c2: int | None = None
        if crowd_index is not None:
            c1 = crowd_index.crowd(d_curr, r1, self_raw_r=r1, self_in_sample=self_in_sample)
            c2 = crowd_index.crowd(d_next, r2, self_raw_r=r2, self_in_sample=self_in_sample)

        if c1 is not None and c2 is not None and min(c1, c2) >= crowd_min and not unrec:
            exempt_issues.append({
                "table_name": "fund_nav",
                "ts_code": ts_code,
                "date": d_curr,
                "rule": "market_move_exempt",
                "detail": (
                    f"orig_rule=nav_spike date={d_curr} d_next={d_next} "
                    f"r1={r1:+.4%} r2={r2:+.4%} r_net={r_net:+.4%} "
                    f"crowd1={c1} crowd2={c2} min_crowd={min(c1, c2)} thr={crowd_min}"
                ),
            })
        else:
            spike_dates.add(d_curr)
            recovery_dates.add(d_next)
            crowd_note = f" crowd1={c1} crowd2={c2}" if (c1 is not None and c2 is not None) else ""
            unrec_note = " unrecorded_event=True" if unrec else ""
            spike_issues.append({
                "table_name": "fund_nav",
                "ts_code": ts_code,
                "date": d_curr,
                "rule": "nav_spike",
                "detail": (
                    f"unit_nav {d_prev}:{u_prev:.6f} -> {d_curr}:{u_curr:.6f} -> {d_next}:{u_next:.6f} "
                    f"r1={r1:+.4%} r2={r2:+.4%} r_net={r_net:+.4%}{crowd_note}{unrec_note}"
                ),
            })
    return spike_issues, exempt_issues, spike_dates, recovery_dates


def resolve_split_events(
    nav_dates: list[date],
    unit_navs: list[Decimal | None],
    accum_navs: list[Decimal | None],
    div_at_idx: dict[int, list[_DivEvent]],
    split_df: pd.DataFrame | None,
    *,
    ts_code: str,
    fund_type: str | None = None,
) -> tuple[dict[int, list[Decimal]], list[dict], list[str], list[tuple[date, Decimal]], list[date]]:
    """Deterministic B2/P4 split alignment returning:
      (split_at_idx, issues, unreliable_reasons, effective_splits, null_ratio_eff_dates).

    Primary check (P4 proportional tolerance):
        err = |ln((u_k + div_k) * ratio / u_{k-1})|
        matched iff err < SPLIT_REL_LOG_TOL * |ln(ratio)| AND err <= base_tol(fund_type).
    Corroboration check (small / volatile-day splits where err <= base_tol):
        uses local `accum_nav` slope S to remove daily market noise and checks
        |(a_k - a_{k-1}) - S*((u_k + div_k) - u_{k-1}) - S*u_k*(ratio - 1)|
            < min(0.5 * |exp|, max(0.0015, 0.25 * |exp|)).
    """
    split_at_idx: dict[int, list[Decimal]] = {}
    issues: list[dict] = []
    unreliable_reasons: list[str] = []
    effective_splits: list[tuple[date, Decimal]] = []
    null_ratio_eff_dates: list[date] = []

    if not nav_dates or split_df is None or split_df.empty:
        return split_at_idx, issues, unreliable_reasons, effective_splits, null_ratio_eff_dates

    first_date, last_date = nav_dates[0], nav_dates[-1]
    base_tol = split_match_tol(fund_type)

    valid_splits_by_date: dict[date, list[Decimal]] = {}
    seen_null_dates: set[date] = set()
    has_raw_r = "raw_ratio" in split_df.columns
    for row in split_df.itertuples(index=False):
        sd = _to_date(getattr(row, "split_date"))
        if sd is None:
            continue
        sr = _to_dec(getattr(row, "split_ratio"))
        raw_r = getattr(row, "raw_ratio", None) if has_raw_r else None
        if sr is None or sr <= _ZERO:
            if sd not in seen_null_dates:
                seen_null_dates.add(sd)
                issues.append({
                    "table_name": "fund_split",
                    "ts_code": ts_code,
                    "date": sd,
                    "rule": "split_ratio_missing",
                    "detail": f"split_date={sd} split_ratio=NULL raw_ratio={raw_r}",
                })
                if first_date <= sd <= last_date:
                    unreliable_reasons.append(f"split_ratio_missing@{sd}")
                    nidx = bisect_left(nav_dates, sd)
                    if nidx < len(nav_dates):
                        null_ratio_eff_dates.append(nav_dates[nidx])
            continue
        valid_splits_by_date.setdefault(sd, []).append(sr)

    def _local_accum_slope(k: int) -> float:
        slopes: list[float] = []
        for j in range(max(1, k - 15), k):
            if j in div_at_idx:
                continue
            uj, ujm = unit_navs[j], unit_navs[j - 1]
            aj, ajm = accum_navs[j], accum_navs[j - 1]
            if uj is not None and ujm is not None and aj is not None and ajm is not None:
                du = float(uj) - float(ujm)
                da = float(aj) - float(ajm)
                if abs(du) >= 0.002:
                    sl = da / du
                    if 0.05 <= sl <= 20.0:
                        slopes.append(sl)
        return median(slopes) if len(slopes) >= 2 else 1.0

    def _accum_corroborates(k: int, ratio_f: float, abs_log_r: float) -> bool:
        if k < 1 or k >= len(nav_dates) or abs_log_r == 0.0:
            return False
        uc, up = unit_navs[k], unit_navs[k - 1]
        ac, ap = accum_navs[k], accum_navs[k - 1]
        if (
            uc is None or up is None or ac is None or ap is None
            or uc <= _ZERO or up <= _ZERO or ac <= _ZERO or ap <= _ZERO
        ):
            return False
        uc_f, up_f, ac_f, ap_f = float(uc), float(up), float(ac), float(ap)
        dk = float(sum((e.div_cash for e in div_at_idx.get(k, [])), _ZERO))

        def _check_slope(slope: float) -> bool:
            exp_res = slope * uc_f * (ratio_f - 1.0)
            if abs(exp_res) <= 0.0:
                return False
            obs_res = (ac_f - ap_f) - slope * ((uc_f + dk) - up_f)
            diff = abs(obs_res - exp_res)
            tol = max(SPLIT_ACCUM_ABS_TOL, SPLIT_ACCUM_REL_TOL * abs(exp_res))
            return diff <= tol and diff < 0.5 * abs(exp_res)

        s_loc = _local_accum_slope(k)
        if _check_slope(s_loc):
            return True
        if abs(s_loc - 1.0) > 0.05 and _check_slope(1.0):
            return True
        return False

    def _unit_match(k: int, ratio_f: float, abs_log_r: float) -> tuple[bool, float, float]:
        """Return (unit_matched, log_err_with_ratio, abs_raw_log_move) at index k."""
        if k < 1 or k >= len(nav_dates):
            return False, float("inf"), 0.0
        u_curr = unit_navs[k]
        u_prev = unit_navs[k - 1]
        if u_curr is None or u_prev is None or u_curr <= _ZERO or u_prev <= _ZERO:
            return False, float("inf"), 0.0
        div_k = sum((e.div_cash for e in div_at_idx.get(k, [])), _ZERO)
        adj_u = float(u_curr + div_k)
        prev_f = float(u_prev)
        raw_move = abs(math.log(adj_u / prev_f))
        err = abs(math.log((adj_u * ratio_f) / prev_f))
        if abs_log_r == 0.0:
            return True, err, raw_move
        matched = (err < SPLIT_REL_LOG_TOL * abs_log_r) and (err <= base_tol)
        return matched, err, raw_move

    for sd in sorted(valid_splits_by_date):
        unique_rs = list(dict.fromkeys(valid_splits_by_date[sd]))
        ratio = _ONE
        for r_val in unique_rs:
            ratio = ratio * r_val
        ratio_f = float(ratio)
        abs_log_r = abs(math.log(ratio_f))
        eff_tol = min(base_tol, SPLIT_REL_LOG_TOL * abs_log_r) if abs_log_r > 0.0 else 0.0

        if sd < first_date or sd > last_date:
            continue

        idx = bisect_left(nav_dates, sd)
        if idx >= len(nav_dates):
            continue

        if idx == 0:
            # split_date == first_date: check whether T+1 exhibits the 1/ratio jump (e.g. 511520.SH)
            if abs_log_r > 0.0:
                u1, err1, raw1 = _unit_match(1, ratio_f, abs_log_r)
                a1 = _accum_corroborates(1, ratio_f, abs_log_r)
                if u1 or (a1 and err1 <= base_tol):
                    split_at_idx.setdefault(1, []).append(ratio)
                    effective_splits.append((nav_dates[1], ratio))
                    issues.append({
                        "table_name": "fund_split",
                        "ts_code": ts_code,
                        "date": sd,
                        "rule": "split_date_shifted",
                        "detail": (
                            f"split_date={sd} (==first_nav_date) shifted to next_nav_date={nav_dates[1]} "
                            f"ratio={ratio} err_t1={err1:.4f} raw_jump_t1={raw1:.4f} "
                            f"eff_tol={eff_tol:.4f} base_tol={base_tol}"
                        ),
                    })
            # else: split already reflected in first_date unit_nav -> ignore as pre-series event
            continue

        u0, err0, raw0 = _unit_match(idx, ratio_f, abs_log_r)
        u1, err1, raw1 = _unit_match(idx + 1, ratio_f, abs_log_r)
        a0 = _accum_corroborates(idx, ratio_f, abs_log_r)
        a1 = _accum_corroborates(idx + 1, ratio_f, abs_log_r)

        ok0 = u0 or (a0 and err0 <= base_tol)
        ok1 = u1 or (a1 and err1 <= base_tol)

        if ok0:
            # Small split where T matched unit_nav only coincidentally while accum_nav proves T+1
            if (not a0) and a1 and abs_log_r < base_tol:
                split_at_idx.setdefault(idx + 1, []).append(ratio)
                effective_splits.append((nav_dates[idx + 1], ratio))
                issues.append({
                    "table_name": "fund_split",
                    "ts_code": ts_code,
                    "date": sd,
                    "rule": "split_date_shifted",
                    "detail": (
                        f"split_date={sd} shifted from {nav_dates[idx]} (err={err0:.4f}, raw={raw0:.4f}) "
                        f"to {nav_dates[idx + 1]} (err={err1:.4f}, raw={raw1:.4f}, accum_corroborated=True) "
                        f"ratio={ratio} eff_tol={eff_tol:.4f} base_tol={base_tol}"
                    ),
                })
            else:
                split_at_idx.setdefault(idx, []).append(ratio)
                effective_splits.append((nav_dates[idx], ratio))
        elif ok1:
            split_at_idx.setdefault(idx + 1, []).append(ratio)
            effective_splits.append((nav_dates[idx + 1], ratio))
            issues.append({
                "table_name": "fund_split",
                "ts_code": ts_code,
                "date": sd,
                "rule": "split_date_shifted",
                "detail": (
                    f"split_date={sd} failed on {nav_dates[idx]} (err={err0:.4f}, raw={raw0:.4f}) "
                    f"matched on {nav_dates[idx + 1]} (err={err1:.4f}, raw={raw1:.4f}) "
                    f"ratio={ratio} eff_tol={eff_tol:.4f} base_tol={base_tol}"
                ),
            })
        else:
            issues.append({
                "table_name": "fund_split",
                "ts_code": ts_code,
                "date": sd,
                "rule": "split_unmatched",
                "detail": (
                    f"split_date={sd} ratio={ratio} matched neither {nav_dates[idx]} (err={err0:.4f}, raw={raw0:.4f}) "
                    f"nor next nav date (err={err1:.4f}, raw={raw1:.4f}) "
                    f"eff_tol={eff_tol:.4f} base_tol={base_tol} abs_ln_r={abs_log_r:.4f}"
                ),
            })
            unreliable_reasons.append(f"split_unmatched@{sd}(ratio={ratio})")

    return split_at_idx, issues, unreliable_reasons, effective_splits, null_ratio_eff_dates


def is_structured_subshare(ts_code: str | None, name: str | None) -> bool:
    """Deterministic identification of structured fund A/B sub-shares (分级基金子份额)."""
    code = (ts_code or "").upper()
    nm = name or ""
    # Shenzhen structured fund sub-shares (150xxx.SZ with sub-share suffix or 分级; excludes 150002/150003 closed-end)
    if code.startswith("150") and code.endswith(".SZ") and ("分级" in nm or "-" in nm or "可分离" in nm):
        return True
    # Shanghai 502xxx.SH or OTC structured fund sub-shares explicitly carrying 分级 + share suffix
    if "分级" in nm and ("-" in nm or nm.endswith(("A", "B", "优先", "进取", "稳健", "收益"))):
        return True
    return False


@dataclass(frozen=True)
class _DivEvent:
    eff_date: date
    div_cash: Decimal
    ann_date: date | None
    record_date: date | None
    ambiguous_tie: bool = False
    tie_detail: str = ""


def deduplicate_dividends(div_df: pd.DataFrame | None, *, use_net_ex_date: bool = True) -> list[_DivEvent]:
    """B1 dividend deduplication: group by record_date (else base_date+div_cash), keep latest ann_date."""
    if div_df is None or div_df.empty:
        return []

    has_proc = "div_proc" in div_df.columns
    has_rec = "record_date" in div_df.columns
    has_base = "base_date" in div_df.columns
    has_ann = "ann_date" in div_df.columns
    has_imp = "imp_anndate" in div_df.columns
    has_ex = "ex_date" in div_df.columns
    has_net_ex = "net_ex_date" in div_df.columns

    groups: dict[tuple, list[dict]] = {}
    for row in div_df.itertuples(index=False):
        if has_proc:
            proc = getattr(row, "div_proc")
            if proc is not None and not pd.isna(proc) and str(proc).strip() not in IMPLEMENTED_DIV_PROCS:
                continue
        cash = _to_dec(getattr(row, "div_cash"))
        if cash is None or cash <= _ZERO:
            continue

        rec_d = _to_date(getattr(row, "record_date")) if has_rec else None
        base_d = _to_date(getattr(row, "base_date")) if has_base else None
        ann_d = _to_date(getattr(row, "ann_date")) if has_ann else None
        imp_d = _to_date(getattr(row, "imp_anndate")) if has_imp else None
        ex_d = _to_date(getattr(row, "ex_date")) if has_ex else None
        net_ex_d = _to_date(getattr(row, "net_ex_date")) if has_net_ex else None
        eff_d = (net_ex_d or ex_d) if use_net_ex_date else (ex_d or net_ex_d)
        if eff_d is None:
            continue

        if rec_d is not None:
            gkey = ("rec", rec_d)
        elif base_d is not None:
            gkey = ("base", base_d, cash)
        else:
            gkey = ("ex", eff_d, cash)

        groups.setdefault(gkey, []).append({
            "eff_date": eff_d,
            "div_cash": cash,
            "ann_date": ann_d,
            "imp_anndate": imp_d,
            "record_date": rec_d,
            "has_net_ex": 1 if net_ex_d is not None else 0,
            "has_ex": 1 if ex_d is not None else 0,
        })

    def _rank(item: dict) -> tuple:
        return (
            item["ann_date"] or _MIN_DATE,
            item["imp_anndate"] or _MIN_DATE,
            item["has_net_ex"],
            item["has_ex"],
        )

    # First pass: select winning row per group
    winners_by_eff: dict[date, list[_DivEvent]] = {}
    for items in groups.values():
        items.sort(key=_rank)
        best = items[-1]
        # Detect ambiguous tie: multiple rows share the latest ann_date with different div_cash
        top_ann = best["ann_date"]
        top_cashes = sorted({it["div_cash"] for it in items if it["ann_date"] == top_ann})
        amb = len(top_cashes) > 1
        tie_detail = f"same ann_date={top_ann} distinct div_cash={[str(x) for x in top_cashes]}" if amb else ""
        ev = _DivEvent(
            eff_date=best["eff_date"],
            div_cash=best["div_cash"],
            ann_date=best["ann_date"],
            record_date=best["record_date"],
            ambiguous_tie=amb,
            tie_detail=tie_detail,
        )
        winners_by_eff.setdefault(ev.eff_date, []).append(ev)

    # Second pass: collapse any distinct groups that still landed on the exact same eff_date
    final_events: list[_DivEvent] = []
    for eff_d in sorted(winners_by_eff):
        evs = winners_by_eff[eff_d]
        if len(evs) == 1:
            final_events.append(evs[0])
        else:
            evs.sort(key=lambda e: (e.ann_date or _MIN_DATE, 1 if e.record_date else 0))
            best = evs[-1]
            distinct_cashes = sorted({e.div_cash for e in evs})
            amb = best.ambiguous_tie or (len(distinct_cashes) > 1 and sum(
                1 for e in evs if e.ann_date == best.ann_date
            ) > 1)
            td = best.tie_detail or (
                f"same eff_date={eff_d} distinct div_cash={[str(x) for x in distinct_cashes]}" if amb else ""
            )
            final_events.append(_DivEvent(
                eff_date=best.eff_date,
                div_cash=best.div_cash,
                ann_date=best.ann_date,
                record_date=best.record_date,
                ambiguous_tie=amb,
                tie_detail=td,
            ))
    return final_events


def _anchor_dividends(
    nav_dates: list[date],
    dedup_divs: list[_DivEvent],
) -> dict[int, list[_DivEvent]]:
    """Anchor deduplicated implemented dividends onto `nav_dates` indices strictly after `nav_dates[0]`."""
    div_at_idx: dict[int, list[_DivEvent]] = {}
    if not nav_dates or not dedup_divs:
        return div_at_idx
    first_d, last_d = nav_dates[0], nav_dates[-1]
    for ev in dedup_divs:
        if ev.eff_date <= first_d or ev.eff_date > last_d:
            continue
        idx = bisect_left(nav_dates, ev.eff_date)
        if idx < len(nav_dates):
            div_at_idx.setdefault(idx, []).append(ev)
    return div_at_idx


def _compute_factor_series(
    nav_dates: list[date],
    unit_navs: list[Decimal | None],
    div_at_idx: dict[int, list[_DivEvent]],
    split_at_idx: dict[int, list[Decimal]],
) -> list[tuple[date, Decimal | None, Decimal | None]]:
    """Core v2 reinvestment-adjusted factor & adj_nav calculation (starts `factor = 1` at index 0)."""
    factor = _ONE
    computed: list[tuple[date, Decimal | None, Decimal | None]] = []
    for idx, d in enumerate(nav_dates):
        u = unit_navs[idx]
        if u is None or u <= _ZERO:
            computed.append((d, None, None))
            continue
        if idx in div_at_idx:
            for ev in div_at_idx[idx]:
                factor = factor * (_ONE + ev.div_cash / u)
        if idx in split_at_idx:
            for sr in split_at_idx[idx]:
                factor = factor * sr
        q_factor = factor.quantize(_Q_FACTOR, rounding=ROUND_HALF_UP)
        q_adj = (u * factor).quantize(_Q_NAV, rounding=ROUND_HALF_UP)
        computed.append((d, q_factor, q_adj))
    return computed


def evaluate_pre_inception_nav(
    ts_code: str,
    found_date: date | None,
    nav_dates: list[date],
    unit_navs: list[Decimal | None],
    accum_navs: list[Decimal | None],
    div_df: pd.DataFrame | None = None,
    split_df: pd.DataFrame | None = None,
    *,
    fund_type: str | None = None,
    has_sibling: bool = False,
    use_net_ex_date: bool = True,
) -> tuple[dict | None, int, str | None]:
    """M2-fix3 §3 Q4 pre-inception NAV classification & truncation index using v2 factor logic.

    Computes `adj_jump` across `found_date` using the EXACT same `deduplicate_dividends`,
    `resolve_split_events`, and `_compute_factor_series` functions as v2 adjusted NAV
    (before any unreliable nulling), so matched splits/dividends within `found_date ± 3d`
    are accounted for and funds converted on `found_date` classify as `transformation_date`.

    Returns `(pre_inception_issue_dict_or_None, truncate_before_idx, category_or_None)`:
      - `pre_found_1to7d` (`span <= 7`): truncate before `first_post_idx`.
      - `code_reuse_or_reset` (`span > 7` and (`gap > 30` or `adj_jump > 10%`)): truncate before `first_post_idx`.
      - `transformation_date` (`span > 7`, `gap <= 30`, `adj_jump <= 10%`): `truncate_before_idx = 0`.
      - `pre_only_no_post_nav`: if `pre_rows <= 2` and all `unit_nav ≈ 1.0`, `truncate_before_idx = len(nav_dates)`;
        else `truncate_before_idx = 0` (retain unchanged per §3.3).
    """
    if found_date is None or not nav_dates or nav_dates[0] >= found_date:
        return None, 0, None

    pre_indices = [i for i, d in enumerate(nav_dates) if d < found_date]
    post_indices = [i for i, d in enumerate(nav_dates) if d >= found_date]
    min_pre_d = nav_dates[pre_indices[0]]
    max_pre_d = nav_dates[pre_indices[-1]]
    pre_rows = len(pre_indices)
    span_days = (found_date - min_pre_d).days
    last_pre_idx = pre_indices[-1]
    last_pre_u = float(unit_navs[last_pre_idx]) if unit_navs[last_pre_idx] is not None else None

    if not post_indices:
        all_par_1 = all(
            unit_navs[i] is not None and abs(float(unit_navs[i]) - 1.0) < 0.001
            for i in pre_indices
        )
        if pre_rows <= 2 and all_par_1:
            sub = "pre_only_1to2_par_1.0"
            trunc_idx = len(nav_dates)
        else:
            sub = "pre_only_long_history"
            trunc_idx = 0
        category = "pre_only_no_post_nav"
        iss = {
            "table_name": "fund_nav",
            "ts_code": ts_code,
            "date": found_date,
            "rule": "pre_inception_nav",
            "detail": (
                f"category={category} sub={sub} pre_rows={pre_rows} "
                f"pre_span={min_pre_d}..{max_pre_d} found_date={found_date} "
                f"first_post=None gap_days=None u_jump=0.00% adj_jump=0.00%"
            ),
        }
        return iss, trunc_idx, category

    first_post_idx = post_indices[0]
    first_post_d = nav_dates[first_post_idx]
    first_post_u = float(unit_navs[first_post_idx]) if unit_navs[first_post_idx] is not None else None
    gap_days = (first_post_d - max_pre_d).days
    u_jump = (
        abs(first_post_u / last_pre_u - 1.0)
        if (first_post_u is not None and last_pre_u is not None and last_pre_u > 0.0)
        else 0.0
    )

    # Compute exact v2 factor-adjusted jump across the boundary (before any unreliable nulling)
    dedup_divs = deduplicate_dividends(div_df, use_net_ex_date=use_net_ex_date)
    div_at_idx_full = _anchor_dividends(nav_dates, dedup_divs)
    split_at_idx_full, _, _, eff_splits, _ = resolve_split_events(
        nav_dates,
        unit_navs,
        accum_navs,
        div_at_idx_full,
        split_df,
        ts_code=ts_code,
        fund_type=fund_type,
    )
    full_computed = _compute_factor_series(nav_dates, unit_navs, div_at_idx_full, split_at_idx_full)
    pre_adj = full_computed[last_pre_idx][2]
    post_adj = full_computed[first_post_idx][2]
    if pre_adj is not None and post_adj is not None and pre_adj > _ZERO:
        adj_jump = abs(float(post_adj) / float(pre_adj) - 1.0)
    else:
        adj_jump = u_jump

    win_lo = found_date - timedelta(days=3)
    win_hi = found_date + timedelta(days=3)
    has_split_near_found = (first_post_idx in split_at_idx_full) or any(
        win_lo <= eff_d <= win_hi for eff_d, _ in eff_splits
    )
    has_div_near_found = (first_post_idx in div_at_idx_full) or any(
        win_lo <= nav_dates[idx_d] <= win_hi for idx_d in div_at_idx_full
    )

    if span_days <= 7:
        category = "pre_found_1to7d"
        sub = (
            "1d_par_1.0"
            if (span_days == 1 and last_pre_u is not None and abs(last_pre_u - 1.0) < 0.001)
            else "2to7d_or_nonpar"
        )
        trunc_idx = first_post_idx
    elif gap_days > 30 or adj_jump > 0.10:
        category = "code_reuse_or_reset"
        sub = "gap_gt30d_code_reuse" if gap_days > 30 else "adj_jump_gt10pct_at_found"
        trunc_idx = first_post_idx
    else:
        category = "transformation_date"
        if u_jump > 0.10 and has_split_near_found:
            sub = "share_conversion_at_found"
        elif u_jump > 0.10 and has_div_near_found:
            sub = "dividend_at_found"
        elif ts_code[:2] in ("85", "86", "87", "88", "90", "91", "92", "95", "97"):
            sub = "broker_collective_conversion"
        elif found_date == date(2021, 1, 1) or has_sibling:
            sub = "structured_or_lof_conversion"
        else:
            sub = "general_fund_transformation"
        trunc_idx = 0

    iss = {
        "table_name": "fund_nav",
        "ts_code": ts_code,
        "date": found_date,
        "rule": "pre_inception_nav",
        "detail": (
            f"category={category} sub={sub} pre_rows={pre_rows} "
            f"pre_span={min_pre_d}..{max_pre_d} found_date={found_date} "
            f"first_post={first_post_d} gap_days={gap_days} "
            f"u_jump={u_jump:.2%} adj_jump={adj_jump:.2%}"
        ),
    }
    return iss, trunc_idx, category


def compute_fund_nav_adj_v2(
    nav_df: pd.DataFrame,
    div_df: pd.DataFrame | None = None,
    split_df: pd.DataFrame | None = None,
    *,
    ts_code: str | None = None,
    fund_type: str | None = None,
    fund_name: str | None = None,
    found_date: date | None = None,
    has_sibling: bool = False,
    crowd_index: MarketCrowdIndex | None = None,
    calc_version: str = CALC_VERSION_V2,
    use_net_ex_date: bool = True,
) -> tuple[pd.DataFrame, list[dict], bool]:
    """Compute v2 adjusted NAV series and return `(adj_df, dq_issues, is_unreliable)`.

    Execution order (M2-fix3):
      1. Money market & short-term wealth-management bond funds -> N/A (NULL adj, 1:1 rows).
      2. Q4 pre-inception classification (`adj_jump` via v2 factor logic) & truncation.
      3. First-row `1.0000` placeholder detection on the first non-null post-Q4 row.
      4. Q2 `nav_spike`, B1/Q1 `dividend_conflict`, v2 factor series (`factor=1` at `active_start`),
         Q3 `nav_level_shift` (with market resonance exemption & unrecorded-event guard), and
         B4 `adj_self_jump`.
    """
    has_ts = "ts_code" in nav_df.columns
    cols = ["nav_date", "calc_version", "adj_factor", "adj_nav"]
    if has_ts:
        cols = ["ts_code", *cols]

    if nav_df.empty:
        return pd.DataFrame(columns=cols), [], False

    code = ts_code or (str(nav_df["ts_code"].iloc[0]) if has_ts else "")
    is_money = fund_type in AMORTIZED_COST_FUND_TYPES

    has_accum = "accum_nav" in nav_df.columns
    has_src = "adj_nav_src" in nav_df.columns

    # Extract sorted, deduplicated NAV rows; keep ALL nav_dates (even if unit_nav <= 0 -> NULL adj) for 1:1 alignment
    raw_rows: list[tuple[date, Decimal | None, Decimal | None, Decimal | None]] = []
    for row in nav_df.itertuples(index=False):
        d = _to_date(getattr(row, "nav_date"))
        if d is None:
            continue
        u = _to_dec(getattr(row, "unit_nav"))
        a = _to_dec(getattr(row, "accum_nav")) if has_accum else None
        s = _to_dec(getattr(row, "adj_nav_src")) if has_src else None
        raw_rows.append((d, u, a, s))

    if not raw_rows:
        return pd.DataFrame(columns=cols), [], False

    raw_rows.sort(key=lambda x: x[0])
    dedup_rows: list[tuple[date, Decimal | None, Decimal | None, Decimal | None]] = []
    for item in raw_rows:
        if dedup_rows and dedup_rows[-1][0] == item[0]:
            dedup_rows[-1] = item
        else:
            dedup_rows.append(item)

    nav_dates = [r[0] for r in dedup_rows]
    unit_navs = [r[1] for r in dedup_rows]
    accum_navs = [r[2] for r in dedup_rows]
    src_navs = [r[3] for r in dedup_rows]

    # P5 / M2-fix2: Money market & short-term wealth-management bond funds are N/A for reinvestment-adjusted NAV.
    # Preserve 1:1 (ts_code, nav_date) rows with NULL adj_factor & adj_nav so no misleading flat 1.0 curve exists.
    if is_money:
        money_issues: list[dict] = []
        pre_iss, _, _ = evaluate_pre_inception_nav(
            code, found_date, nav_dates, unit_navs, accum_navs, div_df, split_df,
            fund_type=fund_type, has_sibling=has_sibling, use_net_ex_date=use_net_ex_date,
        )
        if pre_iss is not None:
            money_issues.append(pre_iss)
        out_rows = []
        for d in nav_dates:
            rec = {
                "nav_date": d,
                "calc_version": calc_version,
                "adj_factor": None,
                "adj_nav": None,
            }
            if has_ts:
                rec["ts_code"] = code
            out_rows.append(rec)
        return pd.DataFrame(out_rows, columns=cols), money_issues, False

    issues: list[dict] = []
    unreliable_reasons: list[str] = []

    if is_structured_subshare(code, fund_name):
        unreliable_reasons.append(f"structured_fund_subshare({fund_name})")

    # --- Step 1 (M2-fix3 §3): Q4 pre-inception classification & truncation (BEFORE §2 placeholder) ---
    pre_iss, active_start, _q4_cat = evaluate_pre_inception_nav(
        code, found_date, nav_dates, unit_navs, accum_navs, div_df, split_df,
        fund_type=fund_type, has_sibling=has_sibling, use_net_ex_date=use_net_ex_date,
    )
    if pre_iss is not None:
        issues.append(pre_iss)

    if active_start >= len(nav_dates):
        # §3.3: pre_only_no_post_nav with 1-2 par 1.0 rows (003443, 003451, 005394) -> NULL all rows
        out_rows = []
        for d in nav_dates:
            rec = {
                "nav_date": d,
                "calc_version": calc_version,
                "adj_factor": None,
                "adj_nav": None,
            }
            if has_ts:
                rec["ts_code"] = code
            out_rows.append(rec)
        return pd.DataFrame(out_rows, columns=cols), issues, False

    dedup_divs = deduplicate_dividends(div_df, use_net_ex_date=use_net_ex_date)
    ls_thr = level_shift_threshold(fund_type)

    # --- Step 2 (M2-fix3 §2): First-row 1.0000 placeholder detection (on remaining post-Q4 series) ---
    a_dates = nav_dates[active_start:]
    a_units = unit_navs[active_start:]
    a_accums = accum_navs[active_start:]
    a_srcs = src_navs[active_start:]

    pos_idxs = [i for i, u in enumerate(a_units) if u is not None and u > _ZERO]
    if len(pos_idxs) >= 2:
        i0, i1 = pos_idxs[0], pos_idxs[1]
        u0_f = float(a_units[i0])
        u1_f = float(a_units[i1])
        if abs(u0_f - 1.0) < 1e-6:
            # Evaluate event-adjusted return from i0 -> i1 so real day-2 reverse splits (e.g. 511520.SH) are NOT flagged
            pre_div_idx = _anchor_dividends(a_dates, dedup_divs)
            pre_spl_idx, _, _, _, _ = resolve_split_events(
                a_dates, a_units, a_accums, pre_div_idx, split_df,
                ts_code=code, fund_type=fund_type,
            )
            f1 = _ONE
            for ev in pre_div_idx.get(i1, []):
                f1 = f1 * (_ONE + ev.div_cash / a_units[i1])
            for sr in pre_spl_idx.get(i1, []):
                f1 = f1 * sr
            adj_r01 = float(a_units[i1] * f1) / u0_f - 1.0
            gap01 = (a_dates[i1] - a_dates[i0]).days
            if abs(adj_r01) > ls_thr or gap01 > FIRST_ROW_PLACEHOLDER_GAP_DAYS:
                issues.append({
                    "table_name": "fund_nav_adj",
                    "ts_code": code,
                    "date": a_dates[i0],
                    "rule": "first_row_placeholder",
                    "detail": (
                        f"first_row={a_dates[i0]}:{u0_f:.6f} next={a_dates[i1]}:{u1_f:.6f} "
                        f"adj_ret={adj_r01:+.4%} gap_days={gap01} thr={ls_thr:.0%}"
                    ),
                })
                active_start += i1
                a_dates = nav_dates[active_start:]
                a_units = unit_navs[active_start:]
                a_accums = accum_navs[active_start:]
                a_srcs = src_navs[active_start:]

    # --- Step 3 (Q2): Detect raw unit_nav single-day V-spikes (`nav_spike` / `market_move_exempt`) ---
    spike_issues, spike_exempt, spike_dates, spike_recovery_dates = detect_nav_spikes(
        a_dates,
        a_units,
        ts_code=code,
        accum_navs=a_accums,
        crowd_index=crowd_index,
        self_in_sample=True,
    )
    if spike_exempt:
        issues.extend(spike_exempt)
    if spike_issues:
        issues.extend(spike_issues)
        for sp_d in sorted(spike_dates):
            unreliable_reasons.append(f"nav_spike@{sp_d}")

    # --- Step 4 (B1/B2/B3/P4): Anchor dividends & resolve splits on final active series ---
    div_at_idx = _anchor_dividends(a_dates, dedup_divs)
    split_at_idx, split_issues, split_unrel, _, _ = resolve_split_events(
        a_dates,
        a_units,
        a_accums,
        div_at_idx,
        split_df,
        ts_code=code,
        fund_type=fund_type,
    )
    issues.extend(split_issues)
    unreliable_reasons.extend(split_unrel)

    # --- B1 / Q1 Verification: accum_nav - unit_nav change ~= div_cash ---
    if has_accum and div_at_idx:
        cum_split = 1.0
        for idx in range(len(a_dates)):
            if idx in split_at_idx:
                for sr in split_at_idx[idx]:
                    cum_split *= float(sr)
            if idx not in div_at_idx or idx == 0:
                continue
            evs = div_at_idx[idx]
            total_div = float(sum((e.div_cash for e in evs), _ZERO))
            u_c, u_p = a_units[idx], a_units[idx - 1]
            a_c, a_p = a_accums[idx], a_accums[idx - 1]
            amb_notes = [e.tie_detail for e in evs if e.ambiguous_tie]
            if u_c is not None and u_p is not None and a_c is not None and a_p is not None:
                delta_au = (float(a_c) - float(u_c)) - (float(a_p) - float(u_p))
                tol_d = max(DIV_ACCUM_ABS_TOL, DIV_ACCUM_REL_TOL * total_div)
                ok_div = abs(delta_au - total_div) <= tol_d
                # For multiplicative-split funds (e.g. 510300.SH), accum_nav scales by cum_split
                delta_sp = None
                if not ok_div and abs(cum_split - 1.0) > 1e-6 and idx not in split_at_idx:
                    delta_sp = (float(a_c) / cum_split - float(u_c)) - (float(a_p) / cum_split - float(u_p))
                    ok_div = abs(delta_sp - total_div) <= tol_d
                if not ok_div or amb_notes:
                    issues.append({
                        "table_name": "fund_dividend",
                        "ts_code": code,
                        "date": a_dates[idx],
                        "rule": "dividend_conflict",
                        "detail": (
                            f"div_cash={total_div:.6f} delta(accum-unit)={delta_au:.6f}"
                            + (f" delta_split_adj={delta_sp:.6f}" if delta_sp is not None else "")
                            + f" tol={tol_d:.6f} cum_split={cum_split:.6f}"
                            + (f" tie={'; '.join(amb_notes)}" if amb_notes else "")
                        ),
                    })
                    unreliable_reasons.append(f"dividend_conflict@{a_dates[idx]}")
            elif amb_notes:
                issues.append({
                    "table_name": "fund_dividend",
                    "ts_code": code,
                    "date": a_dates[idx],
                    "rule": "dividend_conflict",
                    "detail": f"ambiguous tie without accum_nav: {'; '.join(amb_notes)}",
                })
                unreliable_reasons.append(f"dividend_conflict@{a_dates[idx]}")

    # --- Compute v2 adj_factor & adj_nav (factor = 1 at a_dates[0]) ---
    computed = _compute_factor_series(a_dates, a_units, div_at_idx, split_at_idx)

    # --- Q3: Check permanent adjusted-NAV jump (`nav_level_shift` / `market_move_exempt`) ---
    prev_ls_c: float | None = None
    prev_ls_d: date | None = None
    prev_ls_idx: int | None = None
    cum_split_ls = 1.0
    for idx, (d, _f, q_adj) in enumerate(computed):
        if idx in split_at_idx:
            for sr in split_at_idx[idx]:
                cum_split_ls *= float(sr)
        c_val = float(q_adj) if q_adj is not None and q_adj > _ZERO else None
        if c_val is not None:
            if prev_ls_c is not None and prev_ls_d is not None and prev_ls_idx is not None:
                r_calc = c_val / prev_ls_c - 1.0
                if abs(r_calc) > ls_thr and d not in spike_dates and d not in spike_recovery_dates:
                    u_prev_f = float(a_units[prev_ls_idx]) if (a_units[prev_ls_idx] is not None and a_units[prev_ls_idx] > _ZERO) else None
                    u_curr_f = float(a_units[idx]) if (a_units[idx] is not None and a_units[idx] > _ZERO) else None
                    a_prev_f = float(a_accums[prev_ls_idx]) if (a_accums[prev_ls_idx] is not None and a_accums[prev_ls_idx] > _ZERO) else None
                    a_curr_f = float(a_accums[idx]) if (a_accums[idx] is not None and a_accums[idx] > _ZERO) else None
                    self_raw_r = (u_curr_f / u_prev_f - 1.0) if (u_prev_f and u_curr_f) else None
                    unrec = (
                        _is_unrecorded_event_jump(
                            u_prev_f, u_curr_f, a_prev_f, a_curr_f,
                            cum_split=cum_split_ls,
                            has_matched_event=(idx in div_at_idx or idx in split_at_idx),
                        )
                        if (u_prev_f and u_curr_f)
                        else False
                    )
                    cc = (
                        crowd_index.crowd(d, r_calc, self_raw_r=self_raw_r, self_in_sample=True)
                        if crowd_index is not None
                        else None
                    )
                    if cc is not None and cc >= MARKET_CROWD_MIN and not unrec:
                        issues.append({
                            "table_name": "fund_nav_adj",
                            "ts_code": code,
                            "date": d,
                            "rule": "market_move_exempt",
                            "detail": (
                                f"orig_rule=nav_level_shift date={d} r_calc={r_calc:+.4%} "
                                f"crowd={cc} thr={MARKET_CROWD_MIN} ls_thr={ls_thr:.0%} "
                                f"prev={prev_ls_d}:{prev_ls_c:.6f} curr={d}:{c_val:.6f} fund_type={fund_type}"
                            ),
                        })
                    else:
                        crowd_note = f" crowd={cc}" if cc is not None else ""
                        unrec_note = " unrecorded_event=True" if unrec else ""
                        issues.append({
                            "table_name": "fund_nav_adj",
                            "ts_code": code,
                            "date": d,
                            "rule": "nav_level_shift",
                            "detail": (
                                f"r_calc={r_calc:+.4%} thr={ls_thr:.0%} "
                                f"prev={prev_ls_d}:{prev_ls_c:.6f} curr={d}:{c_val:.6f} "
                                f"fund_type={fund_type} calc_version={calc_version}{crowd_note}{unrec_note}"
                            ),
                        })
                        unreliable_reasons.append(f"nav_level_shift@{d}(r_calc={r_calc:.2%},thr={ls_thr:.0%})")
            prev_ls_c = c_val
            prev_ls_d = d
            prev_ls_idx = idx

    # --- B4 / C1: Check adj_self_jump (|r_calc| > 25% while |r_src| < 5%) ---
    if has_src:
        prev_c: float | None = None
        prev_s: float | None = None
        for idx, (d, _f, q_adj) in enumerate(computed):
            c_val = float(q_adj) if q_adj is not None and q_adj > _ZERO else None
            s_val = float(a_srcs[idx]) if a_srcs[idx] is not None and a_srcs[idx] > _ZERO else None
            if c_val is not None and s_val is not None:
                if prev_c is not None and prev_s is not None:
                    r_calc = c_val / prev_c - 1.0
                    r_src = s_val / prev_s - 1.0
                    if abs(r_calc) > SELF_JUMP_CALC_THR and abs(r_src) < SELF_JUMP_SRC_THR:
                        issues.append({
                            "table_name": "fund_nav_adj",
                            "ts_code": code,
                            "date": d,
                            "rule": "adj_self_jump",
                            "detail": (
                                f"r_calc={r_calc:.6f} r_src={r_src:.6f} "
                                f"adj_calc={c_val:.6f} adj_src={s_val:.6f} calc_version={calc_version}"
                            ),
                        })
                        unreliable_reasons.append(f"adj_self_jump@{d}(r_calc={r_calc:.2%},r_src={r_src:.2%})")
                prev_c = c_val
                prev_s = s_val
            else:
                prev_c = None
                prev_s = None

    is_unreliable = len(unreliable_reasons) > 0
    if is_unreliable:
        # M2-fix3 §5.4: record ALL unreliable reasons without truncation
        issues.append({
            "table_name": "fund_nav_adj",
            "ts_code": code,
            "date": None,
            "rule": "adj_unreliable",
            "detail": "; ".join(unreliable_reasons),
        })

    out_rows = []
    # Truncated prefix rows (Q4 pre-inception / §2 first_row_placeholder) -> NULL adj, preserving 1:1 alignment
    for d in nav_dates[:active_start]:
        rec = {
            "nav_date": d,
            "calc_version": calc_version,
            "adj_factor": None,
            "adj_nav": None,
        }
        if has_ts:
            rec["ts_code"] = code
        out_rows.append(rec)
    for d, q_factor, q_adj in computed:
        rec = {
            "nav_date": d,
            "calc_version": calc_version,
            "adj_factor": None if is_unreliable else q_factor,
            "adj_nav": None if is_unreliable else q_adj,
        }
        if has_ts:
            rec["ts_code"] = code
        out_rows.append(rec)

    return pd.DataFrame(out_rows, columns=cols), issues, is_unreliable


def compute_fund_nav_adj(
    nav_df: pd.DataFrame,
    div_df: pd.DataFrame | None = None,
    split_df: pd.DataFrame | None = None,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    use_net_ex_date: bool = True,
    fund_type: str | None = None,
    fund_name: str | None = None,
    found_date: date | None = None,
    crowd_index: MarketCrowdIndex | None = None,
) -> pd.DataFrame:
    """Convenience wrapper returning only the `fund_nav_adj` DataFrame."""
    adj_df, _, _ = compute_fund_nav_adj_v2(
        nav_df,
        div_df,
        split_df,
        fund_type=fund_type,
        fund_name=fund_name,
        found_date=found_date,
        crowd_index=crowd_index,
        calc_version=calc_version,
        use_net_ex_date=use_net_ex_date,
    )
    return adj_df


def calculate_nav_adj_all(
    codes: list[str] | None = None,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    batch_size: int = 400,
    use_net_ex_date: bool = True,
    write_issues: bool = True,
    crowd_index: MarketCrowdIndex | None = None,
    engine=None,
) -> dict:
    """Compute and upsert `fund_nav_adj` (and B1/B2/B4/Q1-Q4 quality issues) for funds in `fund_nav`."""
    eng = engine or get_engine()
    if codes is None:
        with eng.connect() as c:
            # Cover every ts_code present in fund_nav (including codes absent from fund master) for 1:1 alignment
            codes = [r[0] for r in c.execute(
                text("SELECT DISTINCT ts_code FROM fund_nav ORDER BY ts_code")
            )]

    with eng.connect() as c:
        meta_rows = c.execute(select(Fund.ts_code, Fund.name, Fund.fund_type, Fund.found_date)).all()
    prefix_cnt: dict[str, int] = {}
    for r in meta_rows:
        p6 = r[0].split(".")[0]
        prefix_cnt[p6] = prefix_cnt.get(p6, 0) + 1
    meta_map = {r[0]: (r[1], r[2], r[3], prefix_cnt.get(r[0].split(".")[0], 0) > 1) for r in meta_rows}

    if crowd_index is None:
        crowd_index = build_market_crowd_index(eng)

    total_funds = len(codes)
    total_rows = 0
    total_issues = 0
    unreliable_funds = 0
    issue_counts: dict[str, int] = {}
    done_funds = 0

    log.info("calc_nav_adj start funds=%d calc_version=%s", total_funds, calc_version)

    for i in range(0, total_funds, batch_size):
        batch = codes[i:i + batch_size]
        with eng.connect() as c:
            input_as_of = c.execute(text("SELECT statement_timestamp()")).scalar_one()
            nav_all = pd.read_sql(
                select(
                    FundNav.ts_code, FundNav.nav_date, FundNav.unit_nav,
                    FundNav.accum_nav, FundNav.adj_nav_src,
                )
                .where(FundNav.ts_code.in_(batch))
                .order_by(FundNav.ts_code, FundNav.nav_date),
                c,
            )
            div_all = pd.read_sql(
                select(
                    FundDividend.ts_code, FundDividend.ann_date, FundDividend.imp_anndate,
                    FundDividend.base_date, FundDividend.record_date, FundDividend.ex_date,
                    FundDividend.net_ex_date, FundDividend.div_cash, FundDividend.div_proc,
                )
                .where(FundDividend.ts_code.in_(batch)),
                c,
            )
            split_all = pd.read_sql(
                select(
                    FundSplit.ts_code, FundSplit.split_date, FundSplit.split_ratio, FundSplit.raw_ratio,
                )
                .where(FundSplit.ts_code.in_(batch)),
                c,
            )

        div_by_code = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
        split_by_code = {k: g for k, g in split_all.groupby("ts_code", sort=False)} if not split_all.empty else {}

        frames: list[pd.DataFrame] = []
        batch_issues: list[dict] = []
        if not nav_all.empty:
            for code, nav_g in nav_all.groupby("ts_code", sort=False):
                fname, ftype, fdate, hsib = meta_map.get(code, (None, None, None, False))
                adj_df, iss, is_unrel = compute_fund_nav_adj_v2(
                    nav_g,
                    div_by_code.get(code),
                    split_by_code.get(code),
                    ts_code=code,
                    fund_type=ftype,
                    fund_name=fname,
                    found_date=fdate,
                    has_sibling=hsib,
                    crowd_index=crowd_index,
                    calc_version=calc_version,
                    use_net_ex_date=use_net_ex_date,
                )
                if not adj_df.empty:
                    frames.append(adj_df)
                if iss:
                    batch_issues.extend(iss)
                if is_unrel:
                    unreliable_funds += 1

        if frames:
            out = pd.concat(frames, ignore_index=True)
            out["calculated_at"] = input_as_of
            with eng.begin() as c:
                total_rows += upsert(
                    FundNavAdj.__table__, out, ["ts_code", "nav_date", "calc_version"], conn=c,
                )

        if write_issues and batch_issues:
            df_iss = pd.DataFrame(batch_issues).drop_duplicates(
                ["table_name", "ts_code", "date", "rule"], keep="last"
            )
            with eng.begin() as c:
                upsert(DataQualityIssue.__table__, df_iss, ["table_name", "ts_code", "date", "rule"], conn=c)
            for rname, cnt in df_iss["rule"].value_counts().items():
                issue_counts[rname] = issue_counts.get(rname, 0) + int(cnt)
            total_issues += len(df_iss)

        done_funds += len(batch)
        if done_funds % 2000 < batch_size or done_funds == total_funds:
            log.info(
                "calc_nav_adj progress %d/%d rows=%d unreliable=%d issues=%d",
                done_funds, total_funds, total_rows, unreliable_funds, total_issues,
            )

    log.info(
        "calc_nav_adj done funds=%d rows=%d unreliable=%d issues=%d by_rule=%s calc_version=%s",
        total_funds, total_rows, unreliable_funds, total_issues, issue_counts, calc_version,
    )
    return {
        "funds": total_funds,
        "rows": total_rows,
        "unreliable_funds": unreliable_funds,
        "issues": total_issues,
        "by_rule": issue_counts,
        "calc_version": calc_version,
    }
