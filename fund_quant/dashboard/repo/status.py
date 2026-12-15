"""Read-only Data Status & M7 data-source/scheduler health repository queries."""
from __future__ import annotations

from datetime import date, datetime
import json
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ...config import settings
from ...domain import DEFAULT_CALC_VERSION
from .base import (
    DYNAMIC_GIANT_BYTES_THRESHOLD,
    DYNAMIC_GIANT_ROW_THRESHOLD,
    TABLE_REGISTRY,
    get_readonly_engine,
    query_df,
)

# Pure string constants matching `fund_quant/collect/fallback.py` (kept here to avoid importing
# any collector/source module inside read-only dashboard code).
_M7_HEALTH_TASK = "m7_tushare_health"
_M7_HEALTH_KEY = "current"
_M7_AK_FALLBACK_TASK = "m7_ak_nav_fallback"
_M7_SCHED_JOB_DEFS: tuple[tuple[str, str, str, str], ...] = (
    ("daily_update", "m7_sched_daily", "每日增量更新", "每天 22:00 + 周二至周六 07:30 盘前补全 (Asia/Shanghai)"),
    ("weekly_update", "m7_sched_weekly", "每周基础更新", "每周日 03:00 (Asia/Shanghai)"),
    ("quarterly_update", "m7_sched_quarterly", "季报披露期更新", "披露期每周六 04:00 (Asia/Shanghai)"),
)
_TS_AUTH_HINTS = ("token", "失效", "过期", "invalid token", "tushareautherror")
_TS_PERM_HINTS = ("权限", "积分", "tusharepermissionerror")
_TS_RELAY_HINTS = (
    "connection", "timed out", "timeout", "max retries", "bad gateway",
    "service unavailable", "gateway timeout", "502", "503", "504",
    "remote disconnected", "ssl", "proxy", "每分钟最多访问", "每小时最多访问", "每天最多访问",
)


def _parse_json_dict(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _fmt_ts(dt) -> str | None:
    if dt is None:
        return None
    tz = ZoneInfo(settings.tz)
    if isinstance(dt, datetime):
        loc = dt.astimezone(tz) if dt.tzinfo is not None else dt
        return loc.strftime("%Y-%m-%d %H:%M:%S")
    if hasattr(dt, "strftime"):
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    s = str(dt).strip()
    if not s:
        return None
    try:
        parsed = datetime.fromisoformat(s)
        loc = parsed.astimezone(tz) if parsed.tzinfo is not None else parsed
        return loc.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return s[:19].replace("T", " ") if len(s) >= 19 else s


def fetch_table_status(*, exact_giant: bool = False, eng: Engine | None = None) -> pd.DataFrame:
    """Return row count, storage size, latest business date & last updated time for all 30 tables.

    Uses PostgreSQL statistics estimates for large tables by default; set `exact_giant=True` for full counts.
    """
    e = eng or get_readonly_engine()
    with e.connect() as c:
        pg_stats = {
            r[0]: (int(r[1]), int(r[2]), str(r[3]))
            for r in c.execute(text("""
                SELECT c.relname,
                       GREATEST(COALESCE(s.n_live_tup, 0), COALESCE(c.reltuples::bigint, 0)) AS est_rows,
                       pg_total_relation_size(c.oid) AS size_bytes,
                       pg_size_pretty(pg_total_relation_size(c.oid)) AS size_pretty
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
                WHERE n.nspname = 'public' AND c.relkind = 'r'
            """)).fetchall()
        }
        api_last = {
            r[0]: r[1]
            for r in c.execute(text("""
                SELECT api, (
                    SELECT fetched_at FROM fetch_log f WHERE f.api = apis.api
                    ORDER BY fetched_at DESC LIMIT 1
                )
                FROM unnest(CAST(:apis AS text[])) AS apis(api)
            """), {"apis": sorted({api for row in TABLE_REGISTRY for api in row[-1]})}).fetchall()
        }

        records = []
        for tbl, ms, desc, dcol, tcol, is_giant, apis in TABLE_REGISTRY:
            est_rows, sz_bytes, sz_pretty = pg_stats.get(tbl, (0, 0, "0 bytes"))
            latest_biz = None
            last_upd = None

            use_fast_est = not exact_giant and (
                is_giant or est_rows >= DYNAMIC_GIANT_ROW_THRESHOLD
                or sz_bytes >= DYNAMIC_GIANT_BYTES_THRESHOLD
            )
            if not use_fast_est:
                sel_parts = [
                    "count(*)::bigint",
                    f'max("{dcol}")' if dcol else "NULL",
                    f'max("{tcol}")' if tcol else "NULL",
                ]
                r_cnt, latest_biz, last_upd = c.execute(
                    text(f'SELECT {", ".join(sel_parts)} FROM "{tbl}"')
                ).one()
                row_cnt = int(r_cnt or 0)
                cnt_mode = "精确"
            else:
                row_cnt = est_rows
                cnt_mode = "PG估算"
                if tbl == "fund_nav_adj":
                    latest_biz = c.execute(text(
                        "SELECT max(nav_date) FROM fund_nav_adj WHERE calc_version = 'v2'"
                    )).scalar()
                elif tbl == "fund_yearly_return":
                    latest_biz = c.execute(text("""
                        SELECT max(end_date) FROM fund_yearly_return
                        WHERE year = (SELECT max(year) FROM fund_yearly_return)
                    """)).scalar()
                elif dcol:
                    latest_biz = c.execute(text(f'SELECT max("{dcol}") FROM "{tbl}"')).scalar()

            if last_upd is None:
                if apis:
                    hits = [api_last[a] for a in apis if a in api_last and api_last[a] is not None]
                    if hits:
                        last_upd = max(hits)
                elif tbl == "fund_nav_adj":
                    last_upd = c.execute(text(
                        "SELECT max(calculated_at) FROM fund_nav_adj WHERE calc_version='v2' AND nav_date=:d"
                    ), {"d": latest_biz}).scalar()
                elif tbl == "etf_premium_discount":
                    last_upd = c.execute(text(
                        "SELECT max(calculated_at) FROM etf_premium_discount WHERE calc_version='v1' AND trade_date=:d"
                    ), {"d": latest_biz}).scalar()

            records.append({
                "milestone": ms,
                "table_name": tbl,
                "description": desc,
                "row_count": row_cnt,
                "count_mode": cnt_mode,
                "size_mb": round(sz_bytes / (1024 * 1024), 2),
                "size_pretty": sz_pretty,
                "latest_biz_date": str(latest_biz)[:10] if latest_biz is not None else "—",
                "last_updated": last_upd.strftime("%Y-%m-%d %H:%M") if hasattr(last_upd, "strftime") else "—",
            })
    return pd.DataFrame(records)


def fetch_coverage_summary(snapshot_date: date | None, eng: Engine | None = None) -> dict:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        f_stat = dict(c.execute(text("""
            SELECT count(*)::int AS total_funds,
                   count(*) FILTER (WHERE status = 'L')::int AS live_funds,
                   count(*) FILTER (WHERE status = 'D')::int AS delisted_funds,
                   count(*) FILTER (WHERE status IS NULL)::int AS null_status_funds,
                   count(*) FILTER (WHERE market = 'E')::int AS exchange_funds,
                   count(*) FILTER (WHERE market = 'O')::int AS otc_funds,
                   count(*) FILTER (WHERE main_code IS NOT NULL)::int AS with_main_code,
                   count(*) FILTER (WHERE main_code = ts_code)::int AS main_share_funds
            FROM fund
        """)).mappings().one())

        ak_stat = dict(c.execute(text("""
            SELECT (SELECT count(*)::int FROM (SELECT ts_code FROM fund_fee_schedule WHERE source='akshare' AND fee_type='销售服务费' AND rate IS NOT NULL GROUP BY ts_code) s) AS fee_sales_funds,
                   (SELECT count(*)::int FROM (SELECT ts_code FROM fund_bond_holding GROUP BY ts_code) s) AS bond_hold_funds,
                   (SELECT count(*)::int FROM (SELECT ts_code FROM fund_industry_allocation GROUP BY ts_code) s) AS ind_alloc_funds,
                   (SELECT count(*)::int FROM (SELECT ts_code FROM fund_asset_allocation GROUP BY ts_code) s) AS asset_alloc_funds,
                   (SELECT count(*)::int FROM (SELECT ts_code FROM fund_manager GROUP BY ts_code) s) AS mgr_funds,
                   (SELECT count(*)::int FROM (SELECT ts_code FROM index_daily GROUP BY ts_code) s) AS index_cnt
        """)).mappings().one())

        m5_stat: dict = {}
        if snapshot_date is not None:
            m5_stat = dict(c.execute(text("""
                SELECT count(*)::int AS metrics_funds,
                       count(*) FILTER (WHERE is_money_fund = false)::int AS nav_metrics_funds,
                       count(*) FILTER (WHERE is_money_fund = true)::int AS money_metrics_funds,
                       count(*) FILTER (WHERE total_fee_rate_pct IS NOT NULL)::int AS m5_fee_funds,
                       count(*) FILTER (WHERE sales_fee_known = true)::int AS m5_sales_known,
                       count(*) FILTER (WHERE top10_holding_ratio IS NOT NULL)::int AS m5_top10_funds,
                       count(*) FILTER (WHERE mgr_tenure_years IS NOT NULL)::int AS m5_mgr_funds,
                       count(*) FILTER (WHERE latest_net_asset IS NOT NULL)::int AS m5_scale_funds
                FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
            """), {"v": DEFAULT_CALC_VERSION, "ed": snapshot_date}).mappings().one())

        ct_tot = dict(c.execute(text("""
            SELECT count(*)::int AS total_keys,
                   count(*) FILTER (WHERE status = 'ok')::int AS ok_keys,
                   count(*) FILTER (WHERE status = 'failed')::int AS failed_keys,
                   count(*) FILTER (WHERE status NOT IN ('ok', 'failed'))::int AS other_keys
            FROM collect_task
        """)).mappings().one())

        dq_tot = dict(c.execute(text("""
            SELECT count(*)::int AS total_issues,
                   count(*) FILTER (WHERE resolved = false)::int AS unresolved_issues,
                   count(DISTINCT ts_code) FILTER (WHERE rule = 'adj_unreliable')::int AS adj_unreliable_funds
            FROM data_quality_issue
        """)).mappings().one())

        fund_type_df = query_df(e, """
            SELECT COALESCE(fund_type, '未知') AS fund_type,
                   count(*) FILTER (WHERE status = 'L')::int AS live,
                   count(*) FILTER (WHERE status = 'D')::int AS delisted,
                   count(*) FILTER (WHERE status IS NULL)::int AS unknown,
                   count(*)::int AS total
            FROM fund GROUP BY 1 ORDER BY total DESC
        """)
    return {
        **f_stat, **ak_stat, **m5_stat,
        "collect_task": ct_tot,
        "dq": dq_tot,
        "fund_type_df": fund_type_df,
    }


def fetch_collect_task_summary(eng: Engine | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    e = eng or get_readonly_engine()
    summary = query_df(e, """
        SELECT task,
               count(*)::int AS total,
               count(*) FILTER (WHERE status = 'ok')::int AS ok,
               count(*) FILTER (WHERE status = 'failed')::int AS failed,
               count(*) FILTER (WHERE status NOT IN ('ok', 'failed'))::int AS other,
               COALESCE(sum(rows), 0)::bigint AS total_rows,
               max(finished_at) AS last_finished
        FROM collect_task
        GROUP BY task
        ORDER BY failed DESC, last_finished DESC NULLS LAST, task
    """)
    failed = query_df(e, """
        SELECT task, key, status, rows, left(COALESCE(error, ''), 240) AS error,
               started_at, finished_at
        FROM collect_task
        WHERE status = 'failed'
        ORDER BY task, finished_at DESC NULLS LAST, key
        LIMIT 200
    """)
    return summary, failed


def fetch_dq_summary(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
        SELECT table_name,
               rule,
               resolved,
               count(*)::int AS issue_count,
               count(DISTINCT ts_code)::int AS fund_count,
               min(date) AS min_date,
               max(date) AS max_date,
               max(detected_at) AS last_detected
        FROM data_quality_issue
        GROUP BY table_name, rule, resolved
        ORDER BY issue_count DESC
    """)


def fetch_dq_samples(
    *,
    table_name: str | None = None,
    rule: str | None = None,
    only_unresolved: bool = True,
    limit: int = 200,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    clauses = []
    params: dict = {"lim": int(limit)}
    if table_name and table_name != "全部":
        clauses.append("table_name = :tn")
        params["tn"] = table_name
    if rule and rule != "全部":
        clauses.append("rule = :rl")
        params["rl"] = rule
    if only_unresolved:
        clauses.append("resolved = false")
    where = " AND ".join(clauses) if clauses else "TRUE"
    return query_df(e, f"""
        SELECT table_name, ts_code, date, rule, resolved, detail, detected_at
        FROM data_quality_issue
        WHERE {where}
        ORDER BY detected_at DESC, id DESC
        LIMIT :lim
    """, params)


def fetch_log_summary(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
        SELECT source,
               api,
               count(*)::int AS calls,
               count(*) FILTER (WHERE ok = true)::int AS ok_calls,
               count(*) FILTER (WHERE ok = false)::int AS fail_calls,
               COALESCE(sum(rows), 0)::bigint AS total_rows,
               round(avg(elapsed_ms))::int AS avg_ms,
               max(fetched_at) AS last_fetched
        FROM fetch_log
        GROUP BY source, api
        ORDER BY last_fetched DESC NULLS LAST
    """)


def fetch_system_health(eng: Engine | None = None) -> dict:
    """Read-only M7 data-source health, Tushare->AkShare degradation status, and scheduler runs."""
    e = eng or get_readonly_engine()
    with e.connect() as c:
        health_row = c.execute(text("""
            SELECT status, rows, error, started_at, finished_at
            FROM collect_task
            WHERE task = :t AND key = :k
        """), {"t": _M7_HEALTH_TASK, "k": _M7_HEALTH_KEY}).mappings().first()

        last_ts_log = c.execute(text("""
            SELECT api, ok, left(COALESCE(error, ''), 400) AS error, fetched_at
            FROM fetch_log
            WHERE source = 'tushare'
            ORDER BY id DESC
            LIMIT 1
        """)).mappings().first()

        last_ts_ok = c.execute(text("""
            SELECT fetched_at
            FROM fetch_log
            WHERE source = 'tushare' AND ok = true
            ORDER BY id DESC
            LIMIT 1
        """)).scalar()

        fb_latest = c.execute(text("""
            SELECT key, status, rows, error, finished_at
            FROM collect_task
            WHERE task = :t
            ORDER BY finished_at DESC NULLS LAST, key DESC
            LIMIT 1
        """), {"t": _M7_AK_FALLBACK_TASK}).mappings().first()

        fb_tot_rows = int(c.execute(text("""
            SELECT COALESCE(sum(rows), 0)::bigint
            FROM collect_task
            WHERE task = :t AND status = 'ok'
        """), {"t": _M7_AK_FALLBACK_TASK}).scalar() or 0)

        max_nav_date = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
        latest_nav_sources: dict[str, int] = {}
        if max_nav_date is not None:
            for src, cnt in c.execute(text("""
                SELECT source, count(*)::int
                FROM fund_nav
                WHERE nav_date = :d
                GROUP BY source
            """), {"d": max_nav_date}).fetchall():
                latest_nav_sources[str(src)] = int(cnt)

        sched_jobs: list[dict] = []
        for job_id, task_name, label, schedule in _M7_SCHED_JOB_DEFS:
            jr = c.execute(text("""
                SELECT key, status, rows, error, started_at, finished_at
                FROM collect_task
                WHERE task = :t
                ORDER BY finished_at DESC NULLS LAST, key DESC
                LIMIT 1
            """), {"t": task_name}).mappings().first()
            cnt_row = c.execute(text("""
                SELECT count(*)::int AS total_runs,
                       count(*) FILTER (WHERE status = 'ok')::int AS ok_runs,
                       count(*) FILTER (WHERE status = 'degraded')::int AS degraded_runs,
                       count(*) FILTER (WHERE status = 'failed')::int AS failed_runs
                FROM collect_task
                WHERE task = :t
            """), {"t": task_name}).mappings().one()
            j_meta = _parse_json_dict(jr["error"]) if jr else {}
            sched_jobs.append({
                "job_id": job_id,
                "task": task_name,
                "label": label,
                "schedule": schedule,
                "last_key": jr["key"] if jr else None,
                "last_status": jr["status"] if jr else "never",
                "last_rows": int(jr["rows"]) if (jr and jr["rows"] is not None) else 0,
                "last_finished": _fmt_ts(jr["finished_at"]) if jr else None,
                "detail": j_meta if j_meta else ({"raw": jr["error"][:240]} if (jr and jr["error"]) else None),
                "total_runs": int(cnt_row["total_runs"]),
                "ok_runs": int(cnt_row["ok_runs"]),
                "degraded_runs": int(cnt_row["degraded_runs"]),
                "failed_runs": int(cnt_row["failed_runs"]),
            })

    hp = _parse_json_dict(health_row["error"]) if health_row else {}
    status = str(health_row["status"]) if health_row else "unknown"
    degraded = status in ("degraded", "failed")
    category = hp.get("category")
    reason = hp.get("reason")
    degraded_since = _fmt_ts(hp.get("degraded_since"))
    last_checked = _fmt_ts(health_row["finished_at"]) if health_row else None
    fallback_active = bool(hp.get("fallback_active", False))

    if last_ts_log is not None:
        log_ts = last_ts_log["fetched_at"]
        health_ts = health_row["finished_at"] if health_row else None
        log_is_newer = (health_ts is None) or (log_ts is not None and log_ts > health_ts)
        if log_is_newer:
            if not bool(last_ts_log["ok"]):
                err_txt = str(last_ts_log["error"] or "Tushare 调用失败")
                low = err_txt.lower()
                inferred_cat: str | None = None
                if any(k in low for k in _TS_AUTH_HINTS):
                    inferred_cat = "auth"
                elif any(k in low for k in _TS_PERM_HINTS):
                    inferred_cat = "permission"
                elif any(k in low for k in _TS_RELAY_HINTS):
                    inferred_cat = "relay_unavailable"
                if inferred_cat is not None:
                    category = inferred_cat
                    status = "degraded"
                    degraded = True
                    reason = f"[{last_ts_log['api']}] {err_txt}"
                    degraded_since = degraded_since or _fmt_ts(log_ts)
                    last_checked = _fmt_ts(log_ts)
            elif status == "unknown":
                status = "ok"
                degraded = False
                last_checked = _fmt_ts(log_ts)

    fb_meta = _parse_json_dict(fb_latest["error"]) if fb_latest else {}
    fb_dates = list(fb_meta.get("dates") or hp.get("fallback_dates") or [])
    fb_last_rows = int(fb_latest["rows"]) if (fb_latest and fb_latest["rows"] is not None) else int(hp.get("fallback_rows") or 0)
    fb_last_funds = int(fb_meta.get("funds") or hp.get("fallback_funds") or 0)
    fb_last_run = _fmt_ts(fb_latest["finished_at"]) if fb_latest else _fmt_ts(hp.get("fallback_last_run"))

    return {
        "tushare_status": status,
        "degraded": degraded,
        "category": category,
        "reason": reason,
        "degraded_since": degraded_since,
        "last_checked": last_checked,
        "last_tushare_ok_at": _fmt_ts(last_ts_ok) or _fmt_ts(hp.get("last_ok_at")),
        "fallback_active": fallback_active or (degraded and fb_latest is not None and fb_latest["status"] == "ok"),
        "fallback_last_run": fb_last_run,
        "fallback_last_rows": fb_last_rows,
        "fallback_last_funds": fb_last_funds,
        "fallback_total_rows": fb_tot_rows,
        "fallback_dates": fb_dates,
        "fallback_error": hp.get("fallback_error"),
        "latest_nav_date": max_nav_date.isoformat() if max_nav_date else None,
        "latest_nav_sources": latest_nav_sources,
        "remediation": (
            "更换 .env 中的 TUSHARE_TOKEN 后，重启 collector（docker compose up -d collector）"
            "或运行 python -X utf8 -m fund_quant.scheduler --run-now daily，系统将自动恢复 Tushare 主源并解除此告警。"
        ),
        "scheduler_jobs": sched_jobs,
    }
