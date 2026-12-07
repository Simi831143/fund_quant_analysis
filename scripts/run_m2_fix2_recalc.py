"""Targeted M2 Round-2 fix (Q1-Q4 + 短期理财债券型 N/A) recalculation & validation script.

Constraints strictly honored:
- NEVER modifies `fund_nav` (raw NAV immutable).
- NEVER modifies or deletes `fund_nav_adj` rows with `calc_version = 'v1'`.
- NEVER calls Tushare/AkShare or touches M3/M4 backfill tasks.
- Self-contained: queries PostgreSQL directly to locate every affected fund for Q1, Q2, Q3, Q4,
  and `短期理财债券型`, recalculates v2 `fund_nav_adj` and `data_quality_issue`, and persists a
  before/after diff report to `logs/m2_fix2_diff_20261204.json`.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from fund_quant.calc.nav_adj import (
    CALC_VERSION_V2,
    LEVEL_SHIFT_THR_BOND,
    LEVEL_SHIFT_THR_EQUITY,
    LEVEL_SHIFT_THR_REITS,
    SPIKE_LEG_THR,
    SPIKE_NET_RATIO,
    calculate_nav_adj_all,
)
from fund_quant.calc.validate_m2 import (
    check_missing_split_ratios,
    check_orphan_nav_codes,
    check_pre_inception_nav,
    validate_m2_all,
)
from fund_quant.collect.upsert import upsert
from fund_quant.db import get_engine
from fund_quant.models import DataQualityIssue

LOG_PATH = Path("logs/m2_fix2_recalc_20261204.log")
DIFF_PATH = Path("logs/m2_fix2_diff_20261204.json")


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
    return logging.getLogger("run_m2_fix2_recalc")


def _dq_snapshot(eng) -> dict[str, dict[str, int]]:
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT rule, count(*) issues, count(DISTINCT ts_code) funds
            FROM data_quality_issue
            GROUP BY rule ORDER BY rule
        """)).fetchall()
    return {r[0]: {"issues": int(r[1]), "funds": int(r[2])} for r in rows}


def _rule_code_set(eng, rule: str) -> set[str]:
    with eng.connect() as c:
        return {
            r[0] for r in c.execute(
                text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = :r"),
                {"r": rule},
            )
        }


def _scan_all_nav_spikes(eng, log: logging.Logger) -> list[dict]:
    """Scan ALL funds in `fund_nav` in a single Parallel Seq Scan pass for Q2 single-day V-spikes."""
    hits: list[dict] = []
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        rows = c.execute(text("""
            WITH s AS (
                SELECT ts_code, nav_date, unit_nav::double precision AS u,
                       LAG(nav_date) OVER (PARTITION BY ts_code ORDER BY nav_date) AS d_prev,
                       LAG(unit_nav::double precision) OVER (PARTITION BY ts_code ORDER BY nav_date) AS u_prev,
                       LEAD(nav_date) OVER (PARTITION BY ts_code ORDER BY nav_date) AS d_next,
                       LEAD(unit_nav::double precision) OVER (PARTITION BY ts_code ORDER BY nav_date) AS u_next
                FROM fund_nav
                WHERE unit_nav IS NOT NULL AND unit_nav > 0
            ), r AS (
                SELECT ts_code, d_prev, nav_date, d_next, u_prev, u, u_next,
                       u / u_prev - 1.0 AS r1,
                       u_next / u - 1.0 AS r2,
                       u_next / u_prev - 1.0 AS r_net
                FROM s
                WHERE u_prev IS NOT NULL AND u_next IS NOT NULL
            )
            SELECT r.ts_code, f.name, f.fund_type, r.d_prev, r.nav_date, r.d_next,
                   r.u_prev, r.u, r.u_next, r.r1, r.r2, r.r_net
            FROM r
            LEFT JOIN fund f ON f.ts_code = r.ts_code
            WHERE r.r1 * r.r2 < 0
              AND ABS(r.r1) > :leg_thr AND ABS(r.r2) > :leg_thr
              AND ABS(r.r_net) < :net_ratio * LEAST(ABS(r.r1), ABS(r.r2))
            ORDER BY r.ts_code, r.nav_date
        """), {"leg_thr": SPIKE_LEG_THR, "net_ratio": SPIKE_NET_RATIO}).fetchall()
        for r in rows:
            hits.append({
                "ts_code": r[0],
                "name": r[1],
                "fund_type": r[2],
                "d_prev": str(r[3]),
                "nav_date": str(r[4]),
                "d_next": str(r[5]),
                "u_prev": float(r[6]),
                "u_curr": float(r[7]),
                "u_next": float(r[8]),
                "r1": float(r[9]),
                "r2": float(r[10]),
                "r_net": float(r[11]),
            })
    log.info("Q2 full scan done: %d spikes across %d distinct funds", len(hits), len({h["ts_code"] for h in hits}))
    return hits


def _scan_q3_exceeding_codes(eng, log: logging.Logger) -> set[str]:
    """Scan all currently non-unreliable funds' v2 `adj_nav` in a single Parallel Seq Scan pass for Q3 breaches."""
    codes: set[str] = set()
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        rows = c.execute(text("""
            WITH unrel AS (
                SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'
            ), s AS (
                SELECT a.ts_code, a.nav_date, a.adj_nav::double precision AS a_curr,
                       LAG(a.adj_nav::double precision) OVER (PARTITION BY a.ts_code ORDER BY a.nav_date) AS a_prev
                FROM fund_nav_adj a
                WHERE a.calc_version = :ver
                  AND a.adj_nav IS NOT NULL AND a.adj_nav > 0
                  AND NOT EXISTS (SELECT 1 FROM unrel u WHERE u.ts_code = a.ts_code)
            )
            SELECT s.ts_code, s.nav_date
            FROM s
            LEFT JOIN fund f ON f.ts_code = s.ts_code
            WHERE s.a_prev IS NOT NULL
              AND ABS(s.a_curr / s.a_prev - 1.0) > (
                  CASE
                      WHEN f.fund_type = '债券型' THEN :thr_bond
                      WHEN f.fund_type = 'REITs' THEN :thr_reits
                      ELSE :thr_eq
                  END
              )
        """), {
            "ver": CALC_VERSION_V2,
            "thr_bond": LEVEL_SHIFT_THR_BOND,
            "thr_reits": LEVEL_SHIFT_THR_REITS,
            "thr_eq": LEVEL_SHIFT_THR_EQUITY,
        }).fetchall()
        for r in rows:
            codes.add(r[0])
    log.info("Q3 full scan done: %d exceeding rows across %d distinct reliable funds", len(rows), len(codes))
    return codes


def main() -> int:
    t0 = time.time()
    log = _setup_logging()
    eng = get_engine()
    log.info("=== Starting M2-fix2 targeted recalculation & validation ===")

    before_dq = _dq_snapshot(eng)
    before_unrel = _rule_code_set(eng, "adj_unreliable")
    before_dc = _rule_code_set(eng, "dividend_conflict")
    log.info("BEFORE: adj_unreliable=%d dividend_conflict=%d", len(before_unrel), len(before_dc))

    with eng.connect() as c:
        wealth_bond_codes = {
            r[0] for r in c.execute(text("SELECT ts_code FROM fund WHERE fund_type = '短期理财债券型'"))
        }
        v1_cnt_before = int(c.execute(text("SELECT count(*) FROM fund_nav_adj WHERE calc_version = 'v1'")).scalar_one())
        nav_cnt_before = int(c.execute(text("SELECT count(*) FROM fund_nav")).scalar_one())

    # 1. Discover exact target sets directly from PostgreSQL (single-pass Parallel Seq Scan)
    q2_hits = _scan_all_nav_spikes(eng, log)
    q2_codes = {h["ts_code"] for h in q2_hits}
    q3_codes = _scan_q3_exceeding_codes(eng, log)
    q1_codes = set(before_dc)

    recalc_codes = sorted(q1_codes | q2_codes | q3_codes | wealth_bond_codes)
    log.info(
        "Target code union: total=%d (Q1=%d, Q2=%d, Q3=%d, 短期理财债券型=%d)",
        len(recalc_codes), len(q1_codes), len(q2_codes), len(q3_codes), len(wealth_bond_codes),
    )

    # 2. Delete stale data_quality_issue rows for recalc_codes (preserving nav_code_not_in_fund) + clear old pre_inception_nav
    with eng.begin() as c:
        del_target = c.execute(text("""
            DELETE FROM data_quality_issue
            WHERE ts_code = ANY(:codes) AND rule <> 'nav_code_not_in_fund'
        """), {"codes": recalc_codes}).rowcount
        del_pre = c.execute(text("DELETE FROM data_quality_issue WHERE rule = 'pre_inception_nav'")).rowcount
    log.info("Cleaned old DQ rows: recalc_codes=%d, pre_inception_nav=%d", del_target, del_pre)

    # 3. Recalculate v2 fund_nav_adj & core issues for recalc_codes (touches v2 ONLY)
    adj_res = calculate_nav_adj_all(
        codes=recalc_codes,
        calc_version=CALC_VERSION_V2,
        batch_size=200,
        use_net_ex_date=True,
        write_issues=True,
    )
    log.info("calculate_nav_adj_all result: %s", adj_res)

    # 4. Re-validate recalc_codes against updated v2 adj_nav
    val_res = validate_m2_all(
        codes=recalc_codes,
        calc_version=CALC_VERSION_V2,
        batch_size=200,
        include_coverage=True,
    )
    log.info("validate_m2_all result: %s", val_res)

    # 5. Global Q4 pre_inception_nav + global orphan / missing_split_ratio checks
    pre_issues = check_pre_inception_nav()
    extra_global = list(pre_issues)
    extra_global.extend(check_orphan_nav_codes())
    extra_global.extend(check_missing_split_ratios())
    if extra_global:
        df_ext = pd.DataFrame(extra_global).drop_duplicates(
            ["table_name", "ts_code", "date", "rule"], keep="last"
        )
        upsert(DataQualityIssue.__table__, df_ext, ["table_name", "ts_code", "date", "rule"])
    log.info(
        "Global checks upserted: pre_inception_nav=%d total_extra=%d",
        len(pre_issues), len(extra_global),
    )

    # 6. VACUUM ANALYZE updated tables
    log.info("Running VACUUM ANALYZE on fund_nav_adj and data_quality_issue ...")
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text("VACUUM ANALYZE fund_nav_adj"))
        c.execute(text("VACUUM ANALYZE data_quality_issue"))

    # 7. Snapshot AFTER state and compute exact breakdowns
    after_dq = _dq_snapshot(eng)
    after_unrel = _rule_code_set(eng, "adj_unreliable")
    after_dc = _rule_code_set(eng, "dividend_conflict")
    after_sp = _rule_code_set(eng, "nav_spike")
    after_ls = _rule_code_set(eng, "nav_level_shift")

    newly_unrel = after_unrel - before_unrel
    newly_unrel_q1 = newly_unrel & after_dc
    newly_unrel_q2 = newly_unrel & after_sp
    newly_unrel_q3 = newly_unrel & after_ls

    with eng.connect() as c:
        v1_cnt_after = int(c.execute(text("SELECT count(*) FROM fund_nav_adj WHERE calc_version = 'v1'")).scalar_one())
        v2_cnt_after = int(c.execute(text("SELECT count(*) FROM fund_nav_adj WHERE calc_version = 'v2'")).scalar_one())
        nav_cnt_after = int(c.execute(text("SELECT count(*) FROM fund_nav")).scalar_one())
        wb_stats = c.execute(text("""
            SELECT count(*),
                   count(*) FILTER (WHERE adj_nav IS NOT NULL OR adj_factor IS NOT NULL)
            FROM fund_nav_adj
            WHERE ts_code = ANY(:wb) AND calc_version = :ver
        """), {"wb": sorted(wealth_bond_codes), "ver": CALC_VERSION_V2}).fetchone()

        # Q4 pre_inception_nav breakdown by category & sub from registered issues
        q4_cat_counts: dict[str, dict[str, int]] = {}
        for iss in pre_issues:
            det = iss["detail"]
            parts = dict(kv.split("=", 1) for kv in det.split() if "=" in kv)
            cat = parts["category"]
            sub = parts["sub"]
            pre_r = int(parts["pre_rows"])
            key = f"{cat}|{sub}"
            if key not in q4_cat_counts:
                q4_cat_counts[key] = {"funds": 0, "pre_rows": 0}
            q4_cat_counts[key]["funds"] += 1
            q4_cat_counts[key]["pre_rows"] += pre_r

    # Annotate q2_hits with whether the fund was reliable BEFORE this patch
    for h in q2_hits:
        h["was_reliable_before"] = h["ts_code"] not in before_unrel

    diff_report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t0, 1),
        "safety_invariants": {
            "fund_nav_rows_before": nav_cnt_before,
            "fund_nav_rows_after": nav_cnt_after,
            "v1_rows_before": v1_cnt_before,
            "v1_rows_after": v1_cnt_after,
            "v2_rows_after": v2_cnt_after,
        },
        "recalc_targets": {
            "total": len(recalc_codes),
            "q1_dividend_conflict": len(q1_codes),
            "q2_nav_spike": len(q2_codes),
            "q3_nav_level_shift": len(q3_codes),
            "wealth_bond": len(wealth_bond_codes),
        },
        "unreliable_diff": {
            "before_count": len(before_unrel),
            "after_count": len(after_unrel),
            "newly_unreliable_total": len(newly_unrel),
            "newly_unrel_with_q1_dividend_conflict": len(newly_unrel_q1),
            "newly_unrel_with_q2_nav_spike": len(newly_unrel_q2),
            "newly_unrel_with_q3_nav_level_shift": len(newly_unrel_q3),
            "overlap_q1_and_q2": len(newly_unrel_q1 & newly_unrel_q2),
            "overlap_q1_and_q3": len(newly_unrel_q1 & newly_unrel_q3),
            "overlap_q2_and_q3": len(newly_unrel_q2 & newly_unrel_q3),
            "overlap_all_three": len(newly_unrel_q1 & newly_unrel_q2 & newly_unrel_q3),
        },
        "wealth_bond_na": {
            "funds_in_fund_table": len(wealth_bond_codes),
            "v2_adj_rows": int(wb_stats[0]),
            "v2_nonnull_adj_rows": int(wb_stats[1]),
        },
        "q4_pre_inception_breakdown": q4_cat_counts,
        "before_dq": before_dq,
        "after_dq": after_dq,
        "q2_all_hits": q2_hits,
    }
    DIFF_PATH.write_text(json.dumps(diff_report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(
        "=== Done in %.1fs | adj_unreliable %d -> %d (+%d: Q1=%d, Q2=%d, Q3=%d) | diff saved to %s ===",
        diff_report["elapsed_sec"],
        len(before_unrel), len(after_unrel), len(newly_unrel),
        len(newly_unrel_q1), len(newly_unrel_q2), len(newly_unrel_q3),
        DIFF_PATH,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
