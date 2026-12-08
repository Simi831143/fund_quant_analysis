"""Milestone 3 Tushare runner (strictly ONE Tushare task at a time, <= 8 threads).

Sequence (per HANDOFF §0.7 — Tushare FIRST within M3):
1. `m3_fund_share_batch`: fetch remaining 3,272 funds of `fund_share` (20/batch, skips 30,322 already ok).
2. `m3_fund_portfolio_batch`: fetch `fund_portfolio` (start_date=20141231, 10/batch non-money,
   50/batch money, auto-bisects on relay offset cap `<= 100000`).
3. Auto-retry transient non-fatal failures once (never retries TushareAuthError/TusharePermissionError).
4. Bulk-ingest local raw archives into `fund_share_scale` (+ merge `fund_nav.net_asset`)
   and `fund_stock_holding` (+ compute deterministic `rank` and `is_top10`).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from fund_quant.collect.reports import (
    collect_fund_portfolio_post2014_raw,
    collect_fund_share_remaining_raw,
    ingest_fund_share_scale_from_raw,
    ingest_fund_stock_holding_from_raw,
)
from fund_quant.config import ROOT, settings
from fund_quant.exceptions import TushareAuthError, TushareFatalError, TusharePermissionError


def _setup_logging(log_path: Path) -> logging.Logger:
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
    return logging.getLogger("run_m3_tushare")


def main() -> int:
    ap = argparse.ArgumentParser(description="M3 Tushare raw collection + bulk DB ingest")
    ap.add_argument("--raw-only", action="store_true", help="Only fetch Tushare raw files, skip DB ingest")
    ap.add_argument("--ingest-only", action="store_true", help="Skip Tushare fetch, ingest local raw files")
    ap.add_argument("--workers", type=int, default=settings.tushare_workers)
    args = ap.parse_args()

    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m3_tushare_{day}.log"
    summary_path = ROOT / "logs" / f"m3_tushare_summary_{day}.json"
    log = _setup_logging(log_path)
    t0_all = time.time()
    summary: dict = {"started_at": datetime.now().isoformat(timespec="seconds"), "steps": {}}

    try:
        if not args.ingest_only:
            log.info("=== Step 1: Tushare fund_share remaining (workers=%d) ===", args.workers)
            t0 = time.time()
            r_sh = collect_fund_share_remaining_raw(workers=args.workers)
            if r_sh["failed_count"] > 0:
                log.info("Retrying %d failed fund_share batches ...", r_sh["failed_count"])
                r_sh_r = collect_fund_share_remaining_raw(workers=args.workers, retry_failed_only=True)
                r_sh["retry"] = {k: v for k, v in r_sh_r.items() if k != "failed"}
                r_sh["failed_after_retry"] = r_sh_r["failed_count"]
            summary["steps"]["m3_fund_share_batch"] = {
                "elapsed_s": round(time.time() - t0, 1),
                **{k: v for k, v in r_sh.items() if k != "failed"},
                "failed_sample": r_sh.get("failed", [])[:20],
            }
            log.info("=== Step 1 DONE in %.1fs: %s ===", time.time() - t0,
                     json.dumps(summary["steps"]["m3_fund_share_batch"], ensure_ascii=False))

            log.info("=== Step 2: Tushare fund_portfolio post-2014 (workers=%d) ===", args.workers)
            t0 = time.time()
            r_pf = collect_fund_portfolio_post2014_raw(workers=args.workers)
            if r_pf["failed_count"] > 0:
                log.info("Retrying %d failed fund_portfolio batches ...", r_pf["failed_count"])
                r_pf_r = collect_fund_portfolio_post2014_raw(workers=args.workers, retry_failed_only=True)
                r_pf["retry"] = {k: v for k, v in r_pf_r.items() if k != "failed"}
                r_pf["failed_after_retry"] = r_pf_r["failed_count"]
            summary["steps"]["m3_fund_portfolio_batch"] = {
                "elapsed_s": round(time.time() - t0, 1),
                **{k: v for k, v in r_pf.items() if k != "failed"},
                "failed_sample": r_pf.get("failed", [])[:20],
            }
            log.info("=== Step 2 DONE in %.1fs: %s ===", time.time() - t0,
                     json.dumps(summary["steps"]["m3_fund_portfolio_batch"], ensure_ascii=False))

        if not args.raw_only:
            log.info("=== Step 3: Bulk ingest fund_share_scale + merge fund_nav.net_asset ===")
            summary["steps"]["ingest_fund_share_scale"] = ingest_fund_share_scale_from_raw()

            log.info("=== Step 4: Bulk ingest fund_stock_holding + compute rank/is_top10 ===")
            summary["steps"]["ingest_fund_stock_holding"] = ingest_fund_stock_holding_from_raw()

    except TushareAuthError as exc:
        log.error("Tushare token 失效，M3 Tushare 任务已熔断中止，请续期后重跑同一命令续传: %s", exc)
        summary["aborted"] = "TushareAuthError"
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return 10
    except TusharePermissionError as exc:
        log.error("Tushare 没有接口权限，M3 Tushare 任务已中止: %s", exc)
        summary["aborted"] = "TusharePermissionError"
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return 11
    except TushareFatalError as exc:
        log.error("Tushare 不可恢复错误，M3 Tushare 任务已中止: %s", exc)
        summary["aborted"] = type(exc).__name__
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return 12

    summary["elapsed_s"] = round(time.time() - t0_all, 1)
    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("=== M3 TUSHARE PIPELINE DONE in %.1fs (%.2fh) -> %s ===",
             summary["elapsed_s"], summary["elapsed_s"] / 3600.0, summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
