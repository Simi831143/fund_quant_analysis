"""Milestone 5 deterministic versioned fund metrics batch engine (`docs/metrics.md`).

Database PIT loaders, streaming batch orchestrator, peer-group ranking & snapshot pruning.
All pure single-fund mathematical formulas live in `fund_quant.calc.metrics_math` and are
re-exported here for 100% backward compatibility.
"""
from __future__ import annotations

import logging
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Iterable

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..db import get_engine
from ..domain import (
    DEFAULT_CALC_VERSION,
    DEFAULT_NAV_ADJ_VERSION,
    KNOWN_AMORTIZED_CODES,
    MONEY_FUND_TYPES,
    QUARTER_END_MMDD,
    SUB_YEAR_WINDOWS,
    WINDOWS,
    YEAR_PLUS_WINDOWS,
    is_etf_feeder_name,
    is_money_like_fund,
)
from ..models import FundMetrics, FundYearlyReturn
from ..persistence import upsert
from .metrics_math import (
    BENCHMARK_NAMES,
    CAL_DAYS_PER_YEAR,
    DEFAULT_MAX_STALE_DAYS,
    DEFAULT_MAX_START_LAG_1M,
    DEFAULT_MAX_START_LAG_1W,
    DEFAULT_MIN_BMK_OBS,
    DEFAULT_MIN_WIN_MONTHS,
    MIN_ANNUALIZE_DAYS_NAMED_1Y,
    MONEY_7D_MAX_ABS_STEP,
    MONEY_7D_MAX_GAP_DAYS,
    MONEY_7D_MIN_GAP_DAYS,
    MONEY_DAYS_PER_YEAR,
    NET_ASSET_MERGE_EQ_TOL,
    SQRT_252,
    TRADING_DAYS_PER_YEAR,
    MetricsConfig,
    _NULL_NAV_FIELDS,
    _build_base_metric_row,
    _is_annualize_eligible,
    _r,
    _safe_div,
    align_rf_forward_fill,
    assign_reference_benchmark,
    build_unreliable_descriptive_rows,
    compute_drawdown_stats,
    compute_fund_windows,
    compute_money_7d_series,
    compute_monthly_win_rate,
    compute_nav_window_metrics,
    compute_yearly_returns_for_fund,
    is_delisted_as_of,
    make_peer_group,
    max_start_lag_days,
    merge_money_7d_series,
    resolve_merged_net_asset,
    subtract_months,
    window_target_start,
)

log = logging.getLogger(__name__)

__all__ = [
    "BENCHMARK_NAMES",
    "CAL_DAYS_PER_YEAR",
    "DEFAULT_CALC_VERSION",
    "DEFAULT_MAX_STALE_DAYS",
    "DEFAULT_MAX_START_LAG_1M",
    "DEFAULT_MAX_START_LAG_1W",
    "DEFAULT_MIN_BMK_OBS",
    "DEFAULT_MIN_WIN_MONTHS",
    "DEFAULT_NAV_ADJ_VERSION",
    "KNOWN_AMORTIZED_CODES",
    "MIN_ANNUALIZE_DAYS_NAMED_1Y",
    "MONEY_7D_MAX_ABS_STEP",
    "MONEY_7D_MAX_GAP_DAYS",
    "MONEY_7D_MIN_GAP_DAYS",
    "MONEY_DAYS_PER_YEAR",
    "MONEY_FUND_TYPES",
    "NET_ASSET_MERGE_EQ_TOL",
    "QUARTER_END_MMDD",
    "SQRT_252",
    "SUB_YEAR_WINDOWS",
    "TRADING_DAYS_PER_YEAR",
    "WINDOWS",
    "YEAR_PLUS_WINDOWS",
    "MetricsConfig",
    "_NULL_NAV_FIELDS",
    "_build_base_metric_row",
    "_is_annualize_eligible",
    "_r",
    "_safe_div",
    "align_rf_forward_fill",
    "assign_reference_benchmark",
    "build_unreliable_descriptive_rows",
    "calculate_m5_metrics_all",
    "compute_drawdown_stats",
    "compute_fund_windows",
    "compute_money_7d_series",
    "compute_monthly_win_rate",
    "compute_nav_window_metrics",
    "compute_yearly_returns_for_fund",
    "is_delisted_as_of",
    "is_etf_feeder_name",
    "is_money_like_fund",
    "make_peer_group",
    "max_start_lag_days",
    "merge_money_7d_series",
    "prune_metrics_snapshots",
    "resolve_merged_net_asset",
    "subtract_months",
    "update_peer_rankings",
    "window_target_start",
]


def prune_metrics_snapshots(
    engine: Engine | None = None,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    keep_recent: int = 5,
    keep_month_ends: bool = True,
    extra_drop_dates: Iterable[date] = (),
) -> dict:
    """Keep `keep_recent` latest snapshots + historical month-ends; delete redundant older dates.

    Prevents unbounded `fund_metrics` disk growth (~370 MB/snapshot) while preserving recent
    daily snapshots and full monthly PIT history.
    """
    eng = engine or get_engine()
    keep_n = max(1, int(keep_recent))
    drop_explicit = set(extra_drop_dates)

    with eng.connect() as c:
        all_dates = [
            r[0]
            for r in c.execute(
                text("""
                    SELECT DISTINCT end_date
                    FROM fund_metrics
                    WHERE calc_version = :ver
                    ORDER BY end_date DESC
                """),
                {"ver": calc_version},
            ).fetchall()
        ]
    if not all_dates:
        return {"kept": [], "deleted": [], "rows_deleted": 0}

    eligible = [d for d in all_dates if d not in drop_explicit]
    keep_set: set[date] = set(eligible[:keep_n])
    if keep_month_ends and eligible:
        by_ym: dict[tuple[int, int], date] = {}
        for d in eligible:
            ym = (d.year, d.month)
            if ym not in by_ym or d > by_ym[ym]:
                by_ym[ym] = d
        keep_set.update(by_ym.values())

    to_delete = sorted(d for d in all_dates if d not in keep_set)
    rows_deleted = 0
    if to_delete:
        with eng.begin() as c:
            res = c.execute(
                text("""
                    DELETE FROM fund_metrics
                    WHERE calc_version = :ver AND end_date = ANY(:dts)
                """),
                {"ver": calc_version, "dts": to_delete},
            )
            rows_deleted = int(res.rowcount or 0)
        log.info(
            "prune_metrics_snapshots(ver=%s): kept=%s deleted=%s rows_deleted=%d",
            calc_version,
            [d.isoformat() for d in sorted(keep_set, reverse=True)],
            [d.isoformat() for d in to_delete],
            rows_deleted,
        )
    return {
        "kept": [d.isoformat() for d in sorted(keep_set, reverse=True)],
        "deleted": [d.isoformat() for d in to_delete],
        "rows_deleted": rows_deleted,
    }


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


def _load_pit_fees_and_managers(
    eng: Engine,
    end_date: date,
    fund_rows: list[tuple],
) -> dict[str, dict]:
    """Load fee and manager fields known by the end of the snapshot date.

    `fund_rows` rows contain:
      `(ts_code, name, fund_type, invest_type, status, found_date, m_fee, c_fee, main_code, delist_date, due_date)`.
    """
    desc_map: dict[str, dict] = {}
    delisted_set: set[str] = set()
    for tc, _nm, _ft, _it, st, _fd, _m_fee, _c_fee, _mc, dlist_d, due_d in fund_rows:
        desc_map[tc] = _empty_desc()
        if is_delisted_as_of(st, dlist_d, due_d, end_date):
            delisted_set.add(tc)

    with eng.connect() as c:
        # 1. Published scalar operating fees (fallback for null m_fee/c_fee + sales service fee)
        ak_fees: dict[str, dict[str, float]] = defaultdict(dict)
        for tc, ft, rate in c.execute(text("""
            SELECT DISTINCT ON (ts_code, fee_type) ts_code, fee_type, rate::float8
            FROM fund_fee_schedule
            WHERE source IN ('akshare', 'issuer')
              AND fee_type IN ('管理费', '托管费', '销售服务费')
              AND rate IS NOT NULL
              AND fetched_at < ((CAST(:ed AS date) + 1)::timestamp AT TIME ZONE 'Asia/Shanghai')
            ORDER BY ts_code, fee_type, fetched_at DESC
        """), {"ed": end_date}).fetchall():
            ak_fees[tc][ft] = float(rate)

        # The current fund master can contain fee revisions newer than a historical snapshot.
        history_fees = {
            tc: (mf, cf)
            for tc, mf, cf in c.execute(text("""
                WITH cutoff AS (
                    SELECT ((CAST(:ed AS date) + 1)::timestamp AT TIME ZONE 'Asia/Shanghai') AS ts
                ), known_versions AS (
                    SELECT ts_code, m_fee, c_fee, valid_from AS observed_at
                    FROM fund_history, cutoff
                    WHERE ts_code = ANY(:codes) AND valid_from < cutoff.ts
                    UNION ALL
                    SELECT ts_code, m_fee, c_fee, fetched_at AS observed_at
                    FROM fund, cutoff
                    WHERE ts_code = ANY(:codes) AND fetched_at < cutoff.ts
                )
                SELECT DISTINCT ON (ts_code) ts_code, m_fee::float8, c_fee::float8
                FROM known_versions
                ORDER BY ts_code, observed_at DESC
            """), {"codes": list(desc_map), "ed": end_date})
        }
        for tc, d in desc_map.items():
            mf, cf = history_fees.get(tc, (None, None))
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
            WHERE (ann_date <= :ed OR (
                ann_date IS NULL AND source = 'eastmoney'
                AND fetched_at < ((CAST(:ed AS date) + 1)::timestamp AT TIME ZONE 'Asia/Shanghai')
            ))
              AND (begin_date IS NULL OR begin_date <= :ed)
              AND (end_date IS NULL OR end_date >= :ed)
            GROUP BY ts_code
        """), {"ed": end_date}).fetchall()
        for tc, cnt, eb, hnb in mgr_rows:
            if tc in desc_map and tc not in delisted_set:
                desc_map[tc]["mgr_count"] = int(cnt)
                desc_map[tc]["mgr_has_null_begin"] = bool(hnb)
                if eb is not None:
                    desc_map[tc]["mgr_tenure_years"] = _r((end_date - eb).days / CAL_DAYS_PER_YEAR, 4)

    return desc_map


def _load_pit_descriptive_base(
    eng: Engine,
    end_date: date,
    fund_rows: list[tuple],
) -> tuple[dict[str, dict], dict[tuple[str, date], float]]:
    """Load fee rates, manager tenure and unified whole-fund scale."""
    desc_map = _load_pit_fees_and_managers(eng, end_date, fund_rows)
    target_group = {r[0]: (r[8] or r[0]) for r in fund_rows}

    with eng.connect() as c:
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
              AND end_date <= :ed AND COALESCE(ann_date, ann_date_est) <= :ed
            ORDER BY end_date, ts_code
        """), {"ed": end_date}).fetchall()

    grp_vals: dict[tuple[str, date], list[float]] = defaultdict(list)
    own_last_date: dict[str, date] = {}
    own_last_q_date: dict[str, date] = {}
    q_md = QUARTER_END_MMDD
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

    A market-wide run scans all top-ten holdings. A scoped run keeps the fund filter.
    Computes `sum(top10 mkv * unit_mult) / merged_net_asset` (`tushare`=1, `akshare`=10000),
    validating `0 <= ratio <= 1.00`, and suppressing Tushare ETF feeder funds (`%联接%`) where
    Tushare copies the master ETF's stock `mkv` onto the smaller feeder fund.
    """
    if codes is not None and not codes:
        return

    best: dict[str, tuple[tuple[date, int, date], str, float | None, float | None]] = {}
    min_d = date(1900, 1, 1)

    if codes is not None:
        sql = text("""
            SELECT u.ts_code, rep.end_date, rep.ann_date, rep.source,
                   a.top10_mkv, a.sum_ratio
            FROM unnest(CAST(:codes AS text[])) AS u(ts_code)
            CROSS JOIN LATERAL (
                SELECT h.end_date, h.ann_date, h.source
                FROM fund_stock_holding h
                WHERE h.ts_code = u.ts_code AND h.is_top10 = true
                  AND h.end_date <= :ed AND COALESCE(h.ann_date, h.ann_date_est) <= :ed
                ORDER BY h.end_date DESC, (h.source = 'tushare') DESC, h.ann_date DESC NULLS LAST
                LIMIT 1
            ) rep
            CROSS JOIN LATERAL (
                SELECT sum(h.mkv)::float8 AS top10_mkv, sum(h.stk_mkv_ratio)::float8 AS sum_ratio
                FROM fund_stock_holding h
                WHERE h.ts_code = u.ts_code AND h.end_date = rep.end_date AND h.is_top10 = true
                  AND h.source = rep.source AND h.ann_date IS NOT DISTINCT FROM rep.ann_date
                  AND COALESCE(h.ann_date, h.ann_date_est) <= :ed
            ) a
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
              AND end_date <= :ed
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

        # Preserve PIT descriptive-only rows (`is_complete=False`, all return/risk NULL) for
        # `adj_unreliable` funds that have raw `fund_nav` rows <= end_date (e.g. 510880.SH, 100032.OF).
        missing_adj = [tc for tc in batch if tc not in grp_o]
        raw_last_map: dict[str, date] = {}
        if missing_adj:
            with eng.connect() as c:
                for tc, max_raw_d in c.execute(text("""
                    SELECT u.ts_code, n.nav_date
                    FROM unnest(CAST(:codes AS text[])) AS u(ts_code)
                    CROSS JOIN LATERAL (
                        SELECT nav_date
                        FROM fund_nav
                        WHERE ts_code = u.ts_code
                          AND nav_date <= :ed
                          AND unit_nav IS NOT NULL AND unit_nav > 0
                        ORDER BY nav_date DESC
                        LIMIT 1
                    ) n
                """), {"codes": missing_adj, "ed": end_date}).fetchall():
                    if max_raw_d is not None:
                        raw_last_map[tc] = max_raw_d

        for tc in batch:
            ol = grp_o.get(tc)
            _, nm, ft, it, _st, fd, _, _, _, _, _ = meta_by_code[tc]
            if not ol:
                last_raw_d = raw_last_map.get(tc)
                if last_raw_d is not None:
                    metrics_buf.extend(build_unreliable_descriptive_rows(
                        tc,
                        end_date=end_date,
                        last_raw_nav_date=last_raw_d,
                        fund_type=ft,
                        invest_type=it,
                        name=nm,
                        desc=desc_map[tc],
                        cfg=cfg,
                        params_dict=params_dict,
                    ))
                    nav_funds_written += 1
                continue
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

    # 2. Money-market / amortized-cost funds: official `fund_money_yield` (AkShare) merged with `fund_nav.adj_nav_src`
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
            yrows = c.execute(text("""
                SELECT ts_code, yield_date, yield_7d_pct::float8
                FROM fund_money_yield
                WHERE ts_code = ANY(:codes)
                  AND yield_date <= :ed
                  AND yield_7d_pct IS NOT NULL
                ORDER BY ts_code, yield_date
            """), {"codes": batch, "ed": end_date}).fetchall()

        grp_o = defaultdict(list)
        grp_v = defaultdict(list)
        for tc, nd, av in qrows:
            grp_o[tc].append(nd.toordinal())
            grp_v[tc].append(float(av))

        off_o_map: dict[str, list[int]] = defaultdict(list)
        off_v_map: dict[str, list[float]] = defaultdict(list)
        for tc, yd, ypct in yrows:
            off_o_map[tc].append(yd.toordinal())
            off_v_map[tc].append(float(ypct) / 100.0)

        for tc in batch:
            ol = grp_o.get(tc)
            oyl = off_o_map.get(tc)
            if not ol and not oyl:
                continue
            _, nm, ft, it, _st, fd, _, _, _, _, _ = meta_by_code[tc]
            oa = np.asarray(ol, dtype=np.int64) if ol else np.empty(0, dtype=np.int64)
            va = np.asarray(grp_v[tc], dtype=np.float64) if ol else np.empty(0, dtype=np.float64)
            off_oa = np.asarray(oyl, dtype=np.int64) if oyl else None
            off_va = np.asarray(off_v_map[tc], dtype=np.float64) if oyl else None
            mrows = compute_fund_windows(
                tc, oa, va,
                end_date=end_date, found_date=fd, fund_type=ft, invest_type=it, name=nm,
                is_money=True, rf_ords=rf_ords, rf_rates_pct=rf_rates, bmk_map=bmk_map,
                desc=desc_map[tc], cfg=cfg, params_dict=params_dict,
                official_y_ords=off_oa, official_y_vals=off_va,
            )
            if mrows:
                money_funds_written += 1
                metrics_buf.extend(mrows)
            if compute_yearly:
                yearly_buf.extend(compute_yearly_returns_for_fund(
                    tc, oa, va, is_money=True, peer_group=make_peer_group(ft, it),
                    as_of_date=end_date, cfg=cfg,
                    official_y_ords=off_oa, official_y_vals=off_va,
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
