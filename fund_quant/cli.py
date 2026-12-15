"""Command-line entry: python -m fund_quant.cli <step> [<step> ...]"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date
from pathlib import Path

from .calc import etf_premium, m3_meta, metrics, nav_adj, validate_m2
from .collect import fallback, market, master, money_yield, nav, reports
from . import scheduler

STEP_NAMES = [
    # M1
    "calendar", "company", "funds", "managers", "m1",
    # M2
    "nav_backfill", "nav_daily", "dividends_by_date", "dividends_by_code",
    "dividends_sweep", "splits", "splits_reingest", "splits_by_code", "nav_adj", "validate_m2",
    # M3 (Tushare first, then raw ingest, then AkShare, then deterministic metadata)
    "m3_share_raw", "m3_portfolio_raw", "m3_ingest_share", "m3_ingest_portfolio", "m3_rank_holdings",
    "m3_ak_market", "m3_ak_null_status", "m3_ak_fees", "m3_ak_bond", "m3_ak_industry", "m3_ak_asset",
    "m3_ak_stock_supp", "m3_fee_conflicts", "m3_meta", "m3_mgr_crosscheck",
    "m3_ak_holder_individual",
    # M4 (Tushare first, then raw ingest, then AkShare, then derived premium/discount & validation)
    "m4_ts_supp", "m4_ingest_index", "m4_ingest_shibor", "m4_ingest_etf",
    "m4_ak_rates", "m4_ak_indices", "m4_etf_daily_inc", "m4_premium", "m4_validate",
    # M5 (deterministic versioned metrics & yearly returns)
    "m5_metrics", "m5_peers",
    # M7 (scheduled incremental jobs, AkShare daily NAV fallback & money-market 7d yield)
    "nav_fallback_ak", "m7_money_yield_backfill", "m7_money_yield_daily", "m7_etf_adj_backfill",
    "sched_daily", "sched_morning", "sched_weekly", "sched_quarterly",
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
        return nav_adj.calculate_nav_adj_all(codes=codes, calc_version=args.calc_version or nav_adj.DEFAULT_CALC_VERSION)
    if step == "validate_m2":
        return validate_m2.validate_m2_all(codes=codes, calc_version=args.calc_version or nav_adj.DEFAULT_CALC_VERSION)
    if step == "m3_share_raw":
        return reports.collect_fund_share_remaining_raw(
            codes=codes, retry_failed_only=args.retry_failed, force=args.force,
        )
    if step == "m3_portfolio_raw":
        kw = {"codes": codes, "retry_failed_only": args.retry_failed, "force": args.force}
        if args.start_date:
            kw["start_date"] = args.start_date
        return reports.collect_fund_portfolio_post2014_raw(**kw)
    if step == "m3_ingest_share":
        return reports.ingest_fund_share_scale_from_raw()
    if step == "m3_ingest_portfolio":
        return reports.ingest_fund_stock_holding_from_raw(force=args.force)
    if step == "m3_rank_holdings":
        return reports.compute_stock_holding_ranks()
    if step == "m3_ak_market":
        return {
            "scale_change": reports.collect_ak_scale_change_market(force=args.force),
            "hold_structure": reports.collect_ak_hold_structure_market(force=args.force),
            "cninfo_asset": reports.collect_ak_cninfo_asset_alloc_market(force=args.force),
            "cninfo_industry": reports.collect_ak_cninfo_industry_alloc_market(
                retry_failed_only=args.retry_failed, force=args.force,
            ),
        }
    if step == "m3_ak_null_status":
        return {
            "em_overview": reports.collect_ak_null_status_overview_em(
                retry_failed_only=args.retry_failed, force=args.force,
            ),
            "xq_and_flag": reports.collect_ak_null_status_meta(
                retry_failed_only=args.retry_failed, force=args.force,
            ),
        }
    if step == "m3_ak_holder_individual":
        if not codes:
            raise ValueError("m3_ak_holder_individual requires --codes")
        return reports.collect_ak_hold_structure_individual(
            codes, force=args.force, retry_failed_only=args.retry_failed,
        )
    if step == "m3_fee_conflicts":
        return {"fee_conflict_funds": reports.detect_fee_conflicts()}
    if step == "m3_ak_fees":
        if not codes:
            raise ValueError("m3_ak_fees requires --codes")
        return reports.collect_ak_fees(codes, retry_failed_only=args.retry_failed, force=args.force)
    if step == "m3_ak_bond":
        if not codes:
            raise ValueError("m3_ak_bond requires --codes")
        yrs = [y.strip() for y in args.years.split(",") if y.strip()] if args.years else [str(date.today().year)]
        return reports.collect_ak_bond_holdings(codes, yrs, retry_failed_only=args.retry_failed, force=args.force)
    if step == "m3_ak_industry":
        if not codes:
            raise ValueError("m3_ak_industry requires --codes")
        yrs = [y.strip() for y in args.years.split(",") if y.strip()] if args.years else [str(date.today().year)]
        return reports.collect_ak_industry_alloc(codes, yrs, retry_failed_only=args.retry_failed, force=args.force)
    if step == "m3_ak_asset":
        if not codes:
            raise ValueError("m3_ak_asset requires --codes")
        dts = [d.strip() for d in args.nav_date.split(",") if d.strip()] if args.nav_date else ["20260930"]
        return reports.collect_ak_asset_alloc(codes, dts, retry_failed_only=args.retry_failed, force=args.force)
    if step == "m3_ak_stock_supp":
        if not codes:
            raise ValueError("m3_ak_stock_supp requires --codes")
        yrs = [y.strip() for y in args.years.split(",") if y.strip()] if args.years else [str(date.today().year)]
        return reports.collect_ak_stock_holdings_supplement(codes, yrs, retry_failed_only=args.retry_failed, force=args.force)
    if step == "m3_meta":
        return {
            "main_codes": m3_meta.compute_main_codes(),
            "person_keys": m3_meta.compute_person_keys(),
            "fund_history_scd2": m3_meta.sync_fund_history_scd2(),
            "code_lineage": m3_meta.build_fund_code_lineage(),
            "tushare_fees": reports.seed_tushare_operating_fees(),
        }
    if step == "m3_mgr_crosscheck":
        return reports.crosscheck_missing_managers_with_em()
    if step == "m4_ts_supp":
        return {
            "index_basic_cni": market.collect_index_basic_markets(
                retry_failed_only=args.retry_failed, force=args.force,
            ),
            "index_daily_supp": market.collect_index_daily_codes(
                codes=codes or market.EXTRA_TUSHARE_INDEX_DAILY,
                start_date=args.start_date or "19900101",
                end_date=args.end_date,
                retry_failed_only=args.retry_failed, force=args.force,
            ),
            "index_global_supp": market.collect_index_global_codes(
                start_date=args.start_date or "19900101",
                end_date=args.end_date,
                retry_failed_only=args.retry_failed, force=args.force,
            ),
            "shibor_lpr": market.collect_shibor_lpr(
                start_date=args.start_date or "20130101",
                end_date=args.end_date,
                force=args.force,
            ),
        }
    if step == "m4_ingest_index":
        return {
            "index_basic": market.ingest_index_basic_from_raw(),
            "index_daily": market.ingest_index_daily_from_raw(),
        }
    if step == "m4_ingest_shibor":
        return market.ingest_shibor_from_raw()
    if step == "m4_ingest_etf":
        return market.ingest_etf_daily_from_raw()
    if step == "m4_ak_rates":
        return market.collect_ak_gov_yield_curve(
            start_date=args.start_date or "19901219", force=args.force,
        )
    if step == "m4_ak_indices":
        return {
            "cbond_new_comp": market.collect_ak_cbond_new_composite(force=args.force),
            "ndx_sina": market.collect_ak_ndx_sina(force=args.force),
        }
    if step == "m4_etf_daily_inc":
        dates = [d.strip() for d in args.nav_date.split(",") if d.strip()] if args.nav_date else [date.today().strftime("%Y%m%d")]
        return market.collect_etf_daily_by_date(
            dates, retry_failed_only=args.retry_failed, force=args.force,
        )
    if step == "m4_premium":
        return etf_premium.calculate_etf_premium_discount(
            codes=codes, calc_version=args.calc_version or etf_premium.DEFAULT_CALC_VERSION,
        )
    if step == "m4_validate":
        return etf_premium.validate_m4_quality(
            calc_version=args.calc_version or etf_premium.DEFAULT_CALC_VERSION,
        )
    if step == "m5_metrics":
        ed = None
        if args.end_date:
            s = args.end_date.replace("-", "")
            ed = date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        return metrics.calculate_m5_metrics_all(
            end_date=ed,
            codes=codes,
            calc_version=args.calc_version or metrics.DEFAULT_CALC_VERSION,
        )
    if step == "m5_peers":
        from .db import get_engine
        from sqlalchemy import text as _sa_text
        eng = get_engine()
        ver = args.calc_version or metrics.DEFAULT_CALC_VERSION
        if args.end_date:
            s = args.end_date.replace("-", "")
            ed = date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        else:
            with eng.connect() as c:
                ed = c.execute(
                    _sa_text("SELECT max(end_date) FROM fund_metrics WHERE calc_version = :v"),
                    {"v": ver},
                ).scalar()
            if ed is None:
                raise RuntimeError(f"fund_metrics has no rows for calc_version={ver!r}")
        return metrics.update_peer_rankings(eng, end_date=ed, calc_version=ver)
    if step == "nav_fallback_ak":
        return fallback.collect_fund_nav_fallback_akshare()
    if step == "m7_money_yield_backfill":
        kw = {"retry_failed_only": args.retry_failed, "force": args.force}
        if args.task_name:
            kw["task_name"] = args.task_name
        return money_yield.collect_money_yield_backfill(codes=codes, **kw)
    if step == "m7_money_yield_daily":
        return money_yield.collect_money_yield_daily()
    if step == "m7_etf_adj_backfill":
        return market.backfill_missing_etf_adj_factors(
            min_date=args.start_date, force=args.force,
        )
    if step == "sched_daily":
        return scheduler.run_daily_update()
    if step == "sched_morning":
        return scheduler.run_morning_catchup()
    if step == "sched_weekly":
        return scheduler.run_weekly_update()
    if step == "sched_quarterly":
        return scheduler.run_quarterly_update(force=args.force)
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
    ap.add_argument("--calc-version", default=None, help="Override calc_version (nav_adj default v2; m4_premium/m5_* default v1)")
    ap.add_argument("--years", help="Comma-separated YYYY years for AkShare M3 per-year collectors")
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
