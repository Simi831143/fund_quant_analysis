"""Hardened Milestone 2 Round-3 fix (`M2-fix3`) recalculation, validation & reporting script.

Strictly honors M2-fix3 §0 & §5 requirements:
- NEVER modifies `fund_nav` (raw NAV immutable) or `fund_nav_adj (calc_version='v1')`.
- NEVER calls Tushare / AkShare or creates M3 tables (`fund_code_lineage`).
- Per-fund atomic transactions: DELETE old issues + upsert v2 `fund_nav_adj` + upsert new issues
  execute inside ONE transaction per fund (100% idempotent on crash/retry).
- Global rules (`pre_inception_nav`, `nav_code_not_in_fund`, `split_ratio_missing`) execute
  DELETE + rewrite inside ONE single transaction.
- Hard pre/post invariant checks on `fund_nav` (`count`, `sum(unit_nav)`, `sum(accum_nav)`,
  `max(fetched_at)`) and `fund_nav_adj(v1)` (`count`, `sum(adj_nav)`) — exits non-zero on ANY mismatch.
- Persists complete diff report to `logs/m2_fix3_diff_<YYYYMMDD>.json` plus CSV exports for long lists.
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import logging
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import select, text

from fund_quant.calc.nav_adj import (
    AMORTIZED_COST_FUND_TYPES,
    CALC_VERSION_V2,
    LEVEL_SHIFT_THR_BOND,
    LEVEL_SHIFT_THR_EQUITY,
    LEVEL_SHIFT_THR_REITS,
    MARKET_CROWD_MIN,
    build_market_crowd_index,
    compute_fund_nav_adj_v2,
    is_structured_subshare,
)
from fund_quant.calc.validate_m2 import (
    _get_market_ref_date,
    _is_periodic_or_closed,
    _is_qdii,
    check_missing_split_ratios,
    check_orphan_nav_codes,
    check_pre_inception_nav,
    validate_single_fund,
)
from fund_quant.collect.upsert import upsert
from fund_quant.db import get_engine
from fund_quant.models import (
    DataQualityIssue,
    Fund,
    FundDividend,
    FundNav,
    FundNavAdj,
    FundSplit,
    TradeCalendar,
)

RUN_TAG = datetime.now().strftime("%Y%m%d")
LOG_PATH = Path(f"logs/m2_fix3_recalc_{RUN_TAG}.log")
DIFF_PATH = Path(f"logs/m2_fix3_diff_{RUN_TAG}.json")
V2_MINUS_V1_CSV = Path(f"logs/m2_fix3_v2_minus_v1_{RUN_TAG}.csv")
EQ_15_25_CSV = Path(f"logs/m2_fix3_equity_15to25_crowd_lt30_gap_le10_{RUN_TAG}.csv")
EXEMPT_CSV = Path(f"logs/m2_fix3_market_move_exempt_{RUN_TAG}.csv")


def _setup_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger("run_m2_fix3_recalc")


def _capture_invariants(eng, log: logging.Logger, label: str) -> dict:
    """Capture strict invariants on raw `fund_nav` and immutable `fund_nav_adj(v1)`."""
    t0 = time.time()
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        nav_row = c.execute(text("""
            SELECT count(*),
                   sum(unit_nav)::text,
                   sum(accum_nav)::text,
                   max(fetched_at)::text
            FROM fund_nav
        """)).fetchone()
        v1_row = c.execute(text("""
            SELECT count(*),
                   sum(adj_nav)::text
            FROM fund_nav_adj
            WHERE calc_version = 'v1'
        """)).fetchone()
    inv = {
        "fund_nav_count": int(nav_row[0]),
        "fund_nav_sum_unit_nav": nav_row[1],
        "fund_nav_sum_accum_nav": nav_row[2],
        "fund_nav_max_fetched_at": nav_row[3],
        "v1_count": int(v1_row[0]),
        "v1_sum_adj_nav": v1_row[1],
    }
    log.info("Invariants [%s] captured in %.1fs: %s", label, time.time() - t0, inv)
    return inv


def _dq_snapshot(eng) -> dict[str, dict[str, int]]:
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT rule, count(*) issues, count(DISTINCT ts_code) funds
            FROM data_quality_issue
            GROUP BY rule ORDER BY rule
        """)).fetchall()
    return {r[0]: {"issues": int(r[1]), "funds": int(r[2])} for r in rows}


def _unrel_map(eng) -> dict[str, str]:
    with eng.connect() as c:
        rows = c.execute(text(
            "SELECT ts_code, detail FROM data_quality_issue WHERE rule = 'adj_unreliable'"
        )).fetchall()
    return {r[0]: (r[1] or "") for r in rows}


def _pre_inception_nonnull_by_cat(eng) -> dict[str, dict[str, int]]:
    """Measure reliable & all non-null pre-inception v2 adj_nav counts grouped by Q4 category."""
    with eng.connect() as c:
        pre_rows = c.execute(text("""
            SELECT d.ts_code, d.detail, f.found_date,
                   EXISTS (
                       SELECT 1 FROM data_quality_issue u
                       WHERE u.ts_code = d.ts_code AND u.rule = 'adj_unreliable'
                   ) AS is_unrel
            FROM data_quality_issue d
            JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'pre_inception_nav'
        """)).fetchall()
        cat_by_code = {}
        sub_by_code = {}
        unrel_by_code = {}
        all_pre_codes = []
        for tc, det, _fd, is_u in pre_rows:
            parts = dict(kv.split("=", 1) for kv in (det or "").split() if "=" in kv)
            cat_by_code[tc] = parts.get("category", "unknown")
            sub_by_code[tc] = parts.get("sub", "unknown")
            unrel_by_code[tc] = bool(is_u)
            all_pre_codes.append(tc)

        stats: dict[str, dict[str, int]] = defaultdict(
            lambda: {
                "total_funds": 0, "total_pre_rows": 0,
                "nonnull_funds": 0, "nonnull_pre_rows": 0,
                "reliable_nonnull_funds": 0, "reliable_nonnull_pre_rows": 0,
            }
        )
        for i in range(0, len(all_pre_codes), 200):
            b = all_pre_codes[i:i + 200]
            rows = c.execute(text("""
                SELECT a.ts_code,
                       count(*) AS total_pre,
                       count(*) FILTER (WHERE a.adj_nav IS NOT NULL) AS nonnull_pre
                FROM fund_nav_adj a
                JOIN fund f ON f.ts_code = a.ts_code
                WHERE a.ts_code = ANY(:b) AND a.calc_version = :ver
                  AND a.nav_date < f.found_date
                GROUP BY a.ts_code
            """), {"b": b, "ver": CALC_VERSION_V2}).fetchall()
            for tc, tot_p, nn_p in rows:
                cat = cat_by_code[tc]
                s = stats[cat]
                s["total_funds"] += 1
                s["total_pre_rows"] += int(tot_p)
                if nn_p > 0:
                    s["nonnull_funds"] += 1
                    s["nonnull_pre_rows"] += int(nn_p)
                    if not unrel_by_code[tc]:
                        s["reliable_nonnull_funds"] += 1
                        s["reliable_nonnull_pre_rows"] += int(nn_p)
    return dict(stats)


def _find_placeholder_candidates(eng, log: logging.Logger) -> set[str]:
    """Scan all non-money funds whose first (or post-Q4 first) row has unit_nav = 1.0000
    and next row has gap > 30d or |raw_ret| > Q3 threshold."""
    t0 = time.time()
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        rows = c.execute(text("""
            WITH ranked AS (
                SELECT n.ts_code, n.nav_date, n.unit_nav::double precision AS u,
                       ROW_NUMBER() OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS rn
                FROM fund_nav n
                LEFT JOIN fund f ON f.ts_code = n.ts_code
                WHERE n.unit_nav IS NOT NULL AND n.unit_nav > 0
                  AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
            ), r12 AS (
                SELECT r1.ts_code, r1.nav_date AS d0, r1.u AS u0, r2.nav_date AS d1, r2.u AS u1
                FROM ranked r1
                JOIN ranked r2 ON r2.ts_code = r1.ts_code AND r2.rn = 2
                WHERE r1.rn = 1 AND ABS(r1.u - 1.0) < 1e-6
            )
            SELECT r.ts_code
            FROM r12 r
            LEFT JOIN fund f ON f.ts_code = r.ts_code
            WHERE (r.d1 - r.d0) > 30
               OR ABS(r.u1 / r.u0 - 1.0) > (
                   CASE WHEN f.fund_type = '债券型' THEN :thr_bond
                        WHEN f.fund_type = 'REITs' THEN :thr_reits
                        ELSE :thr_eq END
               )
        """), {
            "thr_bond": LEVEL_SHIFT_THR_BOND,
            "thr_reits": LEVEL_SHIFT_THR_REITS,
            "thr_eq": LEVEL_SHIFT_THR_EQUITY,
        }).fetchall()
    out = {r[0] for r in rows}
    log.info("Found %d raw first-row 1.0 placeholder candidates in %.1fs", len(out), time.time() - t0)
    return out


def _collect_section4_reports(eng, crowd_index, sse_open_dates, sse_index, log: logging.Logger) -> dict:
    """Generate M2-fix3 §4.1 (non-money const 1.0) & §4.2 (reliable equity 15%-25% moves) reports."""
    t0 = time.time()
    # §4.1: Non-money funds with >= 20 rows and constant unit_nav = 1.0
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        const1_rows = c.execute(text("""
            SELECT n.ts_code, f.name, f.fund_type, f.status, f.found_date, f.delist_date,
                   count(*) cnt, min(n.nav_date) min_d, max(n.nav_date) max_d
            FROM fund_nav n
            JOIN fund f ON f.ts_code = n.ts_code
            WHERE COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
            GROUP BY n.ts_code, f.name, f.fund_type, f.status, f.found_date, f.delist_date
            HAVING count(*) >= 20 AND min(n.unit_nav) = 1.0 AND max(n.unit_nav) = 1.0
            ORDER BY f.fund_type, n.ts_code
        """)).fetchall()

        const1_report = []
        for r in const1_rows:
            tc, nm, ft, st, fd, dd, cnt, mn, mx = r
            base = (nm or "").rsplit("-", 1)[0] if "-" in (nm or "") else (nm or "")[:-1]
            sibs = c.execute(text("""
                SELECT f.ts_code, f.name, f.status,
                       (SELECT count(*) FROM fund_nav n WHERE n.ts_code = f.ts_code) cnt,
                       (SELECT min(unit_nav) FROM fund_nav n WHERE n.ts_code = f.ts_code) min_u,
                       (SELECT max(unit_nav) FROM fund_nav n WHERE n.ts_code = f.ts_code) max_u
                FROM fund f
                WHERE f.name LIKE :pat AND f.ts_code <> :tc
                ORDER BY f.ts_code LIMIT 5
            """), {"pat": base + "%", "tc": tc}).fetchall()
            sib_list = [
                {
                    "ts_code": s[0], "name": s[1], "status": s[2], "rows": int(s[3] or 0),
                    "min_u": float(s[4]) if s[4] is not None else None,
                    "max_u": float(s[5]) if s[5] is not None else None,
                }
                for s in sibs
            ]
            has_normal_sib = any(
                s["min_u"] is not None and s["max_u"] is not None and (s["max_u"] - s["min_u"]) > 0.005
                for s in sib_list
            )
            const1_report.append({
                "ts_code": tc, "name": nm, "fund_type": ft, "status": st,
                "found_date": str(fd) if fd else None, "delist_date": str(dd) if dd else None,
                "rows": int(cnt), "span": f"{mn}..{mx}",
                "has_normal_sibling": has_normal_sib,
                "siblings": sib_list,
            })

        # §4.2: Reliable equity/mixed/other/NULL funds with 15% <= |adj_nav daily ret| <= 25%
        eq_rows = c.execute(text("""
            WITH unrel AS (
                SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'
            ), s AS (
                SELECT a.ts_code, a.nav_date, a.adj_nav::double precision AS a_curr,
                       LAG(a.nav_date) OVER (PARTITION BY a.ts_code ORDER BY a.nav_date) AS d_prev,
                       LAG(a.adj_nav::double precision) OVER (PARTITION BY a.ts_code ORDER BY a.nav_date) AS a_prev
                FROM fund_nav_adj a
                LEFT JOIN fund f ON f.ts_code = a.ts_code
                WHERE a.calc_version = :ver
                  AND a.adj_nav IS NOT NULL AND a.adj_nav > 0
                  AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型', '债券型', 'REITs')
                  AND NOT EXISTS (SELECT 1 FROM unrel u WHERE u.ts_code = a.ts_code)
            )
            SELECT s.ts_code, f.name, f.fund_type, f.invest_type, f.type AS sub_type,
                   f.benchmark, s.d_prev, s.nav_date, s.a_prev, s.a_curr,
                   s.a_curr / s.a_prev - 1.0 AS ret,
                   (s.nav_date - s.d_prev) AS gap_days
            FROM s
            LEFT JOIN fund f ON f.ts_code = s.ts_code
            WHERE s.a_prev IS NOT NULL
              AND ABS(s.a_curr / s.a_prev - 1.0) >= 0.15
              AND ABS(s.a_curr / s.a_prev - 1.0) <= 0.25
            ORDER BY s.nav_date DESC, ABS(s.a_curr / s.a_prev - 1.0) DESC
        """), {"ver": CALC_VERSION_V2}).fetchall()

        # Fetch nav_dates & raw unit_nav returns ONLY for distinct codes in eq_rows to classify periodic & self_raw_r
        eq_codes = sorted({r[0] for r in eq_rows})
        nav_dates_by_code: dict[str, list[date]] = defaultdict(list)
        raw_r_by_cd: dict[tuple[str, date], float] = {}
        for i in range(0, len(eq_codes), 200):
            b = eq_codes[i:i + 200]
            prev_by_c: dict[str, float] = {}
            for tc, nd, un in c.execute(text("""
                SELECT ts_code, nav_date, unit_nav::double precision
                FROM fund_nav WHERE ts_code = ANY(:b) AND unit_nav > 0
                ORDER BY ts_code, nav_date
            """), {"b": b}):
                nav_dates_by_code[tc].append(nd)
                if tc in prev_by_c:
                    raw_r_by_cd[(tc, nd)] = un / prev_by_c[tc] - 1.0
                prev_by_c[tc] = un

    is_periodic_by_code: dict[str, bool] = {}
    eq_meta_seen: dict[str, dict] = {}
    for r in eq_rows:
        tc = r[0]
        if tc not in eq_meta_seen:
            m = {"name": r[1], "fund_type": r[2], "invest_type": r[3], "sub_type": r[4], "benchmark": r[5]}
            eq_meta_seen[tc] = m
            is_periodic_by_code[tc] = _is_periodic_or_closed(m, nav_dates_by_code[tc], sse_index)

    grouped_42: dict[str, int] = Counter()
    lt30_le10_details: list[dict] = []
    for r in eq_rows:
        tc, nm, ft, inv, sub_t, bench, d_prev, d_curr, a_prev, a_curr, ret, gap_d = r
        m = eq_meta_seen[tc]
        qdii = _is_qdii(m)
        periodic = is_periodic_by_code[tc]
        cc = crowd_index.crowd(d_curr, float(ret), self_raw_r=raw_r_by_cd.get((tc, d_curr)), self_in_sample=True)
        c_grp = "crowd>=30" if cc >= MARKET_CROWD_MIN else "crowd<30"
        g_grp = "gap<=10d" if gap_d <= 10 else "gap>10d"
        q_grp = "QDII" if qdii else "non-QDII"
        p_grp = "periodic" if periodic else "daily"
        grouped_42[f"{c_grp}|{g_grp}|{q_grp}|{p_grp}"] += 1
        if cc < MARKET_CROWD_MIN and gap_d <= 10:
            lt30_le10_details.append({
                "ts_code": tc, "name": nm, "fund_type": ft,
                "d_prev": str(d_prev), "nav_date": str(d_curr), "gap_days": int(gap_d),
                "a_prev": round(float(a_prev), 6), "a_curr": round(float(a_curr), 6),
                "ret": round(float(ret), 6), "crowd": int(cc),
                "is_qdii": qdii, "is_periodic": periodic,
            })

    lt30_le10_details.sort(key=lambda x: (-abs(x["ret"]), x["nav_date"], x["ts_code"]))
    with EQ_15_25_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "ts_code", "name", "fund_type", "d_prev", "nav_date", "gap_days",
                "a_prev", "a_curr", "ret", "crowd", "is_qdii", "is_periodic",
            ],
        )
        w.writeheader()
        w.writerows(lt30_le10_details)

    log.info(
        "Section 4 reports done in %.1fs: §4.1=%d const1 funds, §4.2=%d rows (crowd<30 & gap<=10d: %d)",
        time.time() - t0, len(const1_report), len(eq_rows), len(lt30_le10_details),
    )
    return {
        "sec4_1_const1_non_money": const1_report,
        "sec4_2_equity_15to25": {
            "total_rows": len(eq_rows),
            "distinct_funds": len(eq_codes),
            "grouped_counts": dict(sorted(grouped_42.items())),
            "crowd_lt30_gap_le10_total": len(lt30_le10_details),
            "crowd_lt30_gap_le10_top50": lt30_le10_details[:50],
            "csv_path": str(EQ_15_25_CSV),
        },
    }


def _collect_v2_minus_v1(eng, log: logging.Logger) -> list[dict]:
    """Explain the exact 84 rows present in v2 but absent from immutable v1."""
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        diff_codes = [r[0] for r in c.execute(text("""
            SELECT ts_code FROM fund_nav_adj
            GROUP BY ts_code
            HAVING count(*) FILTER (WHERE calc_version = 'v2') <> count(*) FILTER (WHERE calc_version = 'v1')
            ORDER BY ts_code
        """))]
        if not diff_codes:
            return []
        rows = c.execute(text("""
            SELECT a2.ts_code, a2.nav_date, n.unit_nav, n.fetched_at, f.name, f.fund_type
            FROM fund_nav_adj a2
            LEFT JOIN fund_nav_adj a1
              ON a1.ts_code = a2.ts_code AND a1.nav_date = a2.nav_date AND a1.calc_version = 'v1'
            LEFT JOIN fund_nav n
              ON n.ts_code = a2.ts_code AND n.nav_date = a2.nav_date
            LEFT JOIN fund f ON f.ts_code = a2.ts_code
            WHERE a2.ts_code = ANY(:codes) AND a2.calc_version = 'v2' AND a1.ts_code IS NULL
            ORDER BY a2.ts_code, a2.nav_date
        """), {"codes": diff_codes}).fetchall()
    out = [
        {
            "ts_code": r[0], "nav_date": str(r[1]),
            "unit_nav": float(r[2]) if r[2] is not None else None,
            "fetched_at": str(r[3]), "in_fund_table": r[4] is not None,
            "name": r[4], "fund_type": r[5],
        }
        for r in rows
    ]
    with V2_MINUS_V1_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["ts_code", "nav_date", "unit_nav", "fetched_at", "in_fund_table", "name", "fund_type"]
        )
        w.writeheader()
        w.writerows(out)
    log.info("v2 - v1 rows exported: %d rows across %d codes -> %s", len(out), len(diff_codes), V2_MINUS_V1_CSV)
    return out


def _reconstruct_fix2_unrel(eng, cand_codes: list[str], fund_meta_map: dict[str, dict], log: logging.Logger) -> dict[str, str]:
    """Reconstruct exact fix2 `adj_unreliable` set (without crowd exemption, Q4 truncation, or placeholder)
    for `--resume-from-global` after Step 4 already committed all per-fund transactions.
    """
    from decimal import Decimal
    from fund_quant.calc.nav_adj import (
        DIV_ACCUM_ABS_TOL,
        DIV_ACCUM_REL_TOL,
        SELF_JUMP_CALC_THR,
        SELF_JUMP_SRC_THR,
        _anchor_dividends,
        _compute_factor_series,
        _to_dec,
        deduplicate_dividends,
        detect_nav_spikes,
        level_shift_threshold,
        resolve_split_events,
    )

    unrel_map: dict[str, str] = {}
    for i in range(0, len(cand_codes), 200):
        batch = cand_codes[i:i + 200]
        with eng.connect() as c:
            nav_all = pd.read_sql(
                select(FundNav.ts_code, FundNav.nav_date, FundNav.unit_nav, FundNav.accum_nav, FundNav.adj_nav_src)
                .where(FundNav.ts_code.in_(batch)).order_by(FundNav.ts_code, FundNav.nav_date), c
            )
            div_all = pd.read_sql(
                select(FundDividend.ts_code, FundDividend.ann_date, FundDividend.imp_anndate,
                       FundDividend.base_date, FundDividend.record_date, FundDividend.ex_date,
                       FundDividend.net_ex_date, FundDividend.div_cash, FundDividend.div_proc)
                .where(FundDividend.ts_code.in_(batch)), c
            )
            spl_all = pd.read_sql(
                select(FundSplit.ts_code, FundSplit.split_date, FundSplit.split_ratio, FundSplit.raw_ratio)
                .where(FundSplit.ts_code.in_(batch)), c
            )
        div_g = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
        spl_g = {k: g for k, g in spl_all.groupby("ts_code", sort=False)} if not spl_all.empty else {}
        for tc, ng in nav_all.groupby("ts_code", sort=False):
            m = fund_meta_map.get(tc)
            ft = m["fund_type"] if m else None
            fn = m["name"] if m else None
            if ft in AMORTIZED_COST_FUND_TYPES:
                continue
            ng_s = ng.sort_values("nav_date").drop_duplicates("nav_date", keep="last")
            ndates = ng_s["nav_date"].tolist()
            unavs = [_to_dec(v) for v in ng_s["unit_nav"].tolist()]
            anavs = [_to_dec(v) for v in ng_s["accum_nav"].tolist()]
            snavs = [_to_dec(v) for v in ng_s["adj_nav_src"].tolist()]
            reasons = []
            if is_structured_subshare(tc, fn):
                reasons.append(f"structured_fund_subshare({fn})")
            sp_iss, _, sp_d, sp_rec = detect_nav_spikes(ndates, unavs, ts_code=tc)
            for d in sorted(sp_d):
                reasons.append(f"nav_spike@{d}")
            dedup = deduplicate_dividends(div_g.get(tc))
            d_idx = _anchor_dividends(ndates, dedup)
            s_idx, _, s_unrel, _, _ = resolve_split_events(ndates, unavs, anavs, d_idx, spl_g.get(tc), ts_code=tc, fund_type=ft)
            reasons.extend(s_unrel)
            if d_idx:
                cs = 1.0
                for idx in range(len(ndates)):
                    if idx in s_idx:
                        for sr in s_idx[idx]:
                            cs *= float(sr)
                    if idx not in d_idx or idx == 0:
                        continue
                    evs = d_idx[idx]
                    tdiv = float(sum((e.div_cash for e in evs), Decimal("0")))
                    uc, up, ac, ap = unavs[idx], unavs[idx - 1], anavs[idx], anavs[idx - 1]
                    amb = [e.tie_detail for e in evs if e.ambiguous_tie]
                    if uc is not None and up is not None and ac is not None and ap is not None:
                        dau = (float(ac) - float(uc)) - (float(ap) - float(up))
                        tol = max(DIV_ACCUM_ABS_TOL, DIV_ACCUM_REL_TOL * tdiv)
                        ok = abs(dau - tdiv) <= tol
                        if not ok and abs(cs - 1.0) > 1e-6 and idx not in s_idx:
                            ok = abs(((float(ac) / cs - float(uc)) - (float(ap) / cs - float(up))) - tdiv) <= tol
                        if not ok or amb:
                            reasons.append(f"dividend_conflict@{ndates[idx]}")
                    elif amb:
                        reasons.append(f"dividend_conflict@{ndates[idx]}")
            comp = _compute_factor_series(ndates, unavs, d_idx, s_idx)
            thr = level_shift_threshold(ft)
            pc = None
            for idx, (d, _f, qa) in enumerate(comp):
                cv = float(qa) if qa is not None and qa > 0 else None
                if cv is not None:
                    if pc is not None:
                        rc = cv / pc - 1.0
                        if abs(rc) > thr and d not in sp_d and d not in sp_rec:
                            reasons.append(f"nav_level_shift@{d}(r_calc={rc:.2%},thr={thr:.0%})")
                    pc = cv
            pc, ps = None, None
            for idx, (d, _f, qa) in enumerate(comp):
                cv = float(qa) if qa is not None and qa > 0 else None
                sv = float(snavs[idx]) if snavs[idx] is not None and snavs[idx] > 0 else None
                if cv is not None and sv is not None:
                    if pc is not None and ps is not None:
                        rc = cv / pc - 1.0
                        rs = sv / ps - 1.0
                        if abs(rc) > SELF_JUMP_CALC_THR and abs(rs) < SELF_JUMP_SRC_THR:
                            reasons.append(f"adj_self_jump@{d}(r_calc={rc:.2%},r_src={rs:.2%})")
                    pc, ps = cv, sv
                else:
                    pc, ps = None, None
            if reasons:
                unrel_map[tc] = "; ".join(reasons)
    log.info("Reconstructed fix2 adj_unreliable count=%d from %d candidates", len(unrel_map), len(cand_codes))
    return unrel_map


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume-from-global", action="store_true",
                    help="Skip Step 4 per-fund recalc (already committed) and run Steps 5-8 using BEFORE snapshot from log")
    args = ap.parse_args()

    t0 = time.time()
    log = _setup_logging()
    eng = get_engine()
    log.info("=== Starting M2-fix3 hardened recalculation & validation (resume_from_global=%s) ===", args.resume_from_global)

    # 1. Capture strict BEFORE invariants & snapshots
    if args.resume_from_global:
        # Parse exact BEFORE invariants & BEFORE Q4 stats captured in the earlier run's log before Step 4 began
        log_lines = LOG_PATH.read_text(encoding="utf-8").splitlines()
        inv_before = None
        before_q4_stats = None
        for ln in log_lines:
            if "Invariants [BEFORE]" in ln and inv_before is None:
                inv_before = ast.literal_eval(ln.split(": ", 1)[1])
            if "BEFORE: adj_unreliable=" in ln and "Q4_pre_nonnull=" in ln and before_q4_stats is None:
                before_q4_stats = ast.literal_eval(ln.split("Q4_pre_nonnull=", 1)[1])
        fix2_diff = json.loads(Path("logs/m2_fix2_diff_20261204.json").read_text(encoding="utf-8"))
        before_dq = fix2_diff["after_dq"]
        log.info("Loaded BEFORE invariants from log: %s", inv_before)
        log.info("Loaded BEFORE Q4 stats from log: %s", before_q4_stats)
    else:
        inv_before = _capture_invariants(eng, log, "BEFORE")
        before_dq = _dq_snapshot(eng)
        before_unrel = _unrel_map(eng)
        before_q4_stats = _pre_inception_nonnull_by_cat(eng)
        log.info("BEFORE: adj_unreliable=%d, Q4_pre_nonnull=%s", len(before_unrel), before_q4_stats)

    # 2. Build cross-sectional MarketCrowdIndex ONCE (shared across nav_adj & validate_m2)
    crowd_index = build_market_crowd_index(eng, min_abs_r=0.03)

    # 3. Load metadata & calendar
    with eng.connect() as c:
        sse_open_dates = [
            r[0] for r in c.execute(
                select(TradeCalendar.cal_date)
                .where(TradeCalendar.exchange == "SSE", TradeCalendar.is_open.is_(True))
                .order_by(TradeCalendar.cal_date)
            )
        ]
        all_fund_rows = c.execute(
            select(
                Fund.ts_code, Fund.name, Fund.fund_type, Fund.invest_type,
                Fund.sub_type, Fund.market, Fund.status, Fund.found_date,
                Fund.delist_date, Fund.purc_startdate, Fund.benchmark,
            )
        ).mappings().all()

    sse_index = {d: i for i, d in enumerate(sse_open_dates)}
    market_ref_date = _get_market_ref_date(eng)
    prefix_cnt: dict[str, int] = Counter(r["ts_code"].split(".")[0] for r in all_fund_rows)
    fund_meta_map: dict[str, dict] = {}
    for r in all_fund_rows:
        d_m = dict(r)
        d_m["has_sibling"] = prefix_cnt[r["ts_code"].split(".")[0]] > 1
        fund_meta_map[r["ts_code"]] = d_m

    if args.resume_from_global:
        with eng.connect() as c:
            cand_before_codes = sorted({
                r[0] for r in c.execute(text("""
                    SELECT DISTINCT ts_code FROM data_quality_issue
                    WHERE rule IN ('adj_unreliable', 'market_move_exempt', 'first_row_placeholder', 'pre_inception_nav')
                """))
            })
        before_unrel = _reconstruct_fix2_unrel(eng, cand_before_codes, fund_meta_map, log)
        unrel_codes_before = set(before_unrel.keys())
        recalc_codes = cand_before_codes

        # Parse Step 4 scope & row counters from the earlier full-run log instead of hardcoding;
        # leave as None (JSON null) if absent from log.
        scope_total_funds: int | None = None
        scope_pre_inception: int | None = None
        scope_placeholder_cand: int | None = None
        total_adj_rows: int | None = None
        total_dq_rows: int | None = None
        for ln in log_lines:
            m_scope = re.search(
                r"Target recalc union: total=(\d+) \(before_unrel=(\d+), pre_inception=(\d+), placeholder_cand=(\d+)\)",
                ln,
            )
            if m_scope and scope_total_funds is None:
                scope_total_funds = int(m_scope.group(1))
                scope_pre_inception = int(m_scope.group(3))
                scope_placeholder_cand = int(m_scope.group(4))
            m_prog = re.search(r"Atomic per-fund progress \d+/\d+ adj_rows=(\d+) dq_rows=(\d+)", ln)
            if m_prog:
                total_adj_rows = int(m_prog.group(1))
                total_dq_rows = int(m_prog.group(2))
    else:
        with eng.connect() as c:
            pre_inception_codes = {
                r[0] for r in c.execute(text("""
                    SELECT f.ts_code
                    FROM fund f
                    WHERE f.found_date IS NOT NULL
                      AND EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code AND n.nav_date < f.found_date)
                """))
            }
        placeholder_cand_codes = _find_placeholder_candidates(eng, log)
        unrel_codes_before = set(before_unrel.keys())
        recalc_codes = sorted(unrel_codes_before | pre_inception_codes | placeholder_cand_codes)
        scope_total_funds = len(recalc_codes)
        scope_pre_inception = len(pre_inception_codes)
        scope_placeholder_cand = len(placeholder_cand_codes)
        log.info(
            "Target recalc union: total=%d (before_unrel=%d, pre_inception=%d, placeholder_cand=%d)",
            len(recalc_codes), len(unrel_codes_before), len(pre_inception_codes), len(placeholder_cand_codes),
        )

        # 4. Per-fund ATOMIC recalculation & validation (read in batches of 200; commit EACH fund in 1 atomic txn!)
        read_batch_size = 200
        done_funds = 0
        total_adj_rows = 0
        total_dq_rows = 0
        for i in range(0, len(recalc_codes), read_batch_size):
            batch = recalc_codes[i:i + read_batch_size]
            with eng.connect() as c:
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

            nav_by_code = {k: g for k, g in nav_all.groupby("ts_code", sort=False)} if not nav_all.empty else {}
            div_by_code = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
            spl_by_code = {k: g for k, g in split_all.groupby("ts_code", sort=False)} if not split_all.empty else {}

            for tc in batch:
                nav_g = nav_by_code.get(tc)
                if nav_g is None or nav_g.empty:
                    done_funds += 1
                    continue
                meta = fund_meta_map.get(tc)
                div_g = div_by_code.get(tc, pd.DataFrame())
                spl_g = spl_by_code.get(tc, pd.DataFrame())

                adj_df, adj_issues, _is_unrel = compute_fund_nav_adj_v2(
                    nav_g,
                    div_g,
                    spl_g,
                    ts_code=tc,
                    fund_type=meta["fund_type"] if meta else None,
                    fund_name=meta["name"] if meta else None,
                    found_date=meta["found_date"] if meta else None,
                    has_sibling=bool(meta["has_sibling"]) if meta else False,
                    crowd_index=crowd_index,
                    calc_version=CALC_VERSION_V2,
                    use_net_ex_date=True,
                )
                val_issues: list[dict] = []
                if meta is not None:
                    val_issues = validate_single_fund(
                        tc,
                        meta,
                        nav_g,
                        adj_df[["nav_date", "adj_nav"]] if not adj_df.empty else pd.DataFrame(),
                        div_g,
                        spl_g,
                        sse_open_dates,
                        sse_index,
                        market_ref_date=market_ref_date,
                        crowd_index=crowd_index,
                    )

                merged_issues = adj_issues + val_issues
                df_iss = (
                    pd.DataFrame(merged_issues).drop_duplicates(["table_name", "ts_code", "date", "rule"], keep="last")
                    if merged_issues
                    else pd.DataFrame()
                )

                # ATOMIC PER-FUND TRANSACTION (§5.1): delete old issues + upsert v2 adj + upsert new issues
                with eng.begin() as conn:
                    conn.execute(text("""
                        DELETE FROM data_quality_issue
                        WHERE ts_code = :tc
                          AND rule NOT IN ('nav_code_not_in_fund', 'live_fund_no_nav', 'null_status_no_nav')
                    """), {"tc": tc})
                    if not adj_df.empty:
                        total_adj_rows += upsert(
                            FundNavAdj.__table__, adj_df, ["ts_code", "nav_date", "calc_version"], conn=conn
                        )
                    if not df_iss.empty:
                        total_dq_rows += upsert(
                            DataQualityIssue.__table__, df_iss, ["table_name", "ts_code", "date", "rule"], conn=conn
                        )
                done_funds += 1

            if done_funds % 400 < read_batch_size or done_funds == len(recalc_codes):
                log.info(
                    "Atomic per-fund progress %d/%d adj_rows=%d dq_rows=%d (%.1fs)",
                    done_funds, len(recalc_codes), total_adj_rows, total_dq_rows, time.time() - t0,
                )

    # 5. Global rules ATOMIC refresh (§5.1): delete + rewrite in ONE single transaction
    log.info("Computing global rules (pre_inception_nav, nav_code_not_in_fund, split_ratio_missing) ...")
    global_pre = check_pre_inception_nav()
    global_orphan = check_orphan_nav_codes()
    global_missing_spl = check_missing_split_ratios()
    global_all = global_pre + global_orphan + global_missing_spl
    df_global = (
        pd.DataFrame(global_all).drop_duplicates(["table_name", "ts_code", "date", "rule"], keep="last")
        if global_all
        else pd.DataFrame()
    )
    with eng.begin() as conn:
        conn.execute(text("""
            DELETE FROM data_quality_issue
            WHERE rule IN ('pre_inception_nav', 'nav_code_not_in_fund', 'split_ratio_missing')
        """))
        if not args.resume_from_global:
            conn.execute(text("""
                DELETE FROM data_quality_issue
                WHERE rule IN ('market_move_exempt', 'first_row_placeholder')
                  AND NOT (ts_code = ANY(:codes))
            """), {"codes": recalc_codes})
        if not df_global.empty:
            upsert(DataQualityIssue.__table__, df_global, ["table_name", "ts_code", "date", "rule"], conn=conn)
    log.info(
        "Global rules atomically refreshed: pre_inception_nav=%d orphan=%d missing_split=%d",
        len(global_pre), len(global_orphan), len(global_missing_spl),
    )

    # 6. VACUUM ANALYZE updated tables
    log.info("Running VACUUM ANALYZE on fund_nav_adj and data_quality_issue ...")
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text("VACUUM ANALYZE fund_nav_adj"))
        c.execute(text("VACUUM ANALYZE data_quality_issue"))

    # 7. HARD POST-RECALC INVARIANT VERIFICATION (§5.2)
    inv_after = _capture_invariants(eng, log, "AFTER")
    inv_mismatches = {
        k: {"before": inv_before[k], "after": inv_after[k]}
        for k in inv_before
        if inv_before[k] != inv_after[k]
    }
    if inv_mismatches:
        log.error("FATAL INVARIANT MISMATCH: %s", inv_mismatches)
        return 2

    # 8. Build complete diff & audit report (§5.3, §5.5, §4.1, §4.2, §3.4)
    after_dq = _dq_snapshot(eng)
    after_unrel = _unrel_map(eng)
    after_q4_stats = _pre_inception_nonnull_by_cat(eng)

    before_set = set(before_unrel.keys())
    after_set = set(after_unrel.keys())
    recovered_codes = sorted(before_set - after_set)
    newly_iso_codes = sorted(after_set - before_set)
    still_iso_codes = sorted(before_set & after_set)

    with eng.connect() as c:
        exempt_rows = c.execute(text("""
            SELECT d.ts_code, f.name, f.fund_type, d.table_name, d.date, d.detail
            FROM data_quality_issue d LEFT JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'market_move_exempt' ORDER BY d.ts_code, d.date
        """)).fetchall()
        ph_rows = c.execute(text("""
            SELECT d.ts_code, f.name, f.fund_type, d.date, d.detail
            FROM data_quality_issue d LEFT JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'first_row_placeholder' ORDER BY d.ts_code
        """)).fetchall()
        q1_rows = c.execute(text("""
            SELECT ts_code, date, detail FROM data_quality_issue
            WHERE rule = 'dividend_conflict' ORDER BY ts_code, date
        """)).fetchall()
        q3_rows = c.execute(text("""
            SELECT ts_code, date, detail FROM data_quality_issue
            WHERE rule = 'nav_level_shift' ORDER BY ts_code, date
        """)).fetchall()
        pre_after_rows = c.execute(text("""
            SELECT d.ts_code, f.name, f.fund_type, f.status, d.date, d.detail
            FROM data_quality_issue d LEFT JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'pre_inception_nav' ORDER BY d.ts_code
        """)).fetchall()

    exempt_code_set = {r[0] for r in exempt_rows}
    ph_code_set = {r[0] for r in ph_rows}
    q4_cat_by_code: dict[str, str] = {}
    q4_sub_by_code: dict[str, str] = {}
    q4_summary_by_cat_sub: dict[str, dict[str, int]] = defaultdict(lambda: {"funds": 0, "pre_rows": 0})
    q4_code_reuse_details: list[dict] = []
    q4_reclassified_10: list[dict] = []
    for tc, nm, ft, st, fd, det in pre_after_rows:
        parts = dict(kv.split("=", 1) for kv in (det or "").split() if "=" in kv)
        cat = parts.get("category", "unknown")
        sub = parts.get("sub", "unknown")
        pre_r = int(parts.get("pre_rows", "0"))
        q4_cat_by_code[tc] = cat
        q4_sub_by_code[tc] = sub
        q4_summary_by_cat_sub[f"{cat}|{sub}"]["funds"] += 1
        q4_summary_by_cat_sub[f"{cat}|{sub}"]["pre_rows"] += pre_r
        if cat == "code_reuse_or_reset":
            q4_code_reuse_details.append({
                "ts_code": tc, "name": nm, "fund_type": ft, "status": st,
                "found_date": str(fd), "detail": det,
                "still_unreliable": tc in after_set,
            })
        if sub in ("share_conversion_at_found", "dividend_at_found"):
            q4_reclassified_10.append({
                "ts_code": tc, "name": nm, "fund_type": ft, "sub": sub,
                "found_date": str(fd), "detail": det,
                "still_unreliable": tc in after_set,
            })

    # Export market_move_exempt to CSV
    with EXEMPT_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ts_code", "name", "fund_type", "table_name", "date", "detail"])
        for r in exempt_rows:
            w.writerow([r[0], r[1], r[2], r[3], str(r[4]), r[5]])

    def _ft(tc: str) -> str:
        m = fund_meta_map.get(tc)
        return (m["fund_type"] or "NULL") if m else "ORPHAN"

    def _nm(tc: str) -> str | None:
        m = fund_meta_map.get(tc)
        return m["name"] if m else None

    # Breakdown by fund_type (before, after, recovered, newly_isolated)
    all_types = sorted({_ft(tc) for tc in before_set | after_set})
    by_type = {}
    for ft_k in all_types:
        by_type[ft_k] = {
            "before": sum(1 for tc in before_set if _ft(tc) == ft_k),
            "after": sum(1 for tc in after_set if _ft(tc) == ft_k),
            "recovered": sum(1 for tc in recovered_codes if _ft(tc) == ft_k),
            "newly_isolated": sum(1 for tc in newly_iso_codes if _ft(tc) == ft_k),
        }

    # Classify recovery mechanism for each recovered fund
    rec_records = []
    rec_by_mech = Counter()
    rec_crowd_by_type = Counter()
    rec_ph_q4_by_type = Counter()
    for tc in recovered_codes:
        mechs = []
        if tc in exempt_code_set:
            mechs.append("market_move_exempt")
        if tc in ph_code_set:
            mechs.append("first_row_placeholder")
        if q4_cat_by_code.get(tc) in ("code_reuse_or_reset", "pre_found_1to7d"):
            mechs.append(f"q4_truncation({q4_cat_by_code[tc]})")
        mech_str = "+".join(mechs) if mechs else "other"
        rec_by_mech[mech_str] += 1
        if "market_move_exempt" in mechs and len(mechs) == 1:
            rec_crowd_by_type[_ft(tc)] += 1
        else:
            rec_ph_q4_by_type[_ft(tc)] += 1
        rec_records.append({
            "ts_code": tc, "name": _nm(tc), "fund_type": _ft(tc),
            "recovery_mechanism": mech_str,
            "old_reasons": before_unrel[tc],
        })

    # Count 150xxx structured B-shares that remain isolated with low crowd
    b150_low_crowd = [
        tc for tc in after_set
        if tc.startswith("150") and is_structured_subshare(tc, _nm(tc))
    ]
    b150_with_ls_or_sp = [
        tc for tc in b150_low_crowd
        if ("nav_level_shift@" in after_unrel[tc] or "nav_spike@" in after_unrel[tc])
    ]

    v2_minus_v1 = _collect_v2_minus_v1(eng, log)
    sec4 = _collect_section4_reports(eng, crowd_index, sse_open_dates, sse_index, log)

    # Check if ANY adj_unreliable detail is still truncated (should be 0!)
    max_reasons = max((v.count(";") + 1 for v in after_unrel.values()), default=0)

    diff_report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t0, 1),
        "safety_invariants": {
            "passed": True,
            "before": inv_before,
            "after": inv_after,
        },
        "recalc_scope": {
            "resumed_from_global": args.resume_from_global,
            "total_recalc_funds": scope_total_funds,
            "before_unrel": len(unrel_codes_before),
            "pre_inception_funds": scope_pre_inception,
            "placeholder_candidates": scope_placeholder_cand,
            "adj_rows_upserted": total_adj_rows,
            "dq_rows_upserted": total_dq_rows,
        },
        "unreliable_summary": {
            "before_total": len(before_set),
            "after_total": len(after_set),
            "recovered_total": len(recovered_codes),
            "newly_isolated_total": len(newly_iso_codes),
            "still_isolated_total": len(still_iso_codes),
            "max_reasons_in_single_unrel_detail": max_reasons,
            "by_fund_type": by_type,
            "recovered_by_mechanism": dict(rec_by_mech),
            "recovered_pure_crowd_by_type": dict(rec_crowd_by_type),
            "recovered_placeholder_or_q4_by_type": dict(rec_ph_q4_by_type),
            "structured_150_total_isolated": len(b150_low_crowd),
            "structured_150_with_unexempt_spike_or_ls": len(b150_with_ls_or_sp),
        },
        "q4_summary": {
            "before_pre_nonnull_by_cat": before_q4_stats,
            "after_pre_nonnull_by_cat": after_q4_stats,
            "after_registered_by_cat_sub": dict(sorted(q4_summary_by_cat_sub.items())),
            "code_reuse_or_reset_list": q4_code_reuse_details,
            "reclassified_10_list": q4_reclassified_10,
        },
        "first_row_placeholder_summary": {
            "total_funds": len(ph_rows),
            "funds": [
                {"ts_code": r[0], "name": r[1], "fund_type": r[2], "date": str(r[3]), "detail": r[4],
                 "is_reliable_after": r[0] not in after_set}
                for r in ph_rows
            ],
        },
        "market_move_exempt_summary": {
            "total_rows": len(exempt_rows),
            "distinct_funds": len(exempt_code_set),
            "csv_path": str(EXEMPT_CSV),
            "sample_20": [
                {"ts_code": r[0], "name": r[1], "fund_type": r[2], "table": r[3], "date": str(r[4]), "detail": r[5]}
                for r in exempt_rows[:20]
            ],
        },
        "recovered_to_reliable": rec_records,
        "newly_isolated": [
            {"ts_code": tc, "name": _nm(tc), "fund_type": _ft(tc), "reasons": after_unrel[tc]}
            for tc in newly_iso_codes
        ],
        "still_isolated": [
            {"ts_code": tc, "name": _nm(tc), "fund_type": _ft(tc), "reasons": after_unrel[tc]}
            for tc in still_iso_codes
        ],
        "q1_dividend_conflict_list": [
            {"ts_code": r[0], "date": str(r[1]), "detail": r[2]} for r in q1_rows
        ],
        "q3_nav_level_shift_list": [
            {"ts_code": r[0], "date": str(r[1]), "detail": r[2]} for r in q3_rows
        ],
        "v2_minus_v1": {
            "row_count": len(v2_minus_v1),
            "distinct_codes": len({r["ts_code"] for r in v2_minus_v1}),
            "by_date": dict(Counter(r["nav_date"] for r in v2_minus_v1)),
            "csv_path": str(V2_MINUS_V1_CSV),
            "rows": v2_minus_v1,
        },
        "section4": sec4,
        "before_dq": before_dq,
        "after_dq": after_dq,
    }
    DIFF_PATH.write_text(json.dumps(diff_report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(
        "=== M2-fix3 recalc DONE in %.1fs | adj_unreliable %d -> %d (recovered=%d, newly_iso=%d) | diff -> %s ===",
        diff_report["elapsed_sec"],
        len(before_set), len(after_set), len(recovered_codes), len(newly_iso_codes), DIFF_PATH,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
