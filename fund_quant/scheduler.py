"""Milestone 7 APScheduler orchestrator (`HANDOFF.md` §7 M7).

Scheduled jobs (Asia/Shanghai, strictly serialized via single-worker executor + lock so
Tushare concurrency never exceeds the 8-thread relay ceiling, §0.3):
1. `daily_update` (daily 22:00):
   - Incremental Tushare `fund_nav`, `etf_daily`, reference indices, `shibor` & daily dividends.
   - Automatic AkShare daily NAV fallback whenever Tushare token/relay is unavailable (explicitly
     persisted in `collect_task(task='m7_tushare_health', key='current')`, never silent).
   - Independent AkShare reference updates (`CBA00101.CS`, `NDX`, CN/US gov yields, money 7d yield).
   - Incremental derived updates (`fund_nav_adj` v2, `etf_premium_discount` v1, optional M5 metrics).
2. `morning_catchup` (Tue-Sat 07:30):
   - Re-runs `daily_update(as_of=today - 1)` to pick up late-night T-1 NAVs, overnight US/EU closes,
     and refresh the M5 snapshot before 09:30 A-share open.
3. `weekly_update` (Sunday 03:00):
   - `trade_calendar`, `fund_company`, `fund` (SCD2), dividends, managers, stock_basic, LPR,
     AkShare `fund_split`, M3 metadata (`main_code`, `person_key`, `fund_code_lineage`, fees),
     and recent corporate-action `nav_adj` refresh.
4. `quarterly_update` (Saturday 04:00, statutory report windows or `--force`):
   - Incremental Tushare `fund_share` & `fund_portfolio`, AkShare scale/holder/CNINFO allocations,
     holding ranks & fee conflict detection.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, BinaryIO, Callable
from zoneinfo import ZoneInfo

from apscheduler.executors.pool import ThreadPoolExecutor as APSThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .calc import etf_premium, m3_meta, metrics, nav_adj
from .collect import fallback, market, master, money_yield, nav, reports
from .collect.checkpoint import record_task_result
from .config import settings
from .db import get_engine
from .sources.tushare_client import redact_secret

log = logging.getLogger(__name__)

_JOB_LOCK = threading.Lock()
DEFAULT_DAILY_TAIL_OPEN_DAYS = 5

DAILY_TUSHARE_INDEX_CODES: tuple[str, ...] = (
    *market.REQUIRED_DOMESTIC_INDICES,
    "H11009.CSI", "H11001.CSI",
    *market.EXTRA_TUSHARE_INDEX_DAILY,
    "000011.SH", "000012.SH", "000688.SH", "000832.CSI",
    "000985.CSI", "399005.SZ", "399975.SZ", "930950.CSI",
)
DAILY_TUSHARE_GLOBAL_CODES: tuple[str, ...] = (
    "HSI", "SPX", "IXIC", "DJI",
    *market.EXTRA_TUSHARE_INDEX_GLOBAL,
    "CSX5P", "FCHI", "FTSE", "GDAXI", "N225",
)


# ---------------------------------------------------------------------------
# Pure calendar, logging & step-orchestration helpers
# ---------------------------------------------------------------------------


def is_quarterly_disclosure_window(d: date) -> bool:
    """Return True if `d` falls within statutory China mutual fund periodic report windows."""
    md = (d.month, d.day)
    return (
        ((1, 1) <= md <= (2, 5))
        or ((3, 15) <= md <= (5, 5))
        or ((7, 1) <= md <= (9, 5))
        or ((10, 1) <= md <= (11, 5))
    )


def active_report_quarter_dates(d: date) -> list[str]:
    """Return relevant quarter-end `YYYYMMDD` date(s) currently being disclosed around `d`."""
    m, y = d.month, d.year
    if m in (1, 2):
        return [f"{y - 1}1231"]
    if m in (3, 4, 5):
        return [f"{y - 1}1231", f"{y}0331"]
    if m in (6, 7, 8, 9):
        return [f"{y}0630"]
    return [f"{y}0930"]


def resolve_daily_target_dates(
    as_of: date,
    last_nav_date: date | None,
    open_dates: list[date],
    *,
    lookback_days: int = 5,
) -> list[date]:
    """Choose incremental SSE open trading dates (always includes trailing 5 open days, capped)."""
    cap = max(1, int(lookback_days))
    elig = sorted(d for d in set(open_dates) if d <= as_of)
    if not elig:
        return [as_of]
    if last_nav_date is None:
        return elig[-cap:]
    newer = [d for d in elig if d > last_nav_date]
    recent_tail = elig[-min(DEFAULT_DAILY_TAIL_OPEN_DAYS, cap, len(elig)):]
    return sorted(set(newer) | set(recent_tail))[-cap:]


def iso_week_key(d: date) -> str:
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _note_step_failures(result: dict[str, Any], step: str, summary: dict) -> None:
    failures = int(summary.get("failed_count", 0) or summary.get("tail_failed_count", 0))
    if failures or summary.get("breaker_tripped"):
        message = f"{step}: failed={failures}, breaker_tripped={bool(summary.get('breaker_tripped'))}"
        result["warnings"].append(message)
        log.warning("%s", message)


def _run_optional_step(
    result: dict[str, Any],
    step_key: str,
    fn: Callable[[], Any],
    *,
    job_label: str,
    warn_label: str,
    add_rows_to_total: bool = False,
    store_raw: bool = False,
) -> Any:
    """Execute a non-fatal step, recording step stats or a redacted warning on failure."""
    try:
        out = fn()
        if isinstance(out, dict):
            _note_step_failures(result, step_key, out)
            rows = int(out.get("rows", 0))
            if add_rows_to_total:
                result["total_rows"] = int(result.get("total_rows", 0)) + rows
            if store_raw:
                result["steps"][step_key] = out
            else:
                step_rec: dict[str, Any] = {"rows": rows}
                if "ok" in out:
                    step_rec["ok"] = out["ok"]
                result["steps"][step_key] = step_rec
        else:
            result["steps"][step_key] = out
        return out
    except Exception as exc:  # noqa: BLE001
        msg = redact_secret(f"{step_key}: {type(exc).__name__}: {exc}")[:300]
        log.warning("[%s] %s: %s", job_label, warn_label, msg)
        result["warnings"].append(msg)
        return None


def _handle_tushare_error(
    exc: Exception,
    *,
    job_name: str,
    task_name: str,
    run_key: str,
    started: datetime,
    rows_so_far: int,
    result: dict[str, Any],
    eng: Engine,
    on_degraded: Callable[[str, str], tuple[dict[str, Any] | None, str | None]] | None = None,
) -> tuple[str, str]:
    """Classify Tushare failure: fail+re-raise local errors; degrade+record outages (§0.7)."""
    cat = fallback.classify_tushare_unavailability(exc)
    safe_err = redact_secret(f"{type(exc).__name__}: {exc}")
    if cat is None:
        record_task_result(
            task_name, run_key, status="failed", rows=rows_so_far, error=safe_err[:1500],
            started_at=started, finished_at=datetime.now(timezone.utc), engine=eng,
        )
        raise exc
    result["degraded"] = True
    result["degraded_category"] = cat
    result["degraded_reason"] = safe_err
    fb_summary, fb_error = on_degraded(cat, safe_err) if on_degraded is not None else (None, None)
    if on_degraded is None:
        log.error("[%s] Tushare 不可用 (%s)，中止 Tushare 阶段: %s", job_name, cat, safe_err)
    fallback.record_tushare_degraded(
        job=job_name, category=cat, reason=safe_err,
        fallback_summary=fb_summary, fallback_error=fb_error, engine=eng,
    )
    return cat, safe_err


def _finalize_job(
    task_name: str,
    run_key: str,
    *,
    job_name: str,
    final_status: str,
    rows: int,
    summary_note: dict[str, Any],
    started: datetime,
    t0: float,
    result: dict[str, Any],
    eng: Engine,
) -> dict[str, Any]:
    result["status"] = final_status
    result["elapsed_s"] = round(time.time() - t0, 2)
    summary_note["status"] = final_status
    summary_note["elapsed_s"] = result["elapsed_s"]
    summary_note["warnings"] = result["warnings"][:5]
    record_task_result(
        task_name, run_key, status=final_status, rows=rows,
        error=json.dumps(summary_note, ensure_ascii=False),
        started_at=started, finished_at=datetime.now(timezone.utc), engine=eng,
    )
    log.info("[%s] done status=%s rows=%d elapsed=%.1fs", job_name, final_status, rows, result["elapsed_s"])
    return result


def configure_scheduler_logging(log_dir: Path | None = None) -> Path:
    """Attach stdout + rotating file logger at `<log_dir>/scheduler.log`."""
    target_dir = Path(log_dir) if log_dir is not None else settings.log_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "scheduler.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in root_logger.handlers):
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root_logger.addHandler(sh)

    target_resolved = str(log_file.resolve())
    if not any(isinstance(h, RotatingFileHandler) and str(Path(h.baseFilename).resolve()) == target_resolved for h in root_logger.handlers):
        fh = RotatingFileHandler(log_file, maxBytes=20 * 1024 * 1024, backupCount=10, encoding="utf-8")
        fh.setFormatter(fmt)
        root_logger.addHandler(fh)
    return log_file


# ---------------------------------------------------------------------------
# Job 1 & 1b: Daily 22:00 update & Tue-Sat 07:30 pre-market catch-up
# ---------------------------------------------------------------------------


def _load_open_dates_and_last_nav(engine: Engine, as_of: date) -> tuple[date | None, list[date]]:
    with engine.connect() as c:
        last_nav = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
        last_etf = c.execute(text("SELECT max(trade_date) FROM etf_daily")).scalar()
        last_synced = min(last_nav, last_etf) if (last_nav is not None and last_etf is not None) else (last_nav or last_etf)
        open_dates = [
            r[0] for r in c.execute(
                text("""
                    SELECT cal_date FROM trade_calendar
                    WHERE exchange = 'SSE' AND is_open = true
                      AND cal_date BETWEEN :d0 AND :d1
                    ORDER BY cal_date
                """),
                {"d0": as_of - timedelta(days=45), "d1": as_of},
            ).fetchall()
        ]
    return last_synced, open_dates


def _maybe_recompute_m5_metrics(eng: Engine, run_d: date, eff_min_d: date) -> dict[str, Any] | None:
    """Recompute M5 snapshot anchored to latest trading day if underlying nav_adj/money_yield updated."""
    with eng.connect() as c:
        latest_input = c.execute(text("""
            SELECT max(nav_date) FROM fund_nav_adj
            WHERE calc_version = 'v2' AND nav_date <= :as_of
        """), {"as_of": run_d}).scalar()
        if latest_input is None:
            return None
        refresh = c.execute(text("""
            SELECT coalesce((
                SELECT min(calculated_at) FROM fund_metrics
                WHERE calc_version = 'v1' AND end_date = :ed
            ) < greatest(
                (SELECT max(calculated_at) FROM fund_nav_adj
                 WHERE calc_version = 'v2' AND nav_date BETWEEN :floor AND :ed),
                (SELECT max(fetched_at) FROM fund_money_yield
                 WHERE yield_date BETWEEN :floor AND :ed)
            ), true)
        """), {"ed": latest_input, "floor": eff_min_d}).scalar()
    if not refresh:
        return None
    m5_res = metrics.calculate_m5_metrics_all(end_date=latest_input, engine=eng)
    pruned_dates: list[str] = []
    try:
        pruned_dates = list(metrics.prune_metrics_snapshots(eng, keep_recent=5, keep_month_ends=True).get("deleted", []))
    except Exception as prune_exc:  # noqa: BLE001
        log.warning("[daily_update] M5 历史快照清理告警（不影响新快照）: %s", prune_exc)
    return {
        "end_date": latest_input.isoformat(),
        "rows": int(m5_res.get("metrics_rows_upserted", 0)),
        "yearly_rows": int(m5_res.get("yearly_rows_upserted", 0)),
        "pruned_dates": pruned_dates,
    }


def run_daily_update(
    *,
    as_of: date | None = None,
    dry_run: bool = False,
    skip_derived: bool = False,
    skip_metrics: bool | None = None,
    lookback_days: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Daily 22:00 job: incremental NAV & ETF quotes, reference curves, and AkShare fallback."""
    eng = engine or get_engine()
    run_d = as_of or datetime.now(ZoneInfo(settings.tz)).date()
    run_key = run_d.isoformat()
    lb = lookback_days if lookback_days is not None else settings.sched_daily_lookback_days
    do_metrics = (not skip_metrics) if skip_metrics is not None else settings.sched_auto_recompute_metrics

    with _JOB_LOCK:
        started, t0 = datetime.now(timezone.utc), time.time()
        last_nav, open_dates = _load_open_dates_and_last_nav(eng, run_d)
        target_dates = resolve_daily_target_dates(run_d, last_nav, open_dates, lookback_days=lb)
        date_strs = [d.strftime("%Y%m%d") for d in target_dates]
        log.info("[daily_update] start as_of=%s last_nav=%s targets=%s dry_run=%s", run_key, last_nav, date_strs, dry_run)

        if dry_run:
            return {
                "job": "daily_update", "status": "dry_run", "as_of": run_key,
                "target_dates": [d.isoformat() for d in target_dates],
                "last_nav_date": last_nav.isoformat() if last_nav else None,
            }

        result: dict[str, Any] = {
            "job": "daily_update", "as_of": run_key,
            "target_dates": [d.isoformat() for d in target_dates],
            "tushare_ok": False, "degraded": False, "fallback_used": False,
            "nav_rows": 0, "etf_rows": 0, "steps": {}, "warnings": [],
        }
        affected_codes: list[str] | None = None
        nav_ts_succeeded = False
        tushare_err_cat: str | None = None
        tushare_err_msg: str | None = None

        # --- Phase 1A: Tushare primary incremental updates ---
        try:
            nav_res = nav.collect_fund_nav_daily(date_strs, force=True, workers=1, task_name="m7_daily_nav_ts")
            result["nav_rows"] = int(nav_res.get("rows", 0))
            result["steps"]["nav_tushare"] = {"ok": nav_res.get("ok", 0), "failed": nav_res.get("failed_count", 0), "rows": result["nav_rows"]}
            if nav_res.get("failed_count", 0) > 0 and nav_res.get("ok", 0) == 0:
                raise ConnectionError(f"Tushare fund_nav_daily failed for all dates: {date_strs}")
            if nav_res.get("failed_count", 0) > 0:
                result["warnings"].append(f"nav_tushare partial failures: {nav_res.get('failed', [])}")
            nav_ts_succeeded = True

            etf_res = market.collect_etf_daily_by_date(date_strs, force=True, task_name="m7_daily_etf_ts")
            result["etf_rows"] = int(etf_res.get("rows", 0))
            result["steps"]["etf_tushare"] = {"ok": etf_res.get("ok", 0), "failed": etf_res.get("failed_count", 0), "rows": result["etf_rows"]}
            if etf_res.get("failed_count", 0) > 0 and etf_res.get("ok", 0) == 0:
                raise ConnectionError(f"Tushare etf_daily failed for all dates: {date_strs}")
            if etf_res.get("failed_count", 0) > 0:
                result["warnings"].append(f"etf_tushare partial failures: {etf_res.get('failed', [])}")

            inc_start = (min(target_dates) - timedelta(days=7)).strftime("%Y%m%d")
            inc_end = run_d.strftime("%Y%m%d")
            div_start = (min(target_dates) - timedelta(days=5)).strftime("%Y%m%d")
            ref_calls = (
                ("index_daily", "index_rows", market.collect_index_daily_codes(DAILY_TUSHARE_INDEX_CODES, start_date=inc_start, end_date=inc_end, force=True, task_name="m7_daily_idx_ts")),
                ("index_global", "global_rows", market.collect_index_global_codes(DAILY_TUSHARE_GLOBAL_CODES, start_date=inc_start, end_date=inc_end, force=True, task_name="m7_daily_glb_ts")),
                ("shibor", "shibor_rows", market.collect_shibor(start_date=inc_start, end_date=inc_end, force=True, task_name="m7_daily_shibor_ts")),
                ("dividends", "dividend_rows", nav.collect_fund_dividends_by_date(start_date=div_start, end_date=inc_end, force=True, task_name="m7_daily_div_ts")),
            )
            ref_summary: dict[str, int] = {}
            for label, row_key, sub_r in ref_calls:
                if sub_r.get("failed_count", 0) > 0:
                    result["warnings"].append(f"{label} failed={sub_r.get('failed_count')}")
                ref_summary[row_key] = int(sub_r.get("rows", 0))
            result["steps"]["ref_tushare"] = ref_summary

            result["tushare_ok"] = True
            fallback.record_tushare_ok(
                job="daily_update", rows=result["nav_rows"] + result["etf_rows"],
                note=f"targets={','.join(date_strs)}", engine=eng,
            )
        except Exception as exc:  # noqa: BLE001
            def _on_daily_degraded(cat: str, safe_err: str) -> tuple[dict[str, Any] | None, str | None]:
                nonlocal affected_codes
                if cat == "auth":
                    log.error("[daily_update] Tushare token 失效，立即停止剩余 Tushare 调用并自动降级至 AkShare 净值采集: %s", safe_err)
                else:
                    log.warning("[daily_update] Tushare 不可用 (%s)，立即停止剩余 Tushare 调用并自动降级至 AkShare 净值采集: %s", cat, safe_err)
                if nav_ts_succeeded:
                    result["warnings"].append("Tushare NAV 已完成，但后续场内/指数阶段触发降级")
                    return None, None
                try:
                    fb_summary = fallback.collect_fund_nav_fallback_akshare(run_key=run_key, engine=eng)
                    result["fallback_used"] = True
                    result["nav_rows"] = int(fb_summary.get("rows", 0))
                    affected_codes = list(fb_summary.get("affected_codes", []))
                    result["steps"]["nav_fallback_akshare"] = {k: v for k, v in fb_summary.items() if k != "affected_codes"}
                    return fb_summary, None
                except Exception as fb_exc:  # noqa: BLE001
                    fb_error = redact_secret(f"{type(fb_exc).__name__}: {fb_exc}")
                    log.error("[daily_update] AkShare 降级采集同样失败: %s", fb_error)
                    result["steps"]["nav_fallback_akshare"] = {"error": fb_error}
                    return None, fb_error

            tushare_err_cat, tushare_err_msg = _handle_tushare_error(
                exc, job_name="daily_update", task_name=fallback.SCHED_DAILY_TASK,
                run_key=run_key, started=started, rows_so_far=result["nav_rows"],
                result=result, eng=eng, on_degraded=_on_daily_degraded,
            )

        # --- Phase 1B: Independent AkShare reference indices, yield curves & money-market 7d yields ---
        ak_ref_start = (run_d - timedelta(days=90)).strftime("%Y%m%d")
        for step_key, fn in (
            ("ak_cbond", lambda: market.collect_ak_cbond_new_composite(use_cached_raw=False, force=True, task_name="m7_daily_ak_cbond")),
            ("ak_ndx", lambda: market.collect_ak_ndx_sina(use_cached_raw=False, force=True, task_name="m7_daily_ak_ndx")),
            ("ak_gov_yield", lambda: market.collect_ak_gov_yield_curve(start_date=ak_ref_start, use_cached_raw=False, force=True, task_name="m7_daily_ak_gov_yield")),
            ("ak_money_yield", lambda: money_yield.collect_money_yield_daily(engine=eng)),
        ):
            _run_optional_step(result, step_key, fn, job_label="daily_update", warn_label="非核心 AkShare 参考数据更新告警")

        # --- Phase 1C: Derived calculations (nav_adj v2, etf_premium_discount v1, optional M5 metrics) ---
        eff_min_d = min(target_dates)
        fb_dates = (result["steps"].get("nav_fallback_akshare") or {}).get("dates") or []
        if fb_dates:
            eff_min_d = min(eff_min_d, *(date.fromisoformat(ds) for ds in fb_dates))
        if not skip_derived and (result["nav_rows"] > 0 or result["etf_rows"] > 0):
            _run_optional_step(
                result, "nav_adj_v2",
                lambda: fallback.extend_nav_adj_incremental(codes=affected_codes, min_date=eff_min_d, write_issues=not result["degraded"], engine=eng),
                job_label="daily_update", warn_label="复权净值增量重算失败", store_raw=True,
            )
            _run_optional_step(
                result, "etf_premium_v1",
                lambda: etf_premium.calculate_etf_premium_discount(min_date=eff_min_d, engine=eng),
                job_label="daily_update", warn_label="场内折溢价重算失败", store_raw=True,
            )
        if not skip_derived and do_metrics:
            m5_out = _run_optional_step(
                result, "m5_metrics",
                lambda: _maybe_recompute_m5_metrics(eng, run_d, eff_min_d),
                job_label="daily_update", warn_label="M5 指标快照重算失败", store_raw=True,
            )
            if m5_out is None:
                result["steps"].pop("m5_metrics", None)

        if result["tushare_ok"] and not result["warnings"]:
            final_status = "ok"
        elif result["tushare_ok"] or result["fallback_used"] or nav_ts_succeeded:
            final_status = "degraded"
        else:
            final_status = "failed"
        return _finalize_job(
            fallback.SCHED_DAILY_TASK, run_key, job_name="daily_update",
            final_status=final_status, rows=result["nav_rows"] + result["etf_rows"],
            summary_note={
                "tushare_ok": result["tushare_ok"], "fallback_used": result["fallback_used"],
                "degraded_category": tushare_err_cat, "degraded_reason": (tushare_err_msg or "")[:300] or None,
                "nav_rows": result["nav_rows"], "etf_rows": result["etf_rows"],
            },
            started=started, t0=t0, result=result, eng=eng,
        )


def run_morning_catchup(
    *,
    as_of: date | None = None,
    dry_run: bool = False,
    skip_derived: bool = False,
    skip_metrics: bool | None = None,
    lookback_days: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Pre-market catch-up job (Tue-Sat 07:30): completes T-1 late-night NAVs & overseas closes."""
    target_as_of = as_of if as_of is not None else (datetime.now(ZoneInfo(settings.tz)).date() - timedelta(days=1))
    return run_daily_update(
        as_of=target_as_of, dry_run=dry_run, skip_derived=skip_derived,
        skip_metrics=skip_metrics, lookback_days=lookback_days, engine=engine,
    )


# ---------------------------------------------------------------------------
# Job 2: Weekly update (dividends, splits, managers, stock_basic, LPR, SCD2)
# ---------------------------------------------------------------------------


def _recompute_recent_corp_actions_nav_adj(eng: Engine, run_d: date) -> dict[str, int]:
    d_cut, a_cut = run_d - timedelta(days=30), run_d - timedelta(days=14)
    with eng.connect() as c:
        div_codes = {
            r[0] for r in c.execute(text("""
                SELECT DISTINCT ts_code FROM fund_dividend
                WHERE COALESCE(div_proc, '实施') = '实施'
                  AND (COALESCE(net_ex_date, ex_date) >= :dc OR ann_date >= :ac)
            """), {"dc": d_cut, "ac": a_cut}).fetchall()
        }
        sp_codes = {
            r[0] for r in c.execute(text("SELECT DISTINCT ts_code FROM fund_split WHERE split_date >= :dc"), {"dc": d_cut}).fetchall()
        }
    corp_codes = sorted(div_codes | sp_codes)
    if not corp_codes:
        return {"funds": 0, "rows": 0}
    adj_res = nav_adj.calculate_nav_adj_all(codes=corp_codes, calc_version=nav_adj.DEFAULT_CALC_VERSION)
    return {"funds": len(corp_codes), "rows": int(adj_res.get("rows", 0)) if isinstance(adj_res, dict) else 0}


def run_weekly_update(
    *,
    as_of: date | None = None,
    dry_run: bool = False,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Weekly job (Sun 03:00): dividends, splits, managers, fund list (SCD2) & derived metadata."""
    eng = engine or get_engine()
    run_d = as_of or datetime.now(ZoneInfo(settings.tz)).date()
    run_key = iso_week_key(run_d)
    win_start, win_end = (run_d - timedelta(days=14)).strftime("%Y%m%d"), run_d.strftime("%Y%m%d")

    with _JOB_LOCK:
        started, t0 = datetime.now(timezone.utc), time.time()
        log.info("[weekly_update] start key=%s window=%s..%s dry_run=%s", run_key, win_start, win_end, dry_run)
        if dry_run:
            return {"job": "weekly_update", "status": "dry_run", "key": run_key, "window": f"{win_start}..{win_end}"}

        result: dict[str, Any] = {
            "job": "weekly_update", "key": run_key, "tushare_ok": False,
            "degraded": False, "total_rows": 0, "steps": {}, "warnings": [],
        }

        # Phase 2A: Tushare master + dividends + managers + stock_basic + LPR
        try:
            n_cal = master.collect_trade_calendar()
            n_co = master.collect_fund_company()
            n_fund = master.collect_fund_list(record_history=True)
            div_res = nav.collect_fund_dividends_by_date(start_date=win_start, end_date=win_end, force=True, task_name="m7_weekly_div_ts")
            _note_step_failures(result, "dividends", div_res)
            n_mgr = master.collect_fund_managers_incremental(start_date=win_start, end_date=win_end)
            n_stk = _run_optional_step(result, "stock_basic", lambda: master.collect_stock_basic(include_hk=True), job_label="weekly_update", warn_label="股票名称字典更新告警") or 0
            lpr_start = (run_d - timedelta(days=90)).strftime("%Y%m%d")
            lpr_res = _run_optional_step(result, "lpr", lambda: market.collect_shibor_lpr(start_date=lpr_start, end_date=win_end, force=True, task_name="m7_weekly_lpr_ts"), job_label="weekly_update", warn_label="LPR 更新告警")
            n_lpr = int(lpr_res.get("rows", 0)) if isinstance(lpr_res, dict) else 0
            result["steps"].pop("stock_basic", None)
            result["steps"].pop("lpr", None)

            n_div = int(div_res.get("rows", 0))
            result["steps"]["tushare"] = {
                "calendar": n_cal, "company": n_co, "funds_scd2": n_fund,
                "dividends": n_div, "managers": n_mgr, "stock_basic": int(n_stk), "lpr": n_lpr,
            }
            result["total_rows"] += n_cal + n_co + n_fund + n_div + n_mgr + int(n_stk) + n_lpr
            result["tushare_ok"] = True
            fallback.record_tushare_ok(job="weekly_update", rows=result["total_rows"], note=f"week={run_key}", engine=eng)
        except Exception as exc:  # noqa: BLE001
            _handle_tushare_error(
                exc, job_name="weekly_update", task_name=fallback.SCHED_WEEKLY_TASK,
                run_key=run_key, started=started, rows_so_far=result["total_rows"],
                result=result, eng=eng,
            )

        # Phase 2B & 2C: AkShare splits, deterministic M3 metadata, and recent corp-action nav_adj
        _run_optional_step(
            result, "splits_akshare",
            lambda: nav.collect_fund_splits_market(force=True, task_name="m7_weekly_split_ak"),
            job_label="weekly_update", warn_label="AkShare 拆分更新告警", add_rows_to_total=True,
        )
        _run_optional_step(
            result, "m3_meta",
            lambda: {
                "main_codes": m3_meta.compute_main_codes(eng),
                "person_keys": m3_meta.compute_person_keys(eng),
                "code_lineage": m3_meta.build_fund_code_lineage(eng),
                "tushare_fees": reports.seed_tushare_operating_fees(eng),
            },
            job_label="weekly_update", warn_label="M3 元数据重算告警", store_raw=True,
        )
        _run_optional_step(
            result, "nav_adj_corp_actions",
            lambda: _recompute_recent_corp_actions_nav_adj(eng, run_d),
            job_label="weekly_update", warn_label="近期分红/拆分基金复权重算告警", store_raw=True,
        )

        final_status = "ok" if result["tushare_ok"] and not result["warnings"] else "degraded"
        return _finalize_job(
            fallback.SCHED_WEEKLY_TASK, run_key, job_name="weekly_update",
            final_status=final_status, rows=result["total_rows"],
            summary_note={"tushare_ok": result["tushare_ok"], "degraded_reason": result.get("degraded_reason")},
            started=started, t0=t0, result=result, eng=eng,
        )


# ---------------------------------------------------------------------------
# Job 3: Quarterly disclosure-window weekly update (holdings, scale, alloc)
# ---------------------------------------------------------------------------


def run_quarterly_update(
    *,
    as_of: date | None = None,
    force: bool = False,
    dry_run: bool = False,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Quarterly disclosure-window job (Sat 04:00): holdings, share scale, and allocations."""
    eng = engine or get_engine()
    run_d = as_of or datetime.now(ZoneInfo(settings.tz)).date()
    run_key = iso_week_key(run_d)
    in_window = is_quarterly_disclosure_window(run_d)
    quarters = active_report_quarter_dates(run_d)

    with _JOB_LOCK:
        started, t0 = datetime.now(timezone.utc), time.time()
        if not in_window and not force:
            log.info("[quarterly_update] skip key=%s (%s 不在定期报告披露期内)", run_key, run_d.isoformat())
            if not dry_run:
                record_task_result(
                    fallback.SCHED_QUARTERLY_TASK, run_key, status="skipped", rows=0,
                    error=json.dumps({"status": "skipped", "reason": "outside_disclosure_window", "as_of": run_d.isoformat()}, ensure_ascii=False),
                    started_at=started, finished_at=datetime.now(timezone.utc), engine=eng,
                )
            return {"job": "quarterly_update", "status": "skipped", "key": run_key, "as_of": run_d.isoformat(), "in_window": False, "quarters": quarters}

        log.info("[quarterly_update] start key=%s as_of=%s in_window=%s force=%s quarters=%s dry_run=%s", run_key, run_d.isoformat(), in_window, force, quarters, dry_run)
        if dry_run:
            return {"job": "quarterly_update", "status": "dry_run", "key": run_key, "as_of": run_d.isoformat(), "in_window": in_window, "quarters": quarters}

        result: dict[str, Any] = {
            "job": "quarterly_update", "key": run_key, "quarters": quarters,
            "tushare_ok": False, "degraded": False, "total_rows": 0, "steps": {}, "warnings": [],
        }

        q_start, q_end = (run_d - timedelta(days=45)).strftime("%Y%m%d"), run_d.strftime("%Y%m%d")
        try:
            ts_q = reports.collect_quarterly_tushare_incremental(start_date=q_start, end_date=q_end, force=True)
            _note_step_failures(result, "share", ts_q["share"])
            _note_step_failures(result, "portfolio", ts_q["portfolio"])
            sh_rows, pf_rows = int(ts_q["share"].get("rows", 0)), int(ts_q["portfolio"].get("rows", 0))
            result["steps"]["tushare_quarterly"] = {"share_rows": sh_rows, "portfolio_rows": pf_rows}
            result["total_rows"] += sh_rows + pf_rows
            if pf_rows > 0:
                result["steps"]["rank_holdings"] = reports.compute_stock_holding_ranks(eng)
            result["tushare_ok"] = True
            fallback.record_tushare_ok(job="quarterly_update", rows=sh_rows + pf_rows, note=f"quarters={','.join(quarters)}", engine=eng)
        except Exception as exc:  # noqa: BLE001
            _handle_tushare_error(
                exc, job_name="quarterly_update", task_name=fallback.SCHED_QUARTERLY_TASK,
                run_key=run_key, started=started, rows_so_far=result["total_rows"],
                result=result, eng=eng,
            )

        for step_key, fn in (
            ("ak_scale_market", lambda: reports.collect_ak_scale_change_market(force=True)),
            ("ak_holder_market", lambda: reports.collect_ak_hold_structure_market(force=True)),
            ("ak_cninfo_asset", lambda: reports.collect_ak_cninfo_asset_alloc_market(use_cached_raw=False, force=True)),
            ("ak_cninfo_industry", lambda: reports.collect_ak_cninfo_industry_alloc_market(quarter_dates=quarters, force=True)),
        ):
            _run_optional_step(result, step_key, fn, job_label="quarterly_update", warn_label="AkShare 定期报告汇总告警", add_rows_to_total=True)

        _run_optional_step(result, "fee_conflicts", lambda: reports.detect_fee_conflicts(eng), job_label="quarterly_update", warn_label="费率冲突检测告警", store_raw=True)

        final_status = "ok" if result["tushare_ok"] and not result["warnings"] else "degraded"
        return _finalize_job(
            fallback.SCHED_QUARTERLY_TASK, run_key, job_name="quarterly_update",
            final_status=final_status, rows=result["total_rows"],
            summary_note={"tushare_ok": result["tushare_ok"], "quarters": quarters, "degraded_reason": result.get("degraded_reason")},
            started=started, t0=t0, result=result, eng=eng,
        )


# ---------------------------------------------------------------------------
# OS PID lock, APScheduler builder & daemon CLI
# ---------------------------------------------------------------------------


def _acquire_pid_lock(log_dir: Path | None = None) -> tuple[BinaryIO, Path]:
    """Acquire an exclusive non-blocking OS lock on `<log_dir>/scheduler.pid` to prevent duplicate daemons."""
    target_dir = Path(log_dir) if log_dir is not None else settings.log_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    lock_path = target_dir / "scheduler.pid"
    fh = open(lock_path, "a+b")
    try:
        fh.seek(0)
        if fh.read(1) == b"":
            fh.write(b" ")
            fh.flush()
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n".encode("ascii"))
        fh.flush()
        return fh, lock_path
    except OSError as exc:
        fh.close()
        raise RuntimeError(f"Another fund_quant.scheduler daemon is already running (lock={lock_path})") from exc


def _release_pid_lock(fh: BinaryIO | None) -> None:
    if fh is None:
        return
    try:
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            fh.close()
        except OSError:
            pass


def build_scheduler(
    *,
    blocking: bool = True,
    tz_name: str | None = None,
    daily_hour: int | None = None,
    daily_minute: int | None = None,
    morning_day: str | None = None,
    morning_hour: int | None = None,
    morning_minute: int | None = None,
    weekly_day: str | None = None,
    weekly_hour: int | None = None,
    quarterly_day: str | None = None,
    quarterly_hour: int | None = None,
) -> BlockingScheduler | BackgroundScheduler:
    """Create and configure the APScheduler instance with all 4 serialized M7 cron jobs."""
    tz = ZoneInfo(tz_name or settings.tz)
    d_hr = settings.sched_daily_hour if daily_hour is None else daily_hour
    d_min = settings.sched_daily_minute if daily_minute is None else daily_minute
    m_day = settings.sched_morning_day if morning_day is None else morning_day
    m_hr = settings.sched_morning_hour if morning_hour is None else morning_hour
    m_min = settings.sched_morning_minute if morning_minute is None else morning_minute
    w_day = settings.sched_weekly_day if weekly_day is None else weekly_day
    w_hr = settings.sched_weekly_hour if weekly_hour is None else weekly_hour
    q_day = settings.sched_quarterly_day if quarterly_day is None else quarterly_day
    q_hr = settings.sched_quarterly_hour if quarterly_hour is None else quarterly_hour

    cls = BlockingScheduler if blocking else BackgroundScheduler
    sched = cls(
        timezone=tz,
        executors={"default": APSThreadPoolExecutor(max_workers=1)},
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600},
    )
    job_specs = (
        ("daily_update", run_daily_update, CronTrigger(hour=d_hr, minute=d_min, timezone=tz), "每日增量更新（净值/场内行情/指数/分红/降级AkShare）"),
        ("morning_catchup", run_morning_catchup, CronTrigger(day_of_week=m_day, hour=m_hr, minute=m_min, timezone=tz), "盘前补全（补齐昨晚晚发净值/海外指数/M5快照）"),
        ("weekly_update", run_weekly_update, CronTrigger(day_of_week=w_day, hour=w_hr, minute=0, timezone=tz), "每周基础更新（分红/拆分/经理/股票名/LPR/基金列表SCD2）"),
        ("quarterly_update", run_quarterly_update, CronTrigger(day_of_week=q_day, hour=q_hr, minute=0, timezone=tz), "季报披露期每周更新（持仓/规模/配置）"),
    )
    for jid, fn, trig, name in job_specs:
        sched.add_job(fn, trigger=trig, id=jid, name=name, max_instances=1, coalesce=True, replace_existing=True)
    return sched


def describe_jobs(sched: BlockingScheduler | BackgroundScheduler) -> list[dict[str, str]]:
    return [
        {"id": job.id, "name": job.name, "trigger": str(job.trigger), "max_instances": str(getattr(job, "max_instances", 1))}
        for job in sched.get_jobs()
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fund_quant.scheduler", description="M7 APScheduler data pipeline daemon")
    ap.add_argument("--run-now", choices=("daily", "morning", "weekly", "quarterly"), help="Execute one scheduled job immediately and exit")
    ap.add_argument("--list-jobs", action="store_true", help="Print registered cron jobs and exit")
    ap.add_argument("--dry-run", action="store_true", help="Plan target dates/windows without calling APIs or writing DB")
    ap.add_argument("--force", action="store_true", help="Force quarterly job even outside statutory disclosure windows")
    ap.add_argument("--skip-derived", action="store_true", help="Skip derived nav_adj/premium/metrics recomputation in daily job")
    ap.add_argument("--skip-metrics", action="store_true", help="Skip M5 fund_metrics snapshot recomputation in daily job")
    ap.add_argument("--as-of", help="Override reference date YYYY-MM-DD for --run-now")
    args = ap.parse_args(argv)

    log_file = configure_scheduler_logging()

    if args.list_jobs:
        print(json.dumps(describe_jobs(build_scheduler(blocking=False)), ensure_ascii=False, indent=2))
        return 0

    if args.run_now:
        as_of_d = date.fromisoformat(args.as_of) if args.as_of else None
        runners = {
            "daily": lambda: run_daily_update(as_of=as_of_d, dry_run=args.dry_run, skip_derived=args.skip_derived, skip_metrics=True if args.skip_metrics else None),
            "morning": lambda: run_morning_catchup(as_of=as_of_d, dry_run=args.dry_run, skip_derived=args.skip_derived, skip_metrics=True if args.skip_metrics else None),
            "weekly": lambda: run_weekly_update(as_of=as_of_d, dry_run=args.dry_run),
            "quarterly": lambda: run_quarterly_update(as_of=as_of_d, force=args.force, dry_run=args.dry_run),
        }
        res = runners[args.run_now]()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res.get("status") != "failed" else 1

    try:
        lock_fh, lock_path = _acquire_pid_lock()
    except RuntimeError as exc:
        log.error("%s", exc)
        return 1

    sched = build_scheduler(blocking=True)
    log.info("APScheduler 启动中 (pid=%d, lock=%s, tz=%s, log=%s), 已注册任务: %s", os.getpid(), lock_path, settings.tz, log_file, describe_jobs(sched))

    def _shutdown(signum, _frame):
        log.info("收到信号 %s，正在优雅停止 APScheduler...", signum)
        sched.shutdown(wait=False)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _shutdown)
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("APScheduler 已停止。")
    finally:
        _release_pid_lock(lock_fh)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
