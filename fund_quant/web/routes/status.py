"""Read-only API routes for healthcheck, Data Status telemetry & DQ sample inspection."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from ...dashboard.repo import (
    fetch_collect_task_summary,
    fetch_coverage_summary,
    fetch_db_size_pretty,
    fetch_dq_samples,
    fetch_dq_summary,
    fetch_log_summary,
    fetch_system_health,
    fetch_table_status,
)
from ...domain import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION
from ..helpers import (
    _CACHE,
    _df_records,
    _json_response,
    _parse_bool,
    _parse_date,
    _parse_int,
    cached_snapshot_meta,
)


async def api_health(request: Request) -> Response:
    return _json_response({
        "ok": True,
        "readonly": True,
        "calc_version": DEFAULT_CALC_VERSION,
        "nav_adj_version": DEFAULT_NAV_ADJ_VERSION,
    })


async def api_status(request: Request) -> Response:
    qp = request.query_params
    exact_giant = _parse_bool(qp.get("exact_giant"), False)
    refresh = _parse_bool(qp.get("refresh"), False)

    def _work():
        if refresh:
            _CACHE.clear()
        meta = cached_snapshot_meta(bypass=refresh)
        snap = _parse_date(qp.get("snapshot_date")) or (meta["snapshot_dates"][0] if meta["snapshot_dates"] else None)
        db_size = _CACHE.get_or_set("db_size", fetch_db_size_pretty, ttl=120, bypass=refresh)
        tbl_df = _CACHE.get_or_set(("tbl_status", exact_giant), lambda: fetch_table_status(exact_giant=exact_giant), ttl=120, bypass=refresh)
        cov = _CACHE.get_or_set(("cov_sum", snap), lambda: fetch_coverage_summary(snap), ttl=180, bypass=refresh)
        ct_sum, ct_fail = _CACHE.get_or_set("ct_sum", fetch_collect_task_summary, ttl=120, bypass=refresh)
        dq_sum = _CACHE.get_or_set("dq_sum", fetch_dq_summary, ttl=180, bypass=refresh)
        fl_df = _CACHE.get_or_set("fl_sum", fetch_log_summary, ttl=180, bypass=refresh)
        sys_health = _CACHE.get_or_set("sys_health", fetch_system_health, ttl=60, bypass=refresh)

        cov_clean = {k: (_df_records(v) if isinstance(v, pd.DataFrame) else v) for k, v in cov.items()}
        return {
            "snapshot_date": snap.isoformat() if snap else None,
            "exact_giant": exact_giant,
            "db_size": db_size,
            "refreshed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "system_health": sys_health,
            "tables": _df_records(tbl_df),
            "coverage": cov_clean,
            "tasks": _df_records(ct_sum),
            "failed_tasks": _df_records(ct_fail),
            "dq_summary": _df_records(dq_sum),
            "fetch_logs": _df_records(fl_df),
        }

    return _json_response(await run_in_threadpool(_work))


async def api_status_dq_samples(request: Request) -> Response:
    qp = request.query_params
    tbl = (qp.get("table_name") or "").strip() or None
    rule = (qp.get("rule") or "").strip() or None
    only_unres = _parse_bool(qp.get("only_unresolved"), True)
    limit = _parse_int(qp.get("limit"), 200, lo=10, hi=500)

    def _work():
        df = fetch_dq_samples(table_name=tbl, rule=rule, only_unresolved=only_unres, limit=limit)
        return {"items": _df_records(df), "count": len(df)}

    return _json_response(await run_in_threadpool(_work))
