"""Milestone 7 Tushare health tracking & AkShare daily NAV fallback.

Strict compliance with HANDOFF §0 & §7 M7:
- Every AkShare request goes through `akshare_client.call` (retaining raw `.json.gz`,
  `fetch_log`, and global `_throttle()` rate limit).
- Source tables store raw upstream values verbatim (`unit_nav`, `accum_nav`, `source='akshare'`),
  never fabricating `adj_nav_src` or `net_asset`.
- Source precedence: AkShare fallback NEVER overwrites an existing `source='tushare'` row for
  the same `(ts_code, nav_date)`; once Tushare recovers, Tushare's standard upsert upgrades
  `'akshare'` rows back to `'tushare'`.
- Zero silent failures: degradation state is explicitly persisted in `collect_task`
  (`task='m7_tushare_health', key='current'`) with redacted cause, timestamp, and fallback
  coverage so both FinBase v3 and legacy Streamlit Data Status pages display an alert banner.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Literal

import pandas as pd
import requests
from sqlalchemy import select, text
from sqlalchemy.engine import Engine

from ..calc.nav_adj import (
    AMORTIZED_COST_FUND_TYPES,
    DEFAULT_CALC_VERSION as NAV_ADJ_VERSION,
    calculate_nav_adj_all,
    level_shift_threshold,
)
from ..db import get_engine
from ..domain import KNOWN_AMORTIZED_CODES as _KNOWN_AMORTIZED_CODES, is_money_like_fund
from ..exceptions import TushareAuthError, TushareFatalError, TusharePermissionError
from ..models import CollectTask, Fund, FundNavAdj
from ..persistence import upsert
from ..sources import akshare_client as akc
from ..sources.tushare_client import classify_tushare_error, redact_secret
from .checkpoint import record_task_result

log = logging.getLogger(__name__)

# Fixed `collect_task` names shared with Data Status read-only queries (do NOT rename without syncing queries.py)
HEALTH_TASK_NAME = "m7_tushare_health"
HEALTH_TASK_KEY = "current"
AK_FALLBACK_NAV_TASK = "m7_ak_nav_fallback"
SCHED_DAILY_TASK = "m7_sched_daily"
SCHED_WEEKLY_TASK = "m7_sched_weekly"
SCHED_QUARTERLY_TASK = "m7_sched_quarterly"

_UNIT_NAV_COL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-单位净值$")
_RELAY_UNAVAIL_PATTERNS = (
    "connection",
    "timed out",
    "timeout",
    "max retries exceeded",
    "remote disconnected",
    "remotedisconnected",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "502",
    "503",
    "504",
    "name resolution",
    "failed to establish",
    "ssl",
    "proxy",
    "eof occurred",
    "expecting value",
    "jsondecodeerror",
    "tushare_token not set",
    "抱歉，您每分钟最多访问",
    "每小时最多访问",
    "每天最多访问",
)
_Q_NAV = Decimal("0.000001")
_Q_FACTOR = Decimal("0.0000000001")


def classify_tushare_unavailability(
    exc: BaseException,
) -> Literal["auth", "permission", "relay_unavailable"] | None:
    """Classify whether `exc` means Tushare is unavailable and should trigger degradation/fallback.

    Returns:
        - `'auth'` for expired/invalid/missing token
        - `'permission'` for interface permission errors
        - `'relay_unavailable'` for network/HTTP/5xx/timeout/rate-quota relay outages
        - `None` for unrelated local bugs (e.g. KeyError, SQL errors) so real bugs aren't masked
    """
    if isinstance(exc, TushareAuthError):
        return "auth"
    if isinstance(exc, TusharePermissionError):
        return "permission"
    kind = classify_tushare_error(exc)
    if kind in ("auth", "permission"):
        return kind
    if isinstance(exc, TushareFatalError):
        return "auth"
    if isinstance(exc, (requests.RequestException, ConnectionError, TimeoutError)):
        return "relay_unavailable"
    low = str(exc).lower()
    if any(p in low for p in _RELAY_UNAVAIL_PATTERNS):
        return "relay_unavailable"
    if isinstance(exc, OSError) and any(k in low for k in ("network", "socket", "host", "reset", "refused")):
        return "relay_unavailable"
    return None


def _read_existing_health_payload(engine: Engine) -> tuple[str | None, dict[str, Any]]:
    with engine.connect() as c:
        row = c.execute(
            select(CollectTask.status, CollectTask.error).where(
                CollectTask.task == HEALTH_TASK_NAME,
                CollectTask.key == HEALTH_TASK_KEY,
            )
        ).first()
    if not row:
        return None, {}
    status, err_raw = row[0], row[1]
    if not err_raw:
        return status, {}
    try:
        obj = json.loads(err_raw)
        return status, obj if isinstance(obj, dict) else {"raw": str(err_raw)}
    except json.JSONDecodeError:
        return status, {"raw": str(err_raw)}


def record_tushare_ok(
    *,
    job: str,
    rows: int = 0,
    note: str | None = None,
    engine: Engine | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record healthy Tushare execution and automatically clear any active degradation alert."""
    eng = engine or get_engine()
    ts = now or datetime.now(timezone.utc)
    prev_status, prev = _read_existing_health_payload(eng)
    payload: dict[str, Any] = {
        "tushare_status": "ok",
        "degraded": False,
        "category": None,
        "reason": None,
        "degraded_since": None,
        "last_ok_at": ts.isoformat(),
        "last_job": job,
        "recovered_from": prev_status if prev_status in ("degraded", "failed") else prev.get("recovered_from"),
        "fallback_active": False,
        "fallback_last_run": prev.get("fallback_last_run"),
        "fallback_rows": prev.get("fallback_rows", 0),
        "fallback_dates": prev.get("fallback_dates", []),
        "note": note,
    }
    record_task_result(
        HEALTH_TASK_NAME,
        HEALTH_TASK_KEY,
        status="ok",
        rows=rows,
        error=json.dumps(payload, ensure_ascii=False),
        started_at=ts,
        finished_at=ts,
        engine=eng,
    )
    if prev_status in ("degraded", "failed"):
        log.info("Tushare 已恢复正常，自动解除降级状态 (job=%s, prev_status=%s)", job, prev_status)
    return payload


def record_tushare_degraded(
    *,
    job: str,
    category: str,
    reason: str,
    fallback_summary: dict[str, Any] | None = None,
    fallback_error: str | None = None,
    engine: Engine | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist an explicit, non-silent Tushare degradation / fallback event into `collect_task`."""
    eng = engine or get_engine()
    ts = now or datetime.now(timezone.utc)
    prev_status, prev = _read_existing_health_payload(eng)
    safe_reason = redact_secret(reason)[:600]
    safe_fb_err = redact_secret(fallback_error)[:400] if fallback_error else None

    degraded_since = (
        prev.get("degraded_since")
        if prev_status in ("degraded", "failed") and prev.get("degraded_since")
        else ts.isoformat()
    )
    fb_ok = fallback_summary is not None and not safe_fb_err
    status = "degraded" if (fb_ok or fallback_summary is None and not safe_fb_err) else "failed"
    fb_rows = int((fallback_summary or {}).get("rows", 0))
    fb_dates = list((fallback_summary or {}).get("dates", []))
    fb_funds = int((fallback_summary or {}).get("funds", 0))

    payload: dict[str, Any] = {
        "tushare_status": status,
        "degraded": True,
        "category": category,
        "reason": safe_reason,
        "degraded_since": degraded_since,
        "last_checked": ts.isoformat(),
        "last_ok_at": prev.get("last_ok_at"),
        "last_job": job,
        "fallback_active": fb_ok,
        "fallback_last_run": ts.isoformat() if fallback_summary is not None else prev.get("fallback_last_run"),
        "fallback_rows": fb_rows if fallback_summary is not None else prev.get("fallback_rows", 0),
        "fallback_funds": fb_funds if fallback_summary is not None else prev.get("fallback_funds", 0),
        "fallback_dates": fb_dates if fallback_summary is not None else prev.get("fallback_dates", []),
        "fallback_error": safe_fb_err,
    }
    record_task_result(
        HEALTH_TASK_NAME,
        HEALTH_TASK_KEY,
        status=status,
        rows=fb_rows,
        error=json.dumps(payload, ensure_ascii=False),
        started_at=ts,
        finished_at=ts,
        engine=eng,
    )
    return payload


# ---------------------------------------------------------------------------
# Pure AkShare daily NAV normalizers (100% offline unit-testable)
# ---------------------------------------------------------------------------


def extract_em_nav_date_columns(columns: Iterable[str]) -> list[tuple[date, str, str | None]]:
    """Extract sorted `(nav_date, unit_nav_col, accum_nav_col)` pairs from Eastmoney daily NAV headers.

    Eastmoney `fund_open_nav_em` and `fund_exchange_nav_em` return dynamic date-prefixed columns:
    e.g. `2026-12-09-单位净值`, `2026-12-09-累计净值`, `2026-12-08-单位净值`, `2026-12-08-累计净值`.
    """
    col_set = {str(c).strip() for c in columns}
    found: list[tuple[date, str, str | None]] = []
    for col in columns:
        cname = str(col).strip()
        m = _UNIT_NAV_COL_RE.match(cname)
        if not m:
            continue
        d_str = m.group(1)
        try:
            nav_d = date.fromisoformat(d_str)
        except ValueError:
            continue
        acc_col = f"{d_str}-累计净值"
        found.append((nav_d, cname, acc_col if acc_col in col_set else None))
    found.sort(key=lambda x: x[0])
    return found


def resolve_code6_targets(
    code6: str,
    code6_info: dict[str, list[tuple[str, str | None, str | None]]],
    *,
    prefer_market: str | None = None,
) -> list[tuple[str, int]]:
    """Map a 6-digit fund code to `[(ts_code, priority), ...]` using DB `fund` metadata.

    - `code6_info[code6]` contains `[(ts_code, market, status), ...]`.
    - When multiple `ts_code`s share a 6-digit code (e.g. orphan `.OF:?:?` vs live `.SZ:E:L`,
      or LOF `.OF:O:L` + `.SZ:E:L`), live (`status='L'`) records take precedence over non-live.
    - Priority `2` = market matches `prefer_market`; priority `1` = fallback match (used when
      merging `fund_open_nav_em` and `fund_exchange_nav_em` so exchange feed wins for `E` and
      open feed wins for `O`).
    """
    candidates = code6_info.get(code6)
    if not candidates:
        return []
    live = [item for item in candidates if item[2] == "L"]
    pool = live if live else candidates
    out: list[tuple[str, int]] = []
    for ts_code, market, _status in pool:
        prio = 2 if (prefer_market and market == prefer_market) else 1
        out.append((ts_code, prio))
    return out


def _parse_pos_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if pd.isna(val):
            return None
        f = float(val)
        return f if f > 0 else None
    s = str(val).strip()
    if not s or s in ("-", "--", "---", "None", "nan", "NaN"):
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return f if f > 0 else None


def normalize_ak_daily_nav_df(
    raw_df: pd.DataFrame,
    code6_info: dict[str, list[tuple[str, str | None, str | None]]],
    *,
    prefer_market: str | None = None,
    target_dates: set[date] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Normalize raw `fund_open_nav_em` / `fund_exchange_nav_em` into `fund_nav` layout.

    Returns `(df, stats)` where `df` has columns:
    `['ts_code', 'nav_date', 'unit_nav', 'accum_nav', 'source', '_prio']`.
    """
    out_cols = ["ts_code", "nav_date", "unit_nav", "accum_nav", "source", "_prio"]
    if raw_df is None or raw_df.empty or "基金代码" not in raw_df.columns:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": 0,
            "date_cols": [],
            "unmatched_code6": 0,
            "emitted_rows": 0,
        }

    date_pairs = extract_em_nav_date_columns(raw_df.columns)
    if target_dates is not None:
        date_pairs = [p for p in date_pairs if p[0] in target_dates]
    if not date_pairs:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": len(raw_df),
            "date_cols": [],
            "unmatched_code6": 0,
            "emitted_rows": 0,
        }

    code_vals = raw_df["基金代码"].tolist()
    col_arrays: list[tuple[date, list[Any], list[Any] | None]] = []
    for nav_d, u_col, a_col in date_pairs:
        u_vals = raw_df[u_col].tolist()
        a_vals = raw_df[a_col].tolist() if a_col is not None else None
        col_arrays.append((nav_d, u_vals, a_vals))

    records: list[tuple[str, date, float, float | None, str, int]] = []
    unmatched_codes: set[str] = set()

    for idx, raw_code in enumerate(code_vals):
        c6 = str(raw_code).strip().zfill(6)
        targets = resolve_code6_targets(c6, code6_info, prefer_market=prefer_market)
        if not targets:
            unmatched_codes.add(c6)
            continue
        for nav_d, u_vals, a_vals in col_arrays:
            u_val = _parse_pos_float(u_vals[idx])
            if u_val is None:
                continue
            a_val = _parse_pos_float(a_vals[idx]) if a_vals is not None else None
            for ts_code, prio in targets:
                records.append((ts_code, nav_d, u_val, a_val, "akshare", prio))

    if not records:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": len(raw_df),
            "date_cols": [d.isoformat() for d, _, _ in date_pairs],
            "unmatched_code6": len(unmatched_codes),
            "emitted_rows": 0,
        }

    df = pd.DataFrame(records, columns=out_cols)
    df = df.sort_values(["ts_code", "nav_date", "_prio"]).drop_duplicates(
        ["ts_code", "nav_date"], keep="last"
    ).reset_index(drop=True)
    return df, {
        "raw_rows": len(raw_df),
        "date_cols": [d.isoformat() for d, _, _ in date_pairs],
        "unmatched_code6": len(unmatched_codes),
        "emitted_rows": len(df),
    }


def merge_ak_open_and_exchange_nav(
    open_df: pd.DataFrame,
    exch_df: pd.DataFrame,
) -> pd.DataFrame:
    """Combine normalized open-end & exchange-fund DataFrames respecting `_prio` market affinity."""
    frames = [f for f in (open_df, exch_df) if f is not None and not f.empty]
    out_cols = ["ts_code", "nav_date", "unit_nav", "accum_nav", "source"]
    if not frames:
        return pd.DataFrame(columns=out_cols)
    merged = pd.concat(frames, ignore_index=True)
    if "_prio" in merged.columns:
        merged["_has_acc"] = merged["accum_nav"].notna().astype(int)
        merged = merged.sort_values(["ts_code", "nav_date", "_prio", "_has_acc"])
        merged = merged.drop_duplicates(["ts_code", "nav_date"], keep="last")
    else:
        merged = merged.drop_duplicates(["ts_code", "nav_date"], keep="last")
    return merged[out_cols].reset_index(drop=True)


def _load_code6_info(engine: Engine) -> dict[str, list[tuple[str, str | None, str | None]]]:
    info: dict[str, list[tuple[str, str | None, str | None]]] = {}
    with engine.connect() as c:
        for ts_code, market, status in c.execute(
            select(Fund.ts_code, Fund.market, Fund.status).order_by(Fund.ts_code)
        ):
            c6 = ts_code.split(".", 1)[0]
            info.setdefault(c6, []).append((ts_code, market, status))
    return info


def upsert_akshare_nav(df: pd.DataFrame, *, engine: Engine | None = None) -> int:
    """Idempotent upsert of AkShare fallback NAV rows that NEVER overwrites `source='tushare'`.

    Returns the exact number of rows inserted or updated (excluding rows skipped because
    `source='tushare'` already owns that `(ts_code, nav_date)`).
    """
    if df.empty:
        return 0
    eng = engine or get_engine()
    cols = ["ts_code", "nav_date", "unit_nav", "accum_nav", "source"]
    work = df[cols].drop_duplicates(["ts_code", "nav_date"], keep="last").copy()
    work["source"] = "akshare"

    tmp = f"_tmp_ak_nav_{uuid.uuid4().hex[:12]}"
    with eng.begin() as conn:
        raw_conn = conn.connection.driver_connection
        with raw_conn.cursor() as cur:
            cur.execute(
                f'CREATE TEMP TABLE "{tmp}" (LIKE fund_nav INCLUDING DEFAULTS) ON COMMIT DROP'
            )
            with cur.copy(
                f'COPY "{tmp}" (ts_code, nav_date, unit_nav, accum_nav, source) FROM STDIN'
            ) as copy:
                for tc, nd, un, an, src in work.itertuples(index=False, name=None):
                    an_val = None if (an is None or pd.isna(an)) else float(an)
                    copy.write_row((str(tc), nd, float(un), an_val, str(src)))
            cur.execute(f"""
                INSERT INTO fund_nav (ts_code, nav_date, unit_nav, accum_nav, source, fetched_at)
                SELECT ts_code, nav_date, unit_nav, accum_nav, source, now()
                FROM "{tmp}"
                ON CONFLICT (ts_code, nav_date) DO UPDATE SET
                    unit_nav = EXCLUDED.unit_nav,
                    accum_nav = COALESCE(EXCLUDED.accum_nav, fund_nav.accum_nav),
                    source = EXCLUDED.source,
                    fetched_at = now()
                WHERE fund_nav.source IS DISTINCT FROM 'tushare'
            """)
            return int(cur.rowcount or 0)


def collect_fund_nav_fallback_akshare(
    *,
    target_dates: set[date] | None = None,
    dry_run: bool = False,
    record_checkpoint: bool = True,
    run_key: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Fetch market-wide daily NAVs via AkShare (`fund_open_nav_em` + `fund_exchange_nav_em`).

    All calls route through `akshare_client.call` (retaining raw `.json.gz` & `fetch_log`).
    """
    eng = engine or get_engine()
    started = datetime.now(timezone.utc)
    key = run_key or date.today().isoformat()
    code6_info = _load_code6_info(eng)

    open_raw = pd.DataFrame()
    exch_raw = pd.DataFrame()
    feed_errors: list[str] = []
    try:
        open_raw = akc.call("fund_open_nav_em")
    except Exception as exc:  # noqa: BLE001
        msg = f"fund_open_nav_em: {type(exc).__name__}: {exc}"
        log.warning("AkShare 场外日频净值接口异常: %s", msg)
        feed_errors.append(msg)
    try:
        exch_raw = akc.call("fund_exchange_nav_em")
    except Exception as exc:  # noqa: BLE001
        msg = f"fund_exchange_nav_em: {type(exc).__name__}: {exc}"
        log.warning("AkShare 场内日频净值接口异常: %s", msg)
        feed_errors.append(msg)

    if len(feed_errors) == 2:
        raise RuntimeError(f"AkShare 场内外日频净值接口均失败: {'; '.join(feed_errors)}")

    open_df, open_stats = normalize_ak_daily_nav_df(
        open_raw, code6_info, prefer_market="O", target_dates=target_dates,
    )
    exch_df, exch_stats = normalize_ak_daily_nav_df(
        exch_raw, code6_info, prefer_market="E", target_dates=target_dates,
    )
    merged = merge_ak_open_and_exchange_nav(open_df, exch_df)

    written = 0 if dry_run else upsert_akshare_nav(merged, engine=eng)
    dates_sorted = sorted({d.isoformat() for d in merged["nav_date"].tolist()}) if not merged.empty else []
    affected_codes = sorted(merged["ts_code"].unique().tolist()) if not merged.empty else []

    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "candidate_rows": len(merged),
        "rows": written,
        "funds": len(affected_codes),
        "dates": dates_sorted,
        "open_rows": open_stats["emitted_rows"],
        "exchange_rows": exch_stats["emitted_rows"],
        "unmatched_code6": open_stats["unmatched_code6"] + exch_stats["unmatched_code6"],
        "feed_warnings": feed_errors,
        "affected_codes": affected_codes,
    }
    if record_checkpoint and not dry_run:
        record_task_result(
            AK_FALLBACK_NAV_TASK,
            key,
            status="ok",
            rows=written,
            error=json.dumps({
                "dates": dates_sorted,
                "funds": len(affected_codes),
                "candidate_rows": len(merged),
                "open_rows": open_stats["emitted_rows"],
                "exchange_rows": exch_stats["emitted_rows"],
            }, ensure_ascii=False),
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            engine=eng,
        )
    log.info(
        "AkShare 净值降级采集完成: written=%d candidate=%d funds=%d dates=%s (open=%d, exch=%d, unmatched_c6=%d, dry_run=%s)",
        written, len(merged), len(affected_codes), dates_sorted,
        open_stats["emitted_rows"], exch_stats["emitted_rows"],
        summary["unmatched_code6"], dry_run,
    )
    return summary


# ---------------------------------------------------------------------------
# Fast exact incremental `fund_nav_adj` (v2) tail extension
# ---------------------------------------------------------------------------


def compute_incremental_nav_adj_rows(
    new_nav_rows: list[tuple[date, Decimal | None]],
    *,
    ts_code: str,
    fund_type: str | None,
    is_unreliable: bool,
    prev_tail: tuple[date, Decimal | None, Decimal | None] | None,
    has_recent_corp_action: bool,
    calc_version: str = NAV_ADJ_VERSION,
) -> tuple[list[dict[str, Any]], bool]:
    """Pure decision helper for incremental `fund_nav_adj` v2 extension.

    Returns `(rows_to_insert, needs_full_recalc)`:
    - Amortized-cost / `adj_unreliable` funds get `(adj_factor=None, adj_nav=None)`.
    - Normal funds with a strictly increasing tail (`d > prev_date`), no dividend/split after
      `prev_date`, and no single-day return breaching Q3 `level_shift_threshold(fund_type)`
      preserve exact `adj_factor = prev_factor`, `adj_nav = round(unit_nav * prev_factor, 6)`.
    - Otherwise returns `([], True)` so the caller runs full `calculate_nav_adj_all(codes=[...])`.
    """
    is_amort = is_money_like_fund(ts_code, fund_type) or (fund_type in AMORTIZED_COST_FUND_TYPES)
    if is_amort or is_unreliable:
        return [
            {
                "ts_code": ts_code,
                "nav_date": nd,
                "calc_version": calc_version,
                "adj_factor": None,
                "adj_nav": None,
            }
            for nd, _ in new_nav_rows
        ], False

    if prev_tail is None or has_recent_corp_action:
        return [], True

    prev_date, prev_factor, prev_unit = prev_tail
    if prev_factor is None or prev_factor <= 0 or prev_unit is None or prev_unit <= 0:
        return [], True

    thr = level_shift_threshold(fund_type)
    rows: list[dict[str, Any]] = []
    last_u = float(prev_unit)
    last_d = prev_date
    for nd, unit_nav in sorted(new_nav_rows, key=lambda x: x[0]):
        if nd <= last_d:
            return [], True
        if unit_nav is None or unit_nav <= 0:
            rows.append({
                "ts_code": ts_code,
                "nav_date": nd,
                "calc_version": calc_version,
                "adj_factor": prev_factor.quantize(_Q_FACTOR, rounding=ROUND_HALF_UP),
                "adj_nav": None,
            })
            last_d = nd
            continue
        cur_u = float(unit_nav)
        if last_u > 0 and abs(cur_u / last_u - 1.0) > thr:
            return [], True
        adj_n = (unit_nav * prev_factor).quantize(_Q_NAV, rounding=ROUND_HALF_UP)
        rows.append({
            "ts_code": ts_code,
            "nav_date": nd,
            "calc_version": calc_version,
            "adj_factor": prev_factor.quantize(_Q_FACTOR, rounding=ROUND_HALF_UP),
            "adj_nav": adj_n,
        })
        last_u = cur_u
        last_d = nd
    return rows, False


def extend_nav_adj_incremental(
    codes: list[str] | None = None,
    *,
    min_date: date | None = None,
    calc_version: str = NAV_ADJ_VERSION,
    write_issues: bool = True,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Keep `fund_nav_adj(v2)` strictly 1:1 with `fund_nav` after daily incremental updates.

    Fast-paths clean tail extensions (seconds for 25k funds using indexed date filters +
    LATERAL tail lookups) and delegates any fund with new dividends/splits, missing prior
    tail, or anomalous jump to full `calculate_nav_adj_all`.
    """
    eng = engine or get_engine()
    if codes is not None and not codes:
        return {"fast_rows": 0, "full_recalc_funds": 0, "full_recalc_rows": 0}

    # Revisions and missing historical points can change the factor for subsequent rows.
    missing_by_code: dict[str, list[tuple[date, Decimal | None]]] = {}
    revised_codes: set[str] = set()
    with eng.connect() as c:
        input_as_of = c.execute(text("SELECT statement_timestamp()")).scalar_one()
        eff_min = min_date
        if eff_min is None:
            max_adj = c.execute(
                text("SELECT max(nav_date) FROM fund_nav_adj WHERE calc_version = :ver"),
                {"ver": calc_version},
            ).scalar()
            eff_min = (max_adj - timedelta(days=14)) if isinstance(max_adj, date) else date(1990, 1, 1)

        code_filter = "AND n.ts_code = ANY(:codes)" if codes is not None else ""
        q = text(f"""
            SELECT n.ts_code, n.nav_date, n.unit_nav, a.nav_date IS NOT NULL AS revised
            FROM fund_nav n
            LEFT JOIN LATERAL (
                SELECT nav_date, adj_factor, adj_nav, calculated_at
                FROM fund_nav_adj a
                WHERE a.ts_code = n.ts_code AND a.nav_date = n.nav_date AND a.calc_version = :ver
                LIMIT 1
            ) a ON true
            WHERE n.nav_date >= :d0 {code_filter}
              AND (
                a.nav_date IS NULL OR n.adj_input_changed_at > a.calculated_at
                OR (
                    n.adj_input_changed_at IS NULL AND n.fetched_at > a.calculated_at
                    AND a.adj_factor > 0 AND a.adj_nav IS NOT NULL
                    AND (n.unit_nav IS NULL OR n.unit_nav <= 0
                         OR abs(n.unit_nav * a.adj_factor - a.adj_nav) > 0.000002)
                )
              )
            ORDER BY n.ts_code, n.nav_date
        """)
        params = {"ver": calc_version, "d0": eff_min}
        if codes is not None:
            params["codes"] = codes
        for tc, nd, un, revised in c.execute(q, params):
            if revised:
                revised_codes.add(tc)
            else:
                missing_by_code.setdefault(tc, []).append((nd, un))

        # Self-healing guard: detect any fund whose dividend or split arrived (`fetched_at`)
        # strictly AFTER `fund_nav_adj.calculated_at` on/after that specific event date
        # (per-event match avoids false positives when an unrelated future dividend is announced).
        act_floor = eff_min - timedelta(days=30)
        act_code_filter = "AND d.ts_code = ANY(:codes)" if codes is not None else ""
        act_params: dict[str, Any] = {"ver": calc_version, "act_d0": act_floor}
        if codes is not None:
            act_params["codes"] = codes
        for (tc,) in c.execute(
            text(f"""
                SELECT DISTINCT d.ts_code
                FROM fund_dividend d
                WHERE COALESCE(d.div_proc, '实施') = '实施'
                  AND d.div_cash IS NOT NULL AND d.div_cash > 0
                  AND COALESCE(d.net_ex_date, d.ex_date) >= :act_d0
                  {act_code_filter}
                  AND EXISTS (
                      SELECT 1 FROM fund_nav_adj a
                      WHERE a.ts_code = d.ts_code
                        AND a.calc_version = :ver
                        AND a.nav_date >= COALESCE(d.net_ex_date, d.ex_date)
                        AND a.calculated_at < d.fetched_at
                  )
            """),
            act_params,
        ):
            revised_codes.add(tc)

        sp_code_filter = "AND s.ts_code = ANY(:codes)" if codes is not None else ""
        for (tc,) in c.execute(
            text(f"""
                SELECT DISTINCT s.ts_code
                FROM fund_split s
                WHERE s.split_date >= :act_d0
                  {sp_code_filter}
                  AND EXISTS (
                      SELECT 1 FROM fund_nav_adj a
                      WHERE a.ts_code = s.ts_code
                        AND a.calc_version = :ver
                        AND a.nav_date >= s.split_date
                        AND a.calculated_at < s.fetched_at
                  )
            """),
            act_params,
        ):
            revised_codes.add(tc)

    if not missing_by_code and not revised_codes:
        return {"fast_rows": 0, "full_recalc_funds": 0, "full_recalc_rows": 0}

    target_codes = sorted(missing_by_code.keys() - revised_codes)

    fund_types: dict[str, str | None] = {}
    unrel_set: set[str] = set()
    tails: dict[str, tuple[date, Decimal | None, Decimal | None]] = {}
    recent_action_codes: set[str] = set()

    with eng.connect() as c:
        for i in range(0, len(target_codes), 1000):
            batch = target_codes[i:i + 1000]
            for (tc,) in c.execute(
                text("""
                    SELECT u.ts_code
                    FROM unnest(CAST(:codes AS text[]), CAST(:dates AS date[])) u(ts_code, nav_date)
                    WHERE EXISTS (
                        SELECT 1 FROM fund_nav_adj a
                        WHERE a.ts_code = u.ts_code AND a.calc_version = :ver AND a.nav_date > u.nav_date
                    )
                """),
                {"codes": batch, "dates": [missing_by_code[tc][0][0] for tc in batch], "ver": calc_version},
            ):
                revised_codes.add(tc)
            for tc, ft in c.execute(
                text("SELECT ts_code, fund_type FROM fund WHERE ts_code = ANY(:codes)"),
                {"codes": batch},
            ):
                fund_types[tc] = ft
            for (tc,) in c.execute(
                text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable' AND ts_code = ANY(:codes)"),
                {"codes": batch},
            ):
                unrel_set.add(tc)
            # Single backward index lookup per fund via LATERAL (O(batch) instead of scanning 39M rows)
            for tc, pd_d, pf, pu in c.execute(
                text("""
                    SELECT u.ts_code, t.nav_date, t.adj_factor, n.unit_nav
                    FROM unnest(CAST(:codes AS text[]), CAST(:dates AS date[])) AS u(ts_code, first_missing)
                    CROSS JOIN LATERAL (
                        SELECT a.nav_date, a.adj_factor
                        FROM fund_nav_adj a
                        WHERE a.ts_code = u.ts_code AND a.calc_version = :ver AND a.nav_date < u.first_missing
                        ORDER BY a.nav_date DESC
                        LIMIT 1
                    ) t
                    JOIN fund_nav n ON n.ts_code = u.ts_code AND n.nav_date = t.nav_date
                """),
                {"ver": calc_version, "codes": batch, "dates": [missing_by_code[tc][0][0] for tc in batch]},
            ):
                tails[tc] = (pd_d, pf, pu)
            # Check dividends/splits strictly AFTER each fund's prior tail date AND <= its latest
            # new NAV date (so future-dated announcements like ex_date=T+14 do not force daily recalcs).
            batch_tails = [tails[tc][0] for tc in batch if tc in tails]
            action_floor = min(batch_tails) if batch_tails else eff_min
            batch_max_d = max(nd for tc in batch for nd, _ in missing_by_code[tc])
            for tc, div_d in c.execute(
                text("""
                    SELECT ts_code, COALESCE(net_ex_date, ex_date) AS ev_d
                    FROM fund_dividend
                    WHERE ts_code = ANY(:codes)
                      AND COALESCE(div_proc, '实施') = '实施'
                      AND COALESCE(net_ex_date, ex_date) > :d0
                      AND COALESCE(net_ex_date, ex_date) <= :d1
                """),
                {"codes": batch, "d0": action_floor, "d1": batch_max_d},
            ):
                prev_t = tails.get(tc)
                last_new_d = missing_by_code[tc][-1][0]
                if div_d is not None and div_d <= last_new_d and (prev_t is None or div_d > prev_t[0]):
                    recent_action_codes.add(tc)
            for tc, sp_d in c.execute(
                text("""
                    SELECT ts_code, split_date
                    FROM fund_split
                    WHERE ts_code = ANY(:codes) AND split_date > :d0 AND split_date <= :d1
                """),
                {"codes": batch, "d0": action_floor, "d1": batch_max_d},
            ):
                prev_t = tails.get(tc)
                last_new_d = missing_by_code[tc][-1][0]
                if sp_d is not None and sp_d <= last_new_d and (prev_t is None or sp_d > prev_t[0]):
                    recent_action_codes.add(tc)

    fast_records: list[dict[str, Any]] = []
    full_recalc = sorted(revised_codes)

    for tc in target_codes:
        if tc in revised_codes:
            continue
        tail = tails.get(tc)
        has_act = tc in recent_action_codes
        rows, need_full = compute_incremental_nav_adj_rows(
            missing_by_code[tc],
            ts_code=tc,
            fund_type=fund_types.get(tc),
            is_unreliable=(tc in unrel_set),
            prev_tail=tail,
            has_recent_corp_action=has_act,
            calc_version=calc_version,
        )
        if need_full:
            full_recalc.append(tc)
        else:
            fast_records.extend(rows)

    fast_written = 0
    if fast_records:
        df_fast = pd.DataFrame(fast_records)
        df_fast["calculated_at"] = input_as_of
        with eng.begin() as c:
            fast_written = upsert(FundNavAdj.__table__, df_fast, ["ts_code", "nav_date", "calc_version"], conn=c)

    full_rows = 0
    if full_recalc:
        res = calculate_nav_adj_all(
            codes=full_recalc, calc_version=calc_version, write_issues=write_issues, engine=eng,
        )
        full_rows = int(res.get("rows", 0)) if isinstance(res, dict) else 0

    log.info(
        "extend_nav_adj_incremental(ver=%s): fast_rows=%d full_recalc_funds=%d full_recalc_rows=%d",
        calc_version, fast_written, len(full_recalc), full_rows,
    )
    return {
        "fast_rows": fast_written,
        "full_recalc_funds": len(full_recalc),
        "full_recalc_rows": full_rows,
    }
