"""M4 end-to-end runner: Tushare supplements -> raw bulk ingest -> AkShare supplements -> derived & QC.

Follows HANDOFF §0 strictly:
1. Tushare supplemental queries run FIRST (single active Tushare task, immediate abort on
   TushareFatalError such as expired token or missing permission).
2. Local pre-archived raw `.json.gz` files (`index_basic`, `index_daily`, `index_global`,
   `shibor`, `shibor_lpr`, `fund_daily`, `fund_adj`) are bulk-ingested via PostgreSQL COPY.
3. AkShare supplemental queries (`bond_zh_us_yield_em`, `bond_new_composite_index_cbond`,
   `index_us_daily_sina(.NDX)`) run AFTER Tushare completes (reusing today's cached raw archives
   when params match exactly).
4. Derived `etf_premium_discount` (`calc_version='v1'`) and idempotent M4 quality checks run last.

Usage:
    python -X utf8 scripts/run_m4.py
    python -X utf8 scripts/run_m4.py --skip-etf-ingest   # rerun derived/indices only
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from fund_quant.calc.etf_premium import (
    DEFAULT_CALC_VERSION,
    calculate_etf_premium_discount,
    validate_m4_quality,
)
from fund_quant.collect import market
from fund_quant.exceptions import TushareFatalError

ROOT = Path(__file__).resolve().parent.parent


def _compact(res: dict) -> dict:
    if isinstance(res, dict) and "failed" in res:
        return {**res, "failed_count": len(res["failed"]), "failed": res["failed"][:20]}
    return res


def _setup_logging(log_path: Path) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    fh = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)
    return logging.getLogger("run_m4")


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Milestone 4 collection, ingest, derived calc & QC")
    ap.add_argument("--force", action="store_true", help="Ignore collect_task 'ok' checkpoints")
    ap.add_argument("--skip-tushare-live", action="store_true", help="Skip supplemental live Tushare fetches")
    ap.add_argument("--skip-etf-ingest", action="store_true", help="Skip bulk etf_daily raw ingest")
    ap.add_argument("--skip-akshare", action="store_true", help="Skip AkShare supplemental fetches")
    ap.add_argument("--calc-version", default=DEFAULT_CALC_VERSION, help="calc_version for etf_premium_discount")
    args = ap.parse_args()

    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m4_run_{day}.log"
    summary_path = ROOT / "logs" / f"m4_summary_{day}.json"
    log = _setup_logging(log_path)

    t0_all = time.time()
    summary: dict = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "calc_version": args.calc_version,
        "steps": {},
    }

    def _run(name: str, fn):
        t0 = time.time()
        log.info("=== Step [%s] start ===", name)
        out = fn()
        elapsed = round(time.time() - t0, 1)
        compact = _compact(out)
        summary["steps"][name] = {"elapsed_s": elapsed, "result": compact}
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        log.info("=== Step [%s] done in %.1fs: %s ===", name, elapsed, json.dumps(compact, ensure_ascii=False, default=str))
        return out

    try:
        # 1. Tushare supplemental live fetches FIRST (HANDOFF §0.7)
        if not args.skip_tushare_live:
            _run("ts_index_basic_cni", lambda: market.collect_index_basic_markets(force=args.force))
            _run("ts_index_daily_supp", lambda: market.collect_index_daily_codes(force=args.force))
            _run("ts_index_global_supp", lambda: market.collect_index_global_codes(force=args.force))
            _run("ts_shibor_lpr", lambda: market.collect_shibor_lpr(force=args.force))

        # 2. Local Tushare raw archive bulk ingest (idempotent, zero network)
        _run("ingest_index_basic", market.ingest_index_basic_from_raw)
        _run("ingest_index_daily", market.ingest_index_daily_from_raw)
        _run("ingest_shibor", market.ingest_shibor_from_raw)
        if not args.skip_etf_ingest:
            _run("ingest_etf_daily", market.ingest_etf_daily_from_raw)

        # 3. AkShare supplemental fetches AFTER Tushare (§0.7)
        if not args.skip_akshare:
            _run("ak_gov_yield_curve", lambda: market.collect_ak_gov_yield_curve(force=args.force))
            _run("ak_cbond_new_comp", lambda: market.collect_ak_cbond_new_composite(force=args.force))
            _run("ak_ndx_sina", lambda: market.collect_ak_ndx_sina(force=args.force))

        # 4. Derived table `etf_premium_discount` & M4 quality checks
        _run("calc_etf_premium_discount", lambda: calculate_etf_premium_discount(calc_version=args.calc_version))
        _run("validate_m4_quality", lambda: validate_m4_quality(calc_version=args.calc_version))

        summary["status"] = "ok"
        summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        log.info("M4 RUN SUCCEEDED in %.1fs | summary=%s", summary["elapsed_s"], summary_path)
        return 0

    except TushareFatalError as exc:
        log.error("Tushare token 失效或无权限，立即中止 M4: %s", exc)
        summary["status"] = "tushare_fatal"
        summary["error"] = str(exc)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
