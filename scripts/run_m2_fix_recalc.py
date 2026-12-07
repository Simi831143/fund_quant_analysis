"""Targeted M2-fix recalculation (P4 split tolerance + P5 money-fund N/A & shifted event matching).

Recalculates `fund_nav_adj (calc_version='v2')` (preserving `v1` untouched) and `data_quality_issue`
for every fund affected by P4/P5:
  - all funds with rows in `fund_split`
  - all money market funds (`fund_type = '货币型'`)
  - all funds with existing `nav_jump_without_event` / `nav_jump_after_gap` issues
Reports exact BEFORE vs AFTER counts and lists all newly unmatched splits.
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

from fund_quant.calc.nav_adj import CALC_VERSION_V2, calculate_nav_adj_all
from fund_quant.calc.validate_m2 import (
    check_missing_split_ratios,
    check_orphan_nav_codes,
    validate_m2_all,
)
from fund_quant.collect.upsert import upsert
from fund_quant.config import ROOT
from fund_quant.db import get_engine
from fund_quant.models import DataQualityIssue


def setup_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(fh)
    root.addHandler(sh)


def _snapshot_dq(eng) -> dict[str, tuple[int, int]]:
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT rule, count(*) AS issues, count(DISTINCT ts_code) AS funds
            FROM data_quality_issue
            GROUP BY rule ORDER BY rule
        """)).fetchall()
    return {r[0]: (int(r[1]), int(r[2])) for r in rows}


def main() -> int:
    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m2_fix_recalc_{day}.log"
    setup_logging(log_path)
    log = logging.getLogger("m2_fix_recalc")
    t_all = time.time()
    eng = get_engine()

    # 1. Capture BEFORE snapshot
    before_dq = _snapshot_dq(eng)
    with eng.connect() as c:
        before_unm = {
            (r[0], r[1])
            for r in c.execute(text("SELECT ts_code, date FROM data_quality_issue WHERE rule = 'split_unmatched'"))
        }
        before_shf = {
            (r[0], r[1])
            for r in c.execute(text("SELECT ts_code, date FROM data_quality_issue WHERE rule = 'split_date_shifted'"))
        }
        before_unrel = {
            r[0]
            for r in c.execute(text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'"))
        }

        affected_codes = [
            r[0]
            for r in c.execute(text("""
                SELECT DISTINCT ts_code FROM (
                    SELECT ts_code FROM fund_split
                    UNION
                    SELECT ts_code FROM fund WHERE fund_type = '货币型'
                    UNION
                    SELECT ts_code FROM data_quality_issue
                    WHERE rule IN ('nav_jump_without_event', 'nav_jump_after_gap',
                                   'split_date_shifted', 'split_unmatched', 'split_ratio_missing')
                ) u
                WHERE ts_code IS NOT NULL
                ORDER BY ts_code
            """))
        ]
        # Keep only codes present in fund_nav for nav_adj calculation
        nav_affected = [
            r[0]
            for r in c.execute(text("""
                SELECT DISTINCT ts_code FROM fund_nav
                WHERE ts_code = ANY(:codes)
                ORDER BY ts_code
            """), {"codes": affected_codes})
        ]
        fund_affected = [
            r[0]
            for r in c.execute(text("""
                SELECT ts_code FROM fund
                WHERE ts_code = ANY(:codes)
                ORDER BY ts_code
            """), {"codes": affected_codes})
        ]

    log.info("BEFORE data_quality_issue: %s", json.dumps(before_dq, ensure_ascii=False))
    log.info(
        "Affected funds: union=%d in_fund_nav=%d in_fund=%d",
        len(affected_codes), len(nav_affected), len(fund_affected),
    )

    # 2. Clear existing data_quality_issue ONLY for affected codes + refresh global rules after
    with eng.begin() as c:
        del_n = c.execute(
            text("DELETE FROM data_quality_issue WHERE ts_code = ANY(:codes)"),
            {"codes": affected_codes},
        ).rowcount
    log.info("Deleted %d old data_quality_issue rows for %d affected codes", del_n, len(affected_codes))

    # 3. Recalculate fund_nav_adj (v2 ONLY; v1 untouched)
    t0 = time.time()
    res_adj = calculate_nav_adj_all(codes=nav_affected, calc_version=CALC_VERSION_V2, write_issues=True)
    log.info("DONE targeted nav_adj v2 in %.1fs: %s", time.time() - t0, json.dumps(res_adj, ensure_ascii=False))

    # 4. Re-validate affected funds (in fund master) + global orphan/missing-ratio rules
    t0 = time.time()
    res_val = validate_m2_all(codes=fund_affected, calc_version=CALC_VERSION_V2, include_coverage=True)
    log.info("DONE targeted validate_m2 v2 in %.1fs: %s", time.time() - t0, json.dumps(res_val, ensure_ascii=False))

    global_ext = check_orphan_nav_codes() + check_missing_split_ratios()
    if global_ext:
        df_ext = pd.DataFrame(global_ext).drop_duplicates(["table_name", "ts_code", "date", "rule"], keep="last")
        upsert(DataQualityIssue.__table__, df_ext, ["table_name", "ts_code", "date", "rule"])
        log.info("Refreshed %d global orphan/split_ratio_missing rows", len(df_ext))

    # 5. VACUUM ANALYZE
    log.info("Running VACUUM ANALYZE on fund_nav_adj and data_quality_issue...")
    t0 = time.time()
    eng_auto = eng.execution_options(isolation_level="AUTOCOMMIT")
    with eng_auto.connect() as c:
        c.execute(text("VACUUM ANALYZE fund_nav_adj"))
        c.execute(text("VACUUM ANALYZE data_quality_issue"))
    log.info("VACUUM ANALYZE done in %.1fs", time.time() - t0)

    # 6. Capture AFTER snapshot and diffs
    after_dq = _snapshot_dq(eng)
    with eng.connect() as c:
        after_unm_rows = c.execute(text("""
            SELECT d.ts_code, f.name, f.fund_type, d.date, d.detail
            FROM data_quality_issue d
            LEFT JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'split_unmatched'
            ORDER BY d.ts_code, d.date
        """)).fetchall()
        after_shf = {
            (r[0], r[1])
            for r in c.execute(text("SELECT ts_code, date FROM data_quality_issue WHERE rule = 'split_date_shifted'"))
        }
        after_unrel = {
            r[0]
            for r in c.execute(text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'"))
        }

    after_unm = {(r[0], r[3]) for r in after_unm_rows}
    new_unm_keys = after_unm - before_unm
    removed_unm_keys = before_unm - after_unm

    log.info("AFTER data_quality_issue: %s", json.dumps(after_dq, ensure_ascii=False))
    log.info(
        "DIFF summary: split_date_shifted %d->%d (+%d/-%d), split_unmatched %d->%d (+%d/-%d), adj_unreliable %d->%d (+%d/-%d)",
        len(before_shf), len(after_shf), len(after_shf - before_shf), len(before_shf - after_shf),
        len(before_unm), len(after_unm), len(new_unm_keys), len(removed_unm_keys),
        len(before_unrel), len(after_unrel), len(after_unrel - before_unrel), len(before_unrel - after_unrel),
    )

    # Save exact diff JSON for M2-fix.md reporting
    diff_report = {
        "before_dq": before_dq,
        "after_dq": after_dq,
        "split_date_shifted": {
            "before": len(before_shf), "after": len(after_shf),
            "added": len(after_shf - before_shf), "removed": len(before_shf - after_shf),
        },
        "split_unmatched": {
            "before": len(before_unm), "after": len(after_unm),
            "added": len(new_unm_keys), "removed": len(removed_unm_keys),
        },
        "adj_unreliable": {
            "before": len(before_unrel), "after": len(after_unrel),
            "added": sorted(after_unrel - before_unrel),
            "removed": sorted(before_unrel - after_unrel),
        },
        "newly_unmatched_splits": [
            {
                "ts_code": r[0], "name": r[1], "fund_type": r[2],
                "split_date": str(r[3]), "detail": r[4],
            }
            for r in after_unm_rows
            if (r[0], r[3]) in new_unm_keys
        ],
        "removed_unmatched_splits": [
            {"ts_code": k[0], "split_date": str(k[1])} for k in sorted(removed_unm_keys)
        ],
    }
    report_path = ROOT / "logs" / f"m2_fix_diff_{day}.json"
    report_path.write_text(json.dumps(diff_report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Wrote diff report to %s (total elapsed=%.1fs)", report_path, time.time() - t_all)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
