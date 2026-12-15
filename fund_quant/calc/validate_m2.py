"""Milestone 2 data quality validation rules -> `data_quality_issue`.

Rules implemented (HANDOFF Section 7 M2 + M2 audit C1):
1. `adj_nav_ret_mismatch`:
   Daily return of self-computed `fund_nav_adj.adj_nav` vs Tushare `fund_nav.adj_nav_src`:
   flag when `|(1 + r_calc) / (1 + r_src) - 1| > 0.001` (0.1%).
2. `adj_self_jump` (C1):
   `|r_calc| > 25%` while `|r_src| < 5%` on non-money funds (detects self-adj cliffs).
3. `nav_jump_without_event` (and `nav_jump_after_gap` when gap > 10 calendar days):
   Single-day `unit_nav` return exceeds threshold (equity/mixed/REITs/other: 15%, bond: 3%, money: 1%)
   on a date with no dividend or split.
4. Missing NAV dates vs SSE `trade_calendar` (distinguishing disclosure cadence):
   - `missing_nav_daily`: non-QDII daily fund (post open-purchase / 90d), >= 1 SSE trading day missing.
   - `missing_nav_qdii`: QDII fund missing > 3 consecutive SSE trading days.
   - `missing_nav_periodic`: closed-end / 定期开放 / weekly-cadence fund missing > 10 consecutive SSE trading days.
   - `missing_nav_reits`: exchange periodic C-REITs missing > 150 consecutive SSE trading days.
5. `accum_nav_mismatch` (and `accum_nav_mismatch_with_split`):
   Compare `accum_nav` vs `unit_nav + cumulative deduplicated implemented div_cash`.
6. Coverage, staleness & referential integrity (C1 + B3):
   - `live_fund_no_nav`: live (`status='L'`) funds with 0 rows in `fund_nav`, with reason.
   - `null_status_no_nav`: NULL-status funds with 0 rows in `fund_nav` (suspected invalid code, retained).
   - `live_fund_nav_stale`: live funds whose latest `nav_date` lags the market reference date,
     categorized by frequency (`daily` > 10d, `weekly` > 15d, `reits` > 150d, `money` > 10d).
   - `nav_code_not_in_fund`: codes present in `fund_nav` but absent from `fund` master table.
   - `split_ratio_missing`: rows in `fund_split` with `split_ratio IS NULL`.
"""
from __future__ import annotations

import logging
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select, text

from ..db import get_engine
from ..models import DataQualityIssue, Fund, FundDividend, FundNav, FundNavAdj, FundSplit, TradeCalendar
from ..persistence import upsert
from .nav_adj import (
    AMORTIZED_COST_FUND_TYPES,
    DEFAULT_CALC_VERSION,
    FIRST_ROW_PLACEHOLDER_GAP_DAYS,
    MARKET_CROWD_MIN,
    SELF_JUMP_CALC_THR,
    SELF_JUMP_SRC_THR,
    MarketCrowdIndex,
    _anchor_dividends,
    _is_unrecorded_event_jump,
    _to_dec,
    build_market_crowd_index,
    deduplicate_dividends,
    detect_nav_spikes,
    evaluate_pre_inception_nav,
    level_shift_threshold,
    resolve_split_events,
)

log = logging.getLogger(__name__)

RET_MISMATCH_TOL = 0.001  # 0.1%
ACCUM_ABS_TOL = 0.01
ACCUM_REL_TOL = 0.005

# Trailing staleness thresholds in SSE open trading days by disclosure frequency (C1)
STALE_THR_DAILY = 10
STALE_THR_WEEKLY = 15
STALE_THR_REITS = 150
STALE_THR_MONEY = 10


def _is_qdii(meta: dict) -> bool:
    name = (meta.get("name") or "").upper()
    inv = (meta.get("invest_type") or "").upper()
    bench = (meta.get("benchmark") or "").upper()
    return "QDII" in name or "QDII" in inv or "QDII" in bench


def _trading_day_gaps(nav_dates: list[date], sse_index: dict[date, int]) -> list[int]:
    idxs = [sse_index[d] for d in nav_dates if d in sse_index]
    return [idxs[i] - idxs[i - 1] for i in range(1, len(idxs)) if idxs[i] > idxs[i - 1]]


def _is_periodic_reit(meta: dict, nav_dates: list[date], sse_index: dict[date, int]) -> bool:
    if meta.get("fund_type") != "REITs":
        return False
    if meta.get("market") != "E":
        return False
    if len(nav_dates) <= 20:
        return True
    gaps = _trading_day_gaps(nav_dates, sse_index)
    return bool(gaps and sorted(gaps)[len(gaps) // 2] >= 10)


def _is_periodic_or_closed(meta: dict, nav_dates: list[date], sse_index: dict[date, int]) -> bool:
    """Detect closed-end, regular-open (定期开放), or weekly-NAV disclosure funds."""
    name = meta.get("name") or ""
    sub_type = meta.get("sub_type") or ""
    if any(k in name for k in ("封闭", "定开", "定期开放", "滚动持有", "持有期")) or "封闭" in sub_type:
        if len(nav_dates) >= 10:
            gaps = _trading_day_gaps(nav_dates, sse_index)
            if gaps and sorted(gaps)[len(gaps) // 2] <= 2:
                return False
        return True
    if len(nav_dates) >= 10:
        gaps = _trading_day_gaps(nav_dates, sse_index)
        if gaps and sorted(gaps)[len(gaps) // 2] >= 4:
            return True
    return False


def classify_disclosure_freq(meta: dict, nav_dates: list[date], sse_index: dict[date, int]) -> tuple[str, int]:
    """Return `(freq_category, stale_trading_day_threshold)` for a live fund."""
    if meta.get("fund_type") in AMORTIZED_COST_FUND_TYPES:
        return "money", STALE_THR_MONEY
    if _is_periodic_reit(meta, nav_dates, sse_index):
        return "reits", STALE_THR_REITS
    if _is_periodic_or_closed(meta, nav_dates, sse_index):
        return "weekly", STALE_THR_WEEKLY
    return "daily", STALE_THR_DAILY


def jump_threshold_for_fund(fund_type: str | None) -> float:
    if fund_type == "债券型":
        return 0.03
    if fund_type in AMORTIZED_COST_FUND_TYPES:
        return 0.01
    return 0.15


def classify_pre_inception_nav(
    ts_code: str,
    found_date: date,
    min_pre_d: date,
    max_pre_d: date,
    pre_rows: int,
    last_pre_u: float | None,
    first_post_d: date | None,
    first_post_u: float | None,
    *,
    has_sibling: bool = False,
) -> dict:
    """Q4 deterministic classification of pre-inception NAV rows (`nav_date < fund.found_date`)."""
    span_days = (found_date - min_pre_d).days
    gap_days = (first_post_d - max_pre_d).days if first_post_d is not None else None
    u_jump = (
        abs(first_post_u / last_pre_u - 1.0)
        if (first_post_u is not None and last_pre_u is not None and last_pre_u > 0)
        else 0.0
    )

    if span_days <= 7:
        category = "pre_found_1to7d"
        sub = "1d_par_1.0" if (span_days == 1 and last_pre_u is not None and abs(last_pre_u - 1.0) < 0.001) else "2to7d_or_nonpar"
    elif first_post_d is None or (gap_days is not None and gap_days > 30) or u_jump > 0.10:
        category = "code_reuse_or_reset"
        if first_post_d is None:
            sub = "pre_only_no_post_nav"
        elif gap_days is not None and gap_days > 30:
            sub = "gap_gt30d_code_reuse"
        else:
            sub = "nav_reset_or_jump_at_found"
    else:
        category = "transformation_date"
        if ts_code[:2] in ("85", "86", "87", "88", "90", "91", "92", "95", "97"):
            sub = "broker_collective_conversion"
        elif found_date == date(2021, 1, 1) or has_sibling:
            sub = "structured_or_lof_conversion"
        else:
            sub = "general_fund_transformation"

    return {
        "table_name": "fund_nav",
        "ts_code": ts_code,
        "date": found_date,
        "rule": "pre_inception_nav",
        "detail": (
            f"category={category} sub={sub} pre_rows={pre_rows} "
            f"pre_span={min_pre_d}..{max_pre_d} found_date={found_date} "
            f"first_post={first_post_d} gap_days={gap_days} u_jump={u_jump:.2%}"
        ),
    }


def validate_single_fund(
    ts_code: str,
    meta: dict,
    nav_df: pd.DataFrame,
    adj_df: pd.DataFrame,
    div_df: pd.DataFrame,
    split_df: pd.DataFrame,
    sse_open_dates: list[date],
    sse_index: dict[date, int],
    *,
    market_ref_date: date | None = None,
    crowd_index: MarketCrowdIndex | None = None,
) -> list[dict]:
    """Run all per-fund M2 quality checks and return a list of issue dicts (pure function)."""
    issues: list[dict] = []
    if nav_df.empty:
        return issues

    nav = nav_df.sort_values("nav_date").drop_duplicates("nav_date", keep="last").reset_index(drop=True)
    fund_type = meta.get("fund_type")
    is_money = fund_type in AMORTIZED_COST_FUND_TYPES

    nav_dates = [d for d in nav["nav_date"].tolist() if d is not None]
    unit_navs_dec = [_to_dec(v) for v in nav["unit_nav"].tolist()]
    accum_navs_dec = (
        [_to_dec(v) for v in nav["accum_nav"].tolist()]
        if "accum_nav" in nav.columns
        else [None] * len(nav_dates)
    )

    # Build event date sets:
    # - Dividends: raw ex_date/net_ex_date + anchored deduplicated eff_date
    # - Splits (P5): match by ACTUAL effective split date after B2/P4 shifting (not unshifted split_date)
    event_dates: set[date] = set()
    if not div_df.empty:
        for row in div_df.itertuples(index=False):
            ex_d = getattr(row, "ex_date", None)
            net_ex_d = getattr(row, "net_ex_date", None)
            for d in (ex_d, net_ex_d):
                if d is not None and not pd.isna(d):
                    event_dates.add(d)

    dedup_divs = deduplicate_dividends(div_df, use_net_ex_date=True)
    impl_divs: list[tuple[date, float]] = [(e.eff_date, float(e.div_cash)) for e in dedup_divs]
    div_at_idx: dict[int, list] = {}
    if nav_dates:
        first_nav_d, last_nav_d = nav_dates[0], nav_dates[-1]
        for ev in dedup_divs:
            if first_nav_d < ev.eff_date <= last_nav_d:
                idx = bisect_left(nav_dates, ev.eff_date)
                if idx < len(nav_dates):
                    div_at_idx.setdefault(idx, []).append(ev)
                    event_dates.add(nav_dates[idx])

    has_splits = False
    sorted_splits: list[tuple[date, float]] = []
    if not split_df.empty and nav_dates:
        _, _, _, eff_splits, null_eff_dates = resolve_split_events(
            nav_dates,
            unit_navs_dec,
            accum_navs_dec,
            div_at_idx,
            split_df,
            ts_code=ts_code,
            fund_type=fund_type,
        )
        for eff_sd, sr_dec in eff_splits:
            event_dates.add(eff_sd)
            has_splits = True
            sorted_splits.append((eff_sd, float(sr_dec)))
        for nd in null_eff_dates:
            event_dates.add(nd)
        sorted_splits = sorted(set(sorted_splits), key=lambda x: x[0])

    # Rules 1 & 2: adj_nav_ret_mismatch (>0.1%) and adj_self_jump (|r_calc|>25% & |r_src|<5%)
    if not adj_df.empty and not is_money and "adj_nav_src" in nav.columns:
        merged = nav[["nav_date", "unit_nav", "adj_nav_src"]].merge(
            adj_df[["nav_date", "adj_nav"]], on="nav_date", how="inner"
        ).sort_values("nav_date")
        prev_calc = None
        prev_src = None
        for row in merged.itertuples(index=False):
            c_val = float(row.adj_nav) if row.adj_nav is not None and not pd.isna(row.adj_nav) else None
            s_val = float(row.adj_nav_src) if row.adj_nav_src is not None and not pd.isna(row.adj_nav_src) else None
            if c_val is not None and s_val is not None and c_val > 0 and s_val > 0:
                if prev_calc is not None and prev_src is not None:
                    g_calc = c_val / prev_calc
                    g_src = s_val / prev_src
                    r_calc = g_calc - 1.0
                    r_src = g_src - 1.0
                    rel_diff = abs(g_calc / g_src - 1.0)
                    if rel_diff > RET_MISMATCH_TOL:
                        issues.append({
                            "table_name": "fund_nav_adj",
                            "ts_code": ts_code,
                            "date": row.nav_date,
                            "rule": "adj_nav_ret_mismatch",
                            "detail": (
                                f"r_calc={r_calc:.6f} r_src={r_src:.6f} "
                                f"rel_diff={rel_diff:.6f} adj_calc={c_val:.6f} adj_src={s_val:.6f} "
                                f"on_event={row.nav_date in event_dates}"
                            ),
                        })
                    if abs(r_calc) > SELF_JUMP_CALC_THR and abs(r_src) < SELF_JUMP_SRC_THR:
                        issues.append({
                            "table_name": "fund_nav_adj",
                            "ts_code": ts_code,
                            "date": row.nav_date,
                            "rule": "adj_self_jump",
                            "detail": (
                                f"r_calc={r_calc:.6f} r_src={r_src:.6f} "
                                f"adj_calc={c_val:.6f} adj_src={s_val:.6f}"
                            ),
                        })
                prev_calc = c_val
                prev_src = s_val
            else:
                prev_calc = None
                prev_src = None

    # Rule 3d (Q4): Pre-inception NAV (`nav_date < found_date`) using v2 factor logic (`adj_jump`)
    # Run BEFORE Q2/Q3 so `active_start` matches `compute_fund_nav_adj_v2` identically.
    found_d_q4 = meta.get("found_date")
    pre_iss, active_start, _q4_cat = evaluate_pre_inception_nav(
        ts_code,
        found_d_q4,
        nav_dates,
        unit_navs_dec,
        accum_navs_dec,
        div_df,
        split_df,
        fund_type=fund_type,
        has_sibling=bool(meta.get("has_sibling")),
    )
    if pre_iss is not None:
        issues.append(pre_iss)

    # Mirror §2 first-row 1.0000 placeholder shift on remaining active series (for non-money funds)
    if not is_money and active_start < len(nav_dates):
        a_dates_chk = nav_dates[active_start:]
        a_units_chk = unit_navs_dec[active_start:]
        a_accums_chk = accum_navs_dec[active_start:]
        pos_idxs = [i for i, u in enumerate(a_units_chk) if u is not None and u > 0]
        if len(pos_idxs) >= 2:
            i0, i1 = pos_idxs[0], pos_idxs[1]
            u0_f = float(a_units_chk[i0])
            if abs(u0_f - 1.0) < 1e-6:
                pre_div_idx = _anchor_dividends(a_dates_chk, dedup_divs)
                pre_spl_idx, _, _, _, _ = resolve_split_events(
                    a_dates_chk, a_units_chk, a_accums_chk, pre_div_idx, split_df,
                    ts_code=ts_code, fund_type=fund_type,
                )
                f1 = 1.0
                for ev in pre_div_idx.get(i1, []):
                    f1 *= 1.0 + float(ev.div_cash) / float(a_units_chk[i1])
                for sr in pre_spl_idx.get(i1, []):
                    f1 *= float(sr)
                adj_r01 = (float(a_units_chk[i1]) * f1) / u0_f - 1.0
                gap01 = (a_dates_chk[i1] - a_dates_chk[i0]).days
                if abs(adj_r01) > level_shift_threshold(fund_type) or gap01 > FIRST_ROW_PLACEHOLDER_GAP_DAYS:
                    active_start += i1

    # Rule 3a (Q2): Single-day raw unit_nav V-spike (`nav_spike` / `market_move_exempt`)
    if active_start < len(nav_dates):
        spike_issues, spike_exempt, spike_dates, spike_recovery_dates = detect_nav_spikes(
            nav_dates[active_start:],
            unit_navs_dec[active_start:],
            ts_code=ts_code,
            accum_navs=accum_navs_dec[active_start:],
            crowd_index=crowd_index,
            self_in_sample=(not is_money),
        )
        if spike_exempt:
            issues.extend(spike_exempt)
        if spike_issues:
            issues.extend(spike_issues)
    else:
        spike_dates, spike_recovery_dates = set(), set()

    # Build raw return / unit_nav / accum_nav lookup maps for Rule 3b market crowd & unrecorded-event checks
    raw_u_map: dict[date, float] = {}
    raw_a_map: dict[date, float | None] = {}
    raw_r_map: dict[date, float] = {}
    prev_raw_u: float | None = None
    for d_r, u_dec, a_dec in zip(nav_dates, unit_navs_dec, accum_navs_dec):
        if u_dec is not None and u_dec > 0:
            u_f = float(u_dec)
            raw_u_map[d_r] = u_f
            raw_a_map[d_r] = float(a_dec) if (a_dec is not None and a_dec > 0) else None
            if prev_raw_u is not None:
                raw_r_map[d_r] = u_f / prev_raw_u - 1.0
            prev_raw_u = u_f

    # Rule 3b (Q3): Permanent adjusted-NAV jump (`nav_level_shift` / `market_move_exempt`)
    if not adj_df.empty and not is_money and "adj_nav" in adj_df.columns:
        ls_thr = level_shift_threshold(fund_type)
        adj_sorted = adj_df[["nav_date", "adj_nav"]].sort_values("nav_date")
        split_by_d_val: dict[date, float] = {}
        for eff_sd, sr_f in sorted_splits:
            split_by_d_val[eff_sd] = split_by_d_val.get(eff_sd, 1.0) * sr_f
        cum_split_val = 1.0
        prev_ls_d = None
        prev_ls_a = None
        for row in adj_sorted.itertuples(index=False):
            if row.nav_date in split_by_d_val:
                cum_split_val *= split_by_d_val[row.nav_date]
            a_val = float(row.adj_nav) if row.adj_nav is not None and not pd.isna(row.adj_nav) else None
            if a_val is not None and a_val > 0:
                if prev_ls_a is not None and prev_ls_d is not None:
                    r_adj = a_val / prev_ls_a - 1.0
                    if abs(r_adj) > ls_thr and row.nav_date not in spike_dates and row.nav_date not in spike_recovery_dates:
                        u_prev_f = raw_u_map.get(prev_ls_d)
                        u_curr_f = raw_u_map.get(row.nav_date)
                        unrec = (
                            _is_unrecorded_event_jump(
                                u_prev_f, u_curr_f,
                                raw_a_map.get(prev_ls_d), raw_a_map.get(row.nav_date),
                                cum_split=cum_split_val,
                                has_matched_event=(row.nav_date in event_dates),
                            )
                            if (u_prev_f and u_curr_f)
                            else False
                        )
                        cc = (
                            crowd_index.crowd(
                                row.nav_date, r_adj,
                                self_raw_r=raw_r_map.get(row.nav_date),
                                self_in_sample=(not is_money),
                            )
                            if crowd_index is not None
                            else None
                        )
                        if cc is not None and cc >= MARKET_CROWD_MIN and not unrec:
                            issues.append({
                                "table_name": "fund_nav_adj",
                                "ts_code": ts_code,
                                "date": row.nav_date,
                                "rule": "market_move_exempt",
                                "detail": (
                                    f"orig_rule=nav_level_shift date={row.nav_date} r_calc={r_adj:+.4%} "
                                    f"crowd={cc} thr={MARKET_CROWD_MIN} ls_thr={ls_thr:.0%} "
                                    f"prev={prev_ls_d}:{prev_ls_a:.6f} curr={row.nav_date}:{a_val:.6f} "
                                    f"fund_type={fund_type}"
                                ),
                            })
                        else:
                            crowd_note = f" crowd={cc}" if cc is not None else ""
                            unrec_note = " unrecorded_event=True" if unrec else ""
                            issues.append({
                                "table_name": "fund_nav_adj",
                                "ts_code": ts_code,
                                "date": row.nav_date,
                                "rule": "nav_level_shift",
                                "detail": (
                                    f"r_calc={r_adj:+.4%} thr={ls_thr:.0%} "
                                    f"prev={prev_ls_d}:{prev_ls_a:.6f} curr={row.nav_date}:{a_val:.6f} "
                                    f"fund_type={fund_type}{crowd_note}{unrec_note}"
                                ),
                            })
                prev_ls_d = row.nav_date
                prev_ls_a = a_val

    # Rule 3c: Single-day unit_nav jump exceeding threshold without dividend or split
    thr = jump_threshold_for_fund(fund_type)
    prev_d = None
    prev_u = None
    for row in nav.itertuples(index=False):
        d = row.nav_date
        u = float(row.unit_nav) if row.unit_nav is not None and not pd.isna(row.unit_nav) else None
        if u is not None and u > 0:
            if prev_u is not None and prev_d is not None:
                ret = u / prev_u - 1.0
                if abs(ret) > thr and d not in event_dates:
                    gap_cal = (d - prev_d).days
                    rule_name = "nav_jump_without_event" if gap_cal <= 10 else "nav_jump_after_gap"
                    issues.append({
                        "table_name": "fund_nav",
                        "ts_code": ts_code,
                        "date": d,
                        "rule": rule_name,
                        "detail": (
                            f"ret={ret:.4%} thr={thr:.0%} prev={prev_d}:{prev_u:.6f} "
                            f"curr={d}:{u:.6f} gap_cal_days={gap_cal} fund_type={fund_type}"
                        ),
                    })
            prev_d = d
            prev_u = u

    # Rule 4: Missing NAV dates vs SSE trade calendar (distinguishing QDII / periodic / REITs / initial period)
    if len(nav_dates) >= 2 and sse_open_dates:
        found_d = meta.get("found_date")
        purc_d = meta.get("purc_startdate")
        delist_d = meta.get("delist_date")
        start_check = nav_dates[0]
        if purc_d is not None and purc_d > start_check:
            start_check = purc_d
        elif found_d is not None:
            init_end = found_d + timedelta(days=90)
            if init_end > start_check:
                start_check = init_end
        end_check = nav_dates[-1]
        if delist_d is not None and delist_d < end_check:
            end_check = delist_d

        if start_check < end_check:
            nav_set = set(nav_dates)
            lo = bisect_left(sse_open_dates, start_check)
            hi = bisect_right(sse_open_dates, end_check)
            expected = sse_open_dates[lo:hi]

            is_qdii = _is_qdii(meta)
            is_reit_per = _is_periodic_reit(meta, nav_dates, sse_index)
            is_periodic = _is_periodic_or_closed(meta, nav_dates, sse_index)

            if is_reit_per:
                rule_name = "missing_nav_reits"
                min_run = STALE_THR_REITS + 1
            elif is_periodic:
                rule_name = "missing_nav_periodic"
                min_run = 11
            elif is_qdii:
                rule_name = "missing_nav_qdii"
                min_run = 4
            else:
                rule_name = "missing_nav_daily"
                min_run = 1

            run: list[date] = []
            for d in expected:
                if d not in nav_set:
                    run.append(d)
                else:
                    if len(run) >= min_run:
                        issues.append({
                            "table_name": "fund_nav",
                            "ts_code": ts_code,
                            "date": run[0],
                            "rule": rule_name,
                            "detail": (
                                f"missing {len(run)} SSE trading day(s): {run[0]}..{run[-1]} "
                                f"(qdii={is_qdii}, periodic={is_periodic}, reits_periodic={is_reit_per}, "
                                f"status={meta.get('status')})"
                            ),
                        })
                    run = []
            if len(run) >= min_run:
                issues.append({
                    "table_name": "fund_nav",
                    "ts_code": ts_code,
                    "date": run[0],
                    "rule": rule_name,
                    "detail": (
                        f"missing {len(run)} SSE trading day(s): {run[0]}..{run[-1]} "
                        f"(qdii={is_qdii}, periodic={is_periodic}, reits_periodic={is_reit_per}, "
                        f"status={meta.get('status')})"
                    ),
                })

    # Rule 5 (C1): Live fund trailing staleness (`live_fund_nav_stale`), categorized by frequency
    if meta.get("status") == "L" and nav_dates and market_ref_date is not None and sse_open_dates:
        last_d = nav_dates[-1]
        if last_d < market_ref_date:
            lo = bisect_right(sse_open_dates, last_d)
            hi = bisect_right(sse_open_dates, market_ref_date)
            lag_td = max(0, hi - lo)
            freq, thr_td = classify_disclosure_freq(meta, nav_dates, sse_index)
            if lag_td > thr_td:
                issues.append({
                    "table_name": "fund",
                    "ts_code": ts_code,
                    "date": last_d,
                    "rule": "live_fund_nav_stale",
                    "detail": (
                        f"freq={freq} last_nav={last_d} ref_date={market_ref_date} "
                        f"lag_trading_days={lag_td} thr={thr_td} fund_type={fund_type} market={meta.get('market')}"
                    ),
                })

    # Rule 6: accum_nav vs unit_nav + cumulative deduplicated per-unit dividends
    if not is_money and "accum_nav" in nav.columns:
        first_valid = nav.dropna(subset=["unit_nav", "accum_nav"])
        if not first_valid.empty:
            first_d = first_valid.iloc[0]["nav_date"]
            div_ptr = 0
            split_ptr = 0
            init_gap = abs(float(first_valid.iloc[0]["accum_nav"]) - float(first_valid.iloc[0]["unit_nav"]))
            if init_gap <= ACCUM_ABS_TOL:
                while div_ptr < len(impl_divs) and impl_divs[div_ptr][0] <= first_d:
                    div_ptr += 1
                while split_ptr < len(sorted_splits) and sorted_splits[split_ptr][0] <= first_d:
                    split_ptr += 1

            cum_div = 0.0
            cum_div_mul = 0.0
            cum_split = 1.0
            rule_name = "accum_nav_mismatch_with_split" if has_splits else "accum_nav_mismatch"
            last_reported_diff: float | None = None
            prev_add_gap: float | None = None
            for row in nav.itertuples(index=False):
                d = row.nav_date
                while split_ptr < len(sorted_splits) and sorted_splits[split_ptr][0] <= d:
                    cum_split *= sorted_splits[split_ptr][1]
                    split_ptr += 1
                while div_ptr < len(impl_divs) and impl_divs[div_ptr][0] <= d:
                    c_val = impl_divs[div_ptr][1]
                    cum_div += c_val
                    cum_div_mul += c_val * cum_split
                    div_ptr += 1

                u = row.unit_nav
                a = row.accum_nav
                if u is None or a is None or pd.isna(u) or pd.isna(a):
                    continue
                u_f, a_f = float(u), float(a)
                tol = max(ACCUM_ABS_TOL, ACCUM_REL_TOL * abs(a_f))

                if not has_splits:
                    expected_a = u_f + cum_div
                    diff = a_f - expected_a
                    if abs(diff) > tol:
                        if last_reported_diff is None or abs(diff - last_reported_diff) > tol:
                            issues.append({
                                "table_name": "fund_nav",
                                "ts_code": ts_code,
                                "date": d,
                                "rule": rule_name,
                                "detail": (
                                    f"accum_nav={a_f:.6f} expected(unit+cum_div)={expected_a:.6f} "
                                    f"diff={diff:+.6f} unit_nav={u_f:.6f} cum_div={cum_div:.6f} "
                                    f"has_splits=False"
                                ),
                            })
                            last_reported_diff = diff
                    else:
                        last_reported_diff = None
                else:
                    expected_mul = u_f * cum_split + cum_div_mul
                    diff_mul = a_f - expected_mul
                    add_gap = a_f - (u_f + cum_div)
                    if abs(diff_mul) > tol:
                        add_gap_stable = (prev_add_gap is not None and abs(add_gap - prev_add_gap) <= tol)
                        if not add_gap_stable and (last_reported_diff is None or abs(diff_mul - last_reported_diff) > tol):
                            issues.append({
                                "table_name": "fund_nav",
                                "ts_code": ts_code,
                                "date": d,
                                "rule": rule_name,
                                "detail": (
                                    f"accum_nav={a_f:.6f} expected_mul={expected_mul:.6f} "
                                    f"diff_mul={diff_mul:+.6f} unit_nav={u_f:.6f} "
                                    f"cum_split={cum_split:.6f} cum_div_mul={cum_div_mul:.6f}"
                                ),
                            })
                            last_reported_diff = diff_mul
                    else:
                        last_reported_diff = None
                    prev_add_gap = add_gap

    return issues


def check_nav_coverage(codes: list[str] | None = None) -> list[dict]:
    """Flag funds missing NAV, allowing published money yields for live funds."""
    eng = get_engine()
    where_clause = ""
    params: dict = {}
    if codes is not None:
        where_clause = "AND f.ts_code = ANY(:codes)"
        params["codes"] = codes

    sql = text(f"""
        SELECT f.ts_code, f.name, f.fund_type, f.market, f.status,
               f.found_date, f.issue_date, f.delist_date, f.purc_startdate,
               s.raw_kv->>'nav_coverage_note' AS issuer_note
        FROM fund f
        LEFT JOIN fund_meta_supplement s ON s.ts_code = f.ts_code
          AND s.source = 'issuer_notice' AND s.name = f.name AND s.found_date = f.found_date
        WHERE NOT EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code)
          AND (f.status = 'L' OR f.status IS NULL)
          AND (f.status IS NULL OR (
              (f.found_date IS NULL OR f.found_date <= CURRENT_DATE)
              AND NOT EXISTS (
                  SELECT 1 FROM fund_money_yield y WHERE y.ts_code = f.ts_code
                    AND (y.income_per_10k IS NOT NULL OR y.yield_7d_pct IS NOT NULL)
              )
          ))
          {where_clause}
        ORDER BY f.ts_code
    """)
    today = date.today()
    issues: list[dict] = []
    with eng.connect() as c:
        for r in c.execute(sql, params).mappings():
            if r["status"] == "L":
                reasons = []
                if r["found_date"] is None:
                    reasons.append("found_date is NULL")
                elif r["found_date"] >= today - timedelta(days=14):
                    reasons.append(f"newly founded ({r['found_date']})")
                else:
                    reasons.append(f"founded {r['found_date']}, no stored NAV or money yield")
                if r["delist_date"] is not None:
                    reasons.append(f"delist_date={r['delist_date']}")
                if r["issuer_note"]:
                    reasons.append(r["issuer_note"])
                reasons.append(f"market={r['market']} fund_type={r['fund_type']}")
                issues.append({
                    "table_name": "fund",
                    "ts_code": r["ts_code"],
                    "date": None,
                    "rule": "live_fund_no_nav",
                    "detail": "; ".join(reasons),
                })
            else:
                issues.append({
                    "table_name": "fund",
                    "ts_code": r["ts_code"],
                    "date": None,
                    "rule": "null_status_no_nav",
                    "detail": (
                        f"suspected invalid code (status=NULL, found_date={r['found_date']}, "
                        f"market={r['market']}, fund_type={r['fund_type']}); retained in fund table"
                    ),
                })
    return issues


def check_orphan_nav_codes() -> list[dict]:
    """C1: Detect every `ts_code` in `fund_nav` that does not exist in `fund` master table."""
    eng = get_engine()
    sql = text("""
        SELECT n.ts_code, count(*) rows, min(n.nav_date) min_d, max(n.nav_date) max_d
        FROM fund_nav n
        WHERE NOT EXISTS (SELECT 1 FROM fund f WHERE f.ts_code = n.ts_code)
        GROUP BY n.ts_code
        ORDER BY n.ts_code
    """)
    issues: list[dict] = []
    with eng.connect() as c:
        for r in c.execute(sql).mappings():
            issues.append({
                "table_name": "fund_nav",
                "ts_code": r["ts_code"],
                "date": r["max_d"],
                "rule": "nav_code_not_in_fund",
                "detail": (
                    f"orphan code in fund_nav (absent from fund master): "
                    f"rows={r['rows']} span={r['min_d']}..{r['max_d']}"
                ),
            })
    return issues


def check_missing_split_ratios() -> list[dict]:
    """B3: Ensure every `fund_split` row with `split_ratio IS NULL` is recorded in `data_quality_issue`."""
    eng = get_engine()
    sql = text("""
        SELECT ts_code, split_date, split_type, raw_ratio
        FROM fund_split
        WHERE split_ratio IS NULL OR split_ratio <= 0
        ORDER BY ts_code, split_date
    """)
    issues: list[dict] = []
    with eng.connect() as c:
        for r in c.execute(sql).mappings():
            issues.append({
                "table_name": "fund_split",
                "ts_code": r["ts_code"],
                "date": r["split_date"],
                "rule": "split_ratio_missing",
                "detail": f"split_date={r['split_date']} split_type={r['split_type']} raw_ratio={r['raw_ratio']}",
            })
    return issues


def check_pre_inception_nav(codes: list[str] | None = None, *, batch_size: int = 200) -> list[dict]:
    """Q4 (M2-fix3 §3): Classify every fund having `fund_nav.nav_date < fund.found_date`
    using the exact same v2 factor logic (`evaluate_pre_inception_nav`, `adj_jump`).
    """
    eng = get_engine()
    where_clause = ""
    params: dict = {}
    if codes is not None:
        where_clause = "AND f.ts_code = ANY(:codes)"
        params["codes"] = codes

    with eng.connect() as c:
        all_codes = [r[0] for r in c.execute(select(Fund.ts_code))]
        cand_rows = c.execute(text(f"""
            SELECT f.ts_code, f.fund_type, f.found_date
            FROM fund f
            WHERE f.found_date IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM fund_nav n
                  WHERE n.ts_code = f.ts_code AND n.nav_date < f.found_date
              )
              {where_clause}
            ORDER BY f.ts_code
        """), params).mappings().all()

    prefix_cnt: dict[str, int] = {}
    for tc in all_codes:
        p6 = tc.split(".")[0]
        prefix_cnt[p6] = prefix_cnt.get(p6, 0) + 1

    meta_by_code = {
        r["ts_code"]: {
            "ts_code": r["ts_code"],
            "fund_type": r["fund_type"],
            "found_date": r["found_date"],
            "has_sibling": prefix_cnt.get(r["ts_code"].split(".")[0], 0) > 1,
        }
        for r in cand_rows
    }
    target_codes = list(meta_by_code.keys())
    issues: list[dict] = []

    for i in range(0, len(target_codes), batch_size):
        batch = target_codes[i:i + batch_size]
        with eng.connect() as c:
            nav_all = pd.read_sql(
                select(FundNav.ts_code, FundNav.nav_date, FundNav.unit_nav, FundNav.accum_nav)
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
                select(FundSplit.ts_code, FundSplit.split_date, FundSplit.split_ratio, FundSplit.raw_ratio)
                .where(FundSplit.ts_code.in_(batch)),
                c,
            )
        div_g = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
        spl_g = {k: g for k, g in split_all.groupby("ts_code", sort=False)} if not split_all.empty else {}
        if not nav_all.empty:
            for tc, ng in nav_all.groupby("ts_code", sort=False):
                m = meta_by_code[tc]
                ng_s = ng.sort_values("nav_date").drop_duplicates("nav_date", keep="last")
                ndates = [d for d in ng_s["nav_date"].tolist() if d is not None]
                unavs = [_to_dec(v) for v in ng_s["unit_nav"].tolist()]
                anavs = [_to_dec(v) for v in ng_s["accum_nav"].tolist()]
                iss, _, _ = evaluate_pre_inception_nav(
                    tc,
                    m["found_date"],
                    ndates,
                    unavs,
                    anavs,
                    div_g.get(tc),
                    spl_g.get(tc),
                    fund_type=m["fund_type"],
                    has_sibling=bool(m["has_sibling"]),
                )
                if iss is not None:
                    issues.append(iss)
    return issues


def _get_market_ref_date(eng) -> date | None:
    """Latest nav_date with >= 10,000 funds in `fund_nav` (e.g. latest full market trading day)."""
    with eng.connect() as c:
        row = c.execute(text("""
            SELECT nav_date
            FROM fund_nav
            WHERE nav_date >= (SELECT max(nav_date) - INTERVAL '14 days' FROM fund_nav)
            GROUP BY nav_date
            HAVING count(*) >= 10000
            ORDER BY nav_date DESC
            LIMIT 1
        """)).first()
        return row[0] if row else None


def validate_m2_all(
    codes: list[str] | None = None,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    batch_size: int = 300,
    include_coverage: bool = True,
    crowd_index: MarketCrowdIndex | None = None,
) -> dict:
    """Run all M2 data quality checks across funds and upsert results into `data_quality_issue`."""
    eng = get_engine()
    if crowd_index is None:
        crowd_index = build_market_crowd_index(eng)
    with eng.connect() as c:
        sse_open_dates = [
            r[0] for r in c.execute(
                select(TradeCalendar.cal_date)
                .where(TradeCalendar.exchange == "SSE", TradeCalendar.is_open.is_(True))
                .order_by(TradeCalendar.cal_date)
            )
        ]
    sse_index = {d: i for i, d in enumerate(sse_open_dates)}
    market_ref_date = _get_market_ref_date(eng)

    with eng.connect() as c:
        all_codes_for_sib = [r[0] for r in c.execute(select(Fund.ts_code))]
        if codes is None:
            meta_rows = c.execute(
                select(
                    Fund.ts_code, Fund.name, Fund.fund_type, Fund.invest_type,
                    Fund.sub_type, Fund.market, Fund.status, Fund.found_date,
                    Fund.delist_date, Fund.purc_startdate, Fund.benchmark,
                ).order_by(Fund.ts_code)
            ).mappings().all()
        else:
            meta_rows = c.execute(
                select(
                    Fund.ts_code, Fund.name, Fund.fund_type, Fund.invest_type,
                    Fund.sub_type, Fund.market, Fund.status, Fund.found_date,
                    Fund.delist_date, Fund.purc_startdate, Fund.benchmark,
                ).where(Fund.ts_code.in_(codes)).order_by(Fund.ts_code)
            ).mappings().all()

    prefix_cnt: dict[str, int] = {}
    for tc in all_codes_for_sib:
        p6 = tc.split(".")[0]
        prefix_cnt[p6] = prefix_cnt.get(p6, 0) + 1

    meta_map = {}
    for r in meta_rows:
        d_meta = dict(r)
        d_meta["has_sibling"] = prefix_cnt.get(r["ts_code"].split(".")[0], 0) > 1
        meta_map[r["ts_code"]] = d_meta
    target_codes = list(meta_map.keys())
    rule_counts: dict[str, int] = {}
    total_issues = 0

    log.info(
        "validate_m2 start funds=%d calc_version=%s market_ref_date=%s",
        len(target_codes), calc_version, market_ref_date,
    )

    for i in range(0, len(target_codes), batch_size):
        batch = target_codes[i:i + batch_size]
        with eng.connect() as c:
            nav_all = pd.read_sql(
                select(FundNav.ts_code, FundNav.nav_date, FundNav.unit_nav,
                       FundNav.accum_nav, FundNav.adj_nav_src)
                .where(FundNav.ts_code.in_(batch))
                .order_by(FundNav.ts_code, FundNav.nav_date),
                c,
            )
            adj_all = pd.read_sql(
                select(FundNavAdj.ts_code, FundNavAdj.nav_date, FundNavAdj.adj_nav)
                .where(FundNavAdj.ts_code.in_(batch), FundNavAdj.calc_version == calc_version)
                .order_by(FundNavAdj.ts_code, FundNavAdj.nav_date),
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
                select(FundSplit.ts_code, FundSplit.split_date, FundSplit.split_ratio)
                .where(FundSplit.ts_code.in_(batch)),
                c,
            )

        nav_g = {k: g for k, g in nav_all.groupby("ts_code", sort=False)} if not nav_all.empty else {}
        adj_g = {k: g for k, g in adj_all.groupby("ts_code", sort=False)} if not adj_all.empty else {}
        div_g = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
        split_g = {k: g for k, g in split_all.groupby("ts_code", sort=False)} if not split_all.empty else {}

        batch_issues: list[dict] = []
        for code in batch:
            n_df = nav_g.get(code)
            if n_df is None or n_df.empty:
                continue
            batch_issues.extend(
                validate_single_fund(
                    code,
                    meta_map[code],
                    n_df,
                    adj_g.get(code, pd.DataFrame()),
                    div_g.get(code, pd.DataFrame()),
                    split_g.get(code, pd.DataFrame()),
                    sse_open_dates,
                    sse_index,
                    market_ref_date=market_ref_date,
                    crowd_index=crowd_index,
                )
            )

        if batch_issues:
            df_iss = pd.DataFrame(batch_issues).drop_duplicates(
                ["table_name", "ts_code", "date", "rule"], keep="last"
            )
            upsert(DataQualityIssue.__table__, df_iss, ["table_name", "ts_code", "date", "rule"])
            for rname, cnt in df_iss["rule"].value_counts().items():
                rule_counts[rname] = rule_counts.get(rname, 0) + int(cnt)
            total_issues += len(df_iss)

        done = min(i + batch_size, len(target_codes))
        if done % 2000 < batch_size or done == len(target_codes):
            log.info("validate_m2 progress %d/%d issues=%d", done, len(target_codes), total_issues)

    if include_coverage:
        extra_issues = check_nav_coverage(codes)
        if codes is None:
            extra_issues.extend(check_orphan_nav_codes())
            extra_issues.extend(check_missing_split_ratios())
        if extra_issues:
            df_ext = pd.DataFrame(extra_issues).drop_duplicates(
                ["table_name", "ts_code", "date", "rule"], keep="last"
            )
            upsert(DataQualityIssue.__table__, df_ext, ["table_name", "ts_code", "date", "rule"])
            for rname, cnt in df_ext["rule"].value_counts().items():
                rule_counts[rname] = rule_counts.get(rname, 0) + int(cnt)
            total_issues += len(df_ext)

    log.info("validate_m2 done funds=%d total_issues=%d by_rule=%s", len(target_codes), total_issues, rule_counts)
    return {
        "funds": len(target_codes),
        "market_ref_date": str(market_ref_date) if market_ref_date else None,
        "total_issues": total_issues,
        "by_rule": rule_counts,
    }
