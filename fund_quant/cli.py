"""Command-line entry: python -m fund_quant.cli <step> [<step> ...]"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

from .calc import nav_adj, validate_m2
from .collect import master, nav

STEP_NAMES = [
    # M1
    "calendar", "company", "funds", "managers", "m1",
    # M2
    "nav_backfill", "nav_daily", "dividends_by_date", "dividends_by_code",
    "dividends_sweep", "splits", "splits_reingest", "splits_by_code", "nav_adj", "validate_m2",
]


def _parse_codes(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    if raw.startswith("@"):
        lines = Path(raw[1:]).read_text(encoding="utf-8").splitlines()
        return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    return [c.strip() for c in raw.split(",") if c.strip()]


def _run_step(step: str, args: argparse.Namespace):
    codes = _parse_codes(args.codes)
    if step == "calendar":
        return master.collect_trade_calendar()
    if step == "company":
        return master.collect_fund_company()
    if step == "funds":
        return master.collect_fund_list()
    if step == "managers":
        return master.collect_fund_managers(
            codes=codes, retry_failed_only=args.retry_failed, force=args.force,
        )
    if step == "nav_backfill":
        kw = {"retry_failed_only": args.retry_failed, "force": args.force}
        if args.task_name:
            kw["task_name"] = args.task_name
        return nav.collect_fund_nav_backfill(codes=codes, **kw)
    if step == "nav_daily":
        dates = [d.strip() for d in args.nav_date.split(",") if d.strip()] if args.nav_date else [date.today().strftime("%Y%m%d")]
        return nav.collect_fund_nav_daily(dates, retry_failed_only=args.retry_failed, force=args.force)
    if step == "dividends_by_date":
        kw = {"retry_failed_only": args.retry_failed, "force": args.force}
        if args.start_date:
            kw["start_date"] = args.start_date
        if args.end_date:
            kw["end_date"] = args.end_date
        if args.task_name:
            kw["task_name"] = args.task_name
        return nav.collect_fund_dividends_by_date(**kw)
    if step == "dividends_by_code":
        kw = {"retry_failed_only": args.retry_failed, "force": args.force}
        if args.task_name:
            kw["task_name"] = args.task_name
        return nav.collect_fund_dividends_by_code(codes=codes, **kw)
    if step == "dividends_sweep":
        return nav.collect_fund_dividends_missing_sweep(
            retry_failed_only=args.retry_failed, force=args.force,
        )
    if step == "splits":
        return nav.collect_fund_splits_market(force=args.force)
    if step == "splits_reingest":
        return nav.reingest_fund_splits_from_raw()
    if step == "splits_by_code":
        if not codes:
            raise ValueError("splits_by_code requires --codes")
        return nav.collect_fund_splits_by_code(codes, retry_failed_only=args.retry_failed, force=args.force)
    if step == "nav_adj":
        return nav_adj.calculate_nav_adj_all(codes=codes, calc_version=args.calc_version)
    if step == "validate_m2":
        return validate_m2.validate_m2_all(codes=codes, calc_version=args.calc_version)
    raise ValueError(f"unknown step: {step}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fund_quant")
    ap.add_argument("steps", nargs="+", choices=STEP_NAMES)
    ap.add_argument("--codes", help="Comma-separated ts_codes or @path/to/file")
    ap.add_argument("--nav-date", help="Comma-separated YYYYMMDD dates for nav_daily")
    ap.add_argument("--start-date", help="YYYYMMDD start date (e.g. dividends_by_date)")
    ap.add_argument("--end-date", help="YYYYMMDD end date (e.g. dividends_by_date)")
    ap.add_argument("--retry-failed", action="store_true", help="Retry only failed keys in collect_task")
    ap.add_argument("--force", action="store_true", help="Ignore collect_task 'ok' checkpoints and rerun")
    ap.add_argument("--task-name", help="Override collect_task name (useful for isolated pilot runs)")
    ap.add_argument("--calc-version", default=nav_adj.DEFAULT_CALC_VERSION, help="calc_version for fund_nav_adj")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    steps = ["calendar", "company", "funds", "managers"] if "m1" in args.steps else args.steps
    for s in steps:
        t0 = time.time()
        res = _run_step(s, args)
        if isinstance(res, dict) and "failed" in res:
            res = {**res, "failed": res["failed"][:20], "failed_count": len(res["failed"])}
        logging.info("step %s done in %.1fs: %s", s, time.time() - t0, json.dumps(res, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
