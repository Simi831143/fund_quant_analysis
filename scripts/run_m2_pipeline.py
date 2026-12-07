"""Sequential Milestone 2 full backfill, adjustment calculation, and validation runner.

Runs strictly one Tushare task at a time (<= 8 threads), writes UTF-8 logs to `logs/`,
and automatically retries any transient failed keys once per Tushare step.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from fund_quant.calc.nav_adj import CALC_VERSION_V1, calculate_nav_adj_all
from fund_quant.calc.validate_m2 import validate_m2_all
from fund_quant.collect.nav import (
    collect_fund_dividends_by_date,
    collect_fund_dividends_missing_sweep,
    collect_fund_nav_backfill,
    collect_fund_nav_daily,
    collect_fund_splits_market,
)
from fund_quant.config import ROOT
from fund_quant.db import get_engine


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


def run_step(name: str, fn) -> dict:
    log = logging.getLogger("m2_pipeline")
    t0 = time.time()
    log.info("=== START %s ===", name)
    res = fn()
    dt = time.time() - t0
    compact = {**res, "failed": res["failed"][:20]} if isinstance(res, dict) and "failed" in res else res
    log.info("=== DONE %s in %.1fs: %s ===", name, dt, json.dumps(compact, ensure_ascii=False, default=str))
    return {"name": name, "elapsed_s": round(dt, 1), "result": compact}


def main() -> int:
    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m2_backfill_{day}.log"
    setup_logging(log_path)
    log = logging.getLogger("m2_pipeline")
    log.info("M2 pipeline starting, log=%s", log_path)

    summary = []
    t_all = time.time()

    # 1. Ensure market splits are collected (skips immediately if already status='ok')
    summary.append(run_step("splits", collect_fund_splits_market))

    # 2. Full fund_nav backfill by ts_code (skips pilot/done keys), plus 1 auto-retry if any failed
    s_nav = run_step("nav_backfill", collect_fund_nav_backfill)
    summary.append(s_nav)
    if s_nav["result"].get("failed_count", 0) > 0:
        summary.append(run_step(
            "nav_backfill_retry",
            lambda: collect_fund_nav_backfill(retry_failed_only=True),
        ))

    # 3. Market-wide fund_dividend by ann_date (1998-03-27 .. today), plus 1 auto-retry
    s_div = run_step("dividends_by_date", lambda: collect_fund_dividends_by_date(start_date="19980327"))
    summary.append(s_div)
    if s_div["result"].get("failed_count", 0) > 0:
        summary.append(run_step(
            "dividends_by_date_retry",
            lambda: collect_fund_dividends_by_date(start_date="19980327", retry_failed_only=True),
        ))

    # 4. Targeted by-code sweep for any fund whose fund_nav indicates dividends yet has 0 rows in fund_dividend
    s_sweep = run_step("dividends_sweep", collect_fund_dividends_missing_sweep)
    summary.append(s_sweep)
    if s_sweep["result"].get("failed_count", 0) > 0:
        summary.append(run_step(
            "dividends_sweep_retry",
            lambda: collect_fund_dividends_missing_sweep(retry_failed_only=True),
        ))

    # 5. Verify daily incremental path on latest full trading day (2026-12-01)
    summary.append(run_step("nav_daily_20261201", lambda: collect_fund_nav_daily("20261201")))

    # 6. Compute derived fund_nav_adj for all funds
    summary.append(run_step("nav_adj_v1", lambda: calculate_nav_adj_all(calc_version=CALC_VERSION_V1)))

    # 7. Run full M2 data quality checks across all funds (clear pilot rows first so table is fresh)
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM data_quality_issue"))
    summary.append(run_step("validate_m2", lambda: validate_m2_all(calc_version=CALC_VERSION_V1)))

    total_dt = time.time() - t_all
    log.info("M2 PIPELINE COMPLETE in %.1fs (%.2fh)", total_dt, total_dt / 3600.0)
    log.info("SUMMARY: %s", json.dumps(summary, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
