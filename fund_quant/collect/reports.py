"""Milestone 3 collectors & raw-archive ingestors (periodic reports, shares, holdings, fees).

Strict adherence to HANDOFF §0:
- Same milestone: Tushare collection runs FIRST (<= settings.tushare_workers threads,
  single active Tushare task at a time, immediate halt on TushareFatalError).
- Every API call flows through `tushare_client.query` or `akshare_client.call` so raw
  `.json.gz` files and `fetch_log` entries are guaranteed.
- Resumable via `collect_task` checkpoints (`run_resumable`).
- High-throughput bulk COPY upsert from local raw archives (zero re-fetching).
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
from sqlalchemy import select, text

from ..calc.m3_meta import (
    estimate_ann_date,
    is_placeholder_fee_text,
    load_sse_open_dates,
    parse_fee_condition,
    parse_fee_rate,
    parse_quarter_label,
    to_decimal,
)
from ..config import settings
from ..db import get_engine
from ..exceptions import FatalTaskError
from ..models import (
    DataQualityIssue,
    Fund,
    FundAssetAllocation,
    FundBondHolding,
    FundFeeSchedule,
    FundHolderStructure,
    FundIndustryAllocation,
    FundMetaSupplement,
    FundShareScale,
    FundStockHolding,
)
from ..domain import MONEY_FUND_TYPES as AMORTIZED_TYPES
from ..sources import akshare_client as akc
from ..sources import tushare_client as tsc
from .checkpoint import get_done_keys, run_resumable
from .upsert import parse_dates, upsert

log = logging.getLogger(__name__)


def _is_offset_limit_error(exc: BaseException) -> bool:
    s = str(exc).lower()
    return "offset" in s and ("参数校验失败" in str(exc) or "invalid" in s or "limit" in s or "超出" in str(exc))


def _query_ts_codes_with_bisect(
    api: str,
    codes: list[str],
    *,
    page_size: int,
    extra_params: dict | None = None,
    year_fallback_range: tuple[int, int] | None = None,
) -> int:
    """Query a Tushare endpoint for comma-separated `codes`; auto-bisect on relay offset limit.

    Never catches `FatalTaskError` (token expired / permission denied abort immediately).
    Returns total raw rows fetched and archived.
    """
    params = dict(extra_params or {})
    try:
        df = tsc.query(api, paged=True, page_size=page_size, ts_code=",".join(codes), **params)
        return len(df)
    except FatalTaskError:
        raise
    except Exception as exc:
        if not _is_offset_limit_error(exc):
            raise
        if len(codes) > 1:
            mid = len(codes) // 2
            log.warning(
                "%s hit relay offset cap for batch of %d (%s..%s); bisecting into %d + %d",
                api, len(codes), codes[0], codes[-1], mid, len(codes) - mid,
            )
            return (
                _query_ts_codes_with_bisect(
                    api, codes[:mid], page_size=page_size,
                    extra_params=extra_params, year_fallback_range=year_fallback_range,
                )
                + _query_ts_codes_with_bisect(
                    api, codes[mid:], page_size=page_size,
                    extra_params=extra_params, year_fallback_range=year_fallback_range,
                )
            )
        if year_fallback_range is not None:
            y0, y1 = year_fallback_range
            if y0 < y1:
                ym = (y0 + y1) // 2
                log.warning(
                    "%s single fund %s hit relay offset cap; splitting ann_date %d..%d -> %d..%d + %d..%d",
                    api, codes[0], y0, y1, y0, ym, ym + 1, y1,
                )
                p_lo = {**params, "start_date": f"{y0}0101", "end_date": f"{ym}1231"}
                p_hi = {**params, "start_date": f"{ym + 1}0101", "end_date": f"{y1}1231"}
                return (
                    _query_ts_codes_with_bisect(
                        api, codes, page_size=page_size,
                        extra_params=p_lo, year_fallback_range=(y0, ym),
                    )
                    + _query_ts_codes_with_bisect(
                        api, codes, page_size=page_size,
                        extra_params=p_hi, year_fallback_range=(ym + 1, y1),
                    )
                )
        raise


def _make_batch_map(codes: list[str], batch_size: int, prefix: str = "b") -> dict[str, list[str]]:
    """Build deterministic checkpoint keys -> sorted code lists (fits within 128-char `collect_task.key`)."""
    out: dict[str, list[str]] = {}
    for idx, i in enumerate(range(0, len(codes), batch_size)):
        chunk = codes[i:i + batch_size]
        key = f"{prefix}{idx:04d}:{chunk[0]}..{chunk[-1]}({len(chunk)})"
        out[key] = chunk
    return out


# ---------------------------------------------------------------------------
# 1. Tushare M3 Raw Collectors (run FIRST per HANDOFF §0.7)
# ---------------------------------------------------------------------------

def collect_fund_share_remaining_raw(
    *,
    codes: list[str] | None = None,
    batch_size: int = 20,
    workers: int | None = None,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "m3_fund_share_batch",
) -> dict:
    """Fetch remaining Tushare `fund_share` codes into raw archive using verified multi-code batching.

    Automatically skips codes already marked `status='ok'` in historical `raw_m3_fund_share` (30,322 codes).
    """
    eng = get_engine()
    if codes is None:
        with eng.connect() as c:
            all_codes = [r[0] for r in c.execute(select(Fund.ts_code).order_by(Fund.ts_code))]
        already_raw_ok = get_done_keys("raw_m3_fund_share", engine=eng)
        target = [tc for tc in all_codes if tc not in already_raw_ok]
        log.info(
            "fund_share remaining after raw_m3_fund_share(ok=%d): %d / %d",
            len(already_raw_ok), len(target), len(all_codes),
        )
    else:
        target = sorted(set(codes))

    if not target:
        return {"task": task_name, "total": 0, "skipped": 0, "attempted": 0, "ok": 0, "failed_count": 0, "failed": [], "rows": 0}

    bmap = _make_batch_map(target, batch_size, prefix="sh")
    w = workers if workers is not None else settings.tushare_workers
    return run_resumable(
        task_name,
        list(bmap.keys()),
        lambda k: _query_ts_codes_with_bisect("fund_share", bmap[k], page_size=3000),
        workers=w,
        retry_failed_only=retry_failed_only,
        force=force,
        log_every=50,
    )


def collect_fund_portfolio_post2014_raw(
    *,
    codes: list[str] | None = None,
    start_date: str = "20141231",
    batch_size: int = 10,
    money_batch_size: int = 50,
    include_orphans: bool = True,
    workers: int | None = None,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "m3_fund_portfolio_batch",
) -> dict:
    """Fetch Tushare `fund_portfolio` (ann_date >= start_date) in batched multi-code calls.

    All 67 periods 19980331..20140930 are already 100% archived in `raw_m3_fund_portfolio`;
    this completes all 34 oversized periods (20141231..20260930) while auto-bisecting any
    batch that approaches the relay's `offset <= 100000` ceiling.
    """
    eng = get_engine()
    cur_year = date.today().year
    start_year = int(start_date[:4])
    bmap: dict[str, list[str]] = {}

    if codes is not None:
        bmap = _make_batch_map(sorted(set(codes)), batch_size, prefix="pf")
    else:
        with eng.connect() as c:
            rows = c.execute(text("""
                SELECT ts_code, fund_type
                FROM fund
                WHERE delist_date IS NULL OR delist_date >= '2014-12-31'
                ORDER BY ts_code
            """)).fetchall()
            orphans = [
                r[0] for r in c.execute(text("""
                    SELECT DISTINCT ts_code FROM data_quality_issue
                    WHERE rule = 'nav_code_not_in_fund' ORDER BY ts_code
                """))
            ] if include_orphans else []
        money_codes = [tc for tc, ft in rows if ft in AMORTIZED_TYPES]
        other_codes = [tc for tc, ft in rows if ft not in AMORTIZED_TYPES]
        bmap.update(_make_batch_map(other_codes, batch_size, prefix="pf"))
        bmap.update(_make_batch_map(money_codes, money_batch_size, prefix="pm"))
        if orphans:
            bmap.update(_make_batch_map(orphans, batch_size, prefix="po"))
        log.info(
            "fund_portfolio target funds: non_money=%d (%d batches of %d), money=%d (%d batches of %d), orphans=%d",
            len(other_codes), (len(other_codes) + batch_size - 1) // batch_size, batch_size,
            len(money_codes), (len(money_codes) + money_batch_size - 1) // money_batch_size, money_batch_size,
            len(orphans),
        )

    w = workers if workers is not None else settings.tushare_workers
    return run_resumable(
        task_name,
        list(bmap.keys()),
        lambda k: _query_ts_codes_with_bisect(
            "fund_portfolio",
            bmap[k],
            page_size=8000,
            extra_params={"start_date": start_date},
            year_fallback_range=(start_year, cur_year),
        ),
        workers=w,
        retry_failed_only=retry_failed_only,
        force=force,
        log_every=200,
    )


# ---------------------------------------------------------------------------
# 2. Local Raw Archive Bulk Ingestors (0 API calls, idempotent COPY upsert)
# ---------------------------------------------------------------------------

def ingest_fund_share_scale_from_raw(*, raw_root: Path | None = None, merge_nav_net_asset: bool = True) -> dict:
    """Ingest all archived Tushare `fund_share` `.json.gz` files into `fund_share_scale`,
    then merge `fund_nav.net_asset` (元) onto `(ts_code, end_date, source='tushare')`.
    """
    t0 = time.time()
    eng = get_engine()
    root = raw_root or (settings.raw_dir / "tushare" / "fund_share")
    files = sorted(root.rglob("*.json.gz")) if root.exists() else []
    sse_dates = load_sse_open_dates(eng)
    ann_cache: dict[date, date | None] = {}

    def _est(d: date | None) -> date | None:
        if d is None:
            return None
        if d not in ann_cache:
            ann_cache[d] = estimate_ann_date(d, sse_dates, report_type="auto")
        return ann_cache[d]

    buf: list[tuple] = []
    files_read = 0
    rows_upserted = 0
    FLUSH_AT = 100_000

    def _flush() -> None:
        nonlocal rows_upserted
        if not buf:
            return
        df = pd.DataFrame(buf, columns=["ts_code", "end_date", "fd_share", "fund_type", "market"])
        buf.clear()
        df = parse_dates(df, ["end_date"])
        df = df[df["ts_code"].notna() & df["end_date"].notna()]
        df = df.drop_duplicates(["ts_code", "end_date"], keep="last")
        df["source"] = "tushare"
        df["share_unit"] = "万份"
        df["ann_date"] = None
        df["ann_date_est"] = [
            _est(d) if (mk != "E" or (d.month, d.day) in ((3, 31), (6, 30), (9, 30), (12, 31))) else None
            for d, mk in zip(df["end_date"], df["market"])
        ]
        df["ann_date_is_est"] = df["ann_date_est"].notna()
        rows_upserted += upsert(
            FundShareScale.__table__,
            df,
            ["ts_code", "end_date", "source"],
        )

    for fp in files:
        with gzip.open(fp, "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        files_read += 1
        data = obj.get("data") or []
        if not data:
            continue
        cols = obj["columns"]
        i_ts = cols.index("ts_code")
        i_td = cols.index("trade_date")
        i_sh = cols.index("fd_share")
        i_ft = cols.index("fund_type") if "fund_type" in cols else -1
        i_mk = cols.index("market") if "market" in cols else -1
        for r in data:
            buf.append((
                r[i_ts], r[i_td], r[i_sh],
                r[i_ft] if i_ft >= 0 else None,
                r[i_mk] if i_mk >= 0 else None,
            ))
        if len(buf) >= FLUSH_AT:
            _flush()
        if files_read % 5000 == 0:
            log.info("ingest_fund_share progress %d/%d files, rows_upserted=%d (%.1fs)",
                     files_read, len(files), rows_upserted, time.time() - t0)
    _flush()

    nav_merged = 0
    if merge_nav_net_asset:
        log.info("Merging fund_nav.net_asset (元) into fund_share_scale ...")
        with eng.begin() as c:
            c.execute(text("SET LOCAL work_mem = '128MB'"))
            res = c.execute(text("""
                INSERT INTO fund_share_scale (
                    ts_code, end_date, source, ann_date, ann_date_est, ann_date_is_est,
                    net_asset, asset_unit, fetched_at
                )
                SELECT
                    n.ts_code,
                    n.nav_date,
                    'tushare',
                    n.ann_date,
                    NULL,
                    false,
                    n.net_asset,
                    '元',
                    now()
                FROM fund_nav n
                WHERE n.net_asset IS NOT NULL
                ON CONFLICT (ts_code, end_date, source) DO UPDATE SET
                    net_asset = EXCLUDED.net_asset,
                    asset_unit = '元',
                    ann_date = COALESCE(fund_share_scale.ann_date, EXCLUDED.ann_date),
                    ann_date_is_est = CASE
                        WHEN COALESCE(fund_share_scale.ann_date, EXCLUDED.ann_date) IS NOT NULL THEN false
                        ELSE fund_share_scale.ann_date_is_est
                    END,
                    fetched_at = now()
            """))
            nav_merged = res.rowcount or 0
            # Backfill statutory ann_date_est for any quarter-end fund_nav-only row missing ann_date
            q_null_dates = [
                r[0] for r in c.execute(text("""
                    SELECT DISTINCT end_date FROM fund_share_scale
                    WHERE source = 'tushare' AND ann_date IS NULL AND ann_date_est IS NULL
                      AND (
                          (EXTRACT(MONTH FROM end_date) = 3 AND EXTRACT(DAY FROM end_date) = 31) OR
                          (EXTRACT(MONTH FROM end_date) = 6 AND EXTRACT(DAY FROM end_date) = 30) OR
                          (EXTRACT(MONTH FROM end_date) = 9 AND EXTRACT(DAY FROM end_date) = 30) OR
                          (EXTRACT(MONTH FROM end_date) = 12 AND EXTRACT(DAY FROM end_date) = 31)
                      )
                """))
            ]
            for qd in q_null_dates:
                est_d = _est(qd)
                if est_d is not None:
                    c.execute(text("""
                        UPDATE fund_share_scale
                        SET ann_date_est = :est, ann_date_is_est = true
                        WHERE source = 'tushare' AND end_date = :qd
                          AND ann_date IS NULL AND ann_date_est IS NULL
                    """), {"est": est_d, "qd": qd})

    with eng.connect() as c:
        total_db = int(c.execute(text("SELECT count(*) FROM fund_share_scale WHERE source='tushare'")).scalar_one())
    stats = {
        "files_read": files_read,
        "share_rows_upserted": rows_upserted,
        "nav_net_asset_merged": nav_merged,
        "db_tushare_rows": total_db,
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("ingest_fund_share_scale_from_raw done: %s", stats)
    return stats


def _flush_stock_holding_chunk(eng, buf: list[tuple]) -> int:
    """Deduplicate & COPY-upsert one chunk of raw Tushare `fund_portfolio` rows."""
    if not buf:
        return 0
    df = pd.DataFrame(
        buf,
        columns=["ts_code", "ann_date", "end_date", "symbol", "mkv", "amount", "stk_mkv_ratio", "stk_float_ratio"],
    )
    buf.clear()
    df = parse_dates(df, ["ann_date", "end_date"])
    df = df[df["ts_code"].notna() & df["end_date"].notna() & df["symbol"].notna()]
    df["symbol"] = df["symbol"].astype(str).str.strip()
    df = df[df["symbol"] != ""]
    df = df.drop_duplicates(["ts_code", "end_date", "ann_date", "symbol"], keep="last")
    df["source"] = "tushare"
    df["mkv_unit"] = "元"
    df["amount_unit"] = "股"
    df["ann_date_est"] = None
    df["ann_date_is_est"] = False
    return upsert(
        FundStockHolding.__table__,
        df,
        ["ts_code", "end_date", "ann_date", "symbol", "source"],
        update=True,
    )


def compute_stock_holding_ranks(engine=None, *, source: str | None = None) -> dict:
    """Deterministically compute `rank` (1-based) and `is_top10` within each
    `(ts_code, end_date, ann_date, source)` group ordered by
    `mkv DESC NULLS LAST, stk_mkv_ratio DESC NULLS LAST, symbol ASC`.

    Processes by distinct `end_date` (or year) in small batches to keep PostgreSQL memory/WAL bounded.
    """
    t0 = time.time()
    eng = engine or get_engine()
    src_clause = "WHERE source = :src" if source else ""
    params_base = {"src": source} if source else {}
    with eng.connect() as c:
        end_dates = [
            r[0] for r in c.execute(
                text(f"SELECT DISTINCT end_date FROM fund_stock_holding {src_clause} ORDER BY end_date"),
                params_base,
            )
        ]
    updated = 0
    for idx, ed in enumerate(end_dates, 1):
        p = {"ed": ed, **params_base}
        and_src = "AND source = :src" if source else ""
        with eng.begin() as c:
            c.execute(text("SET LOCAL work_mem = '256MB'"))
            res = c.execute(text(f"""
                WITH ranked AS (
                    SELECT id,
                           ROW_NUMBER() OVER (
                               PARTITION BY ts_code, end_date, ann_date, source
                               ORDER BY mkv DESC NULLS LAST, stk_mkv_ratio DESC NULLS LAST, symbol ASC
                           ) AS rk
                    FROM fund_stock_holding
                    WHERE end_date = :ed {and_src}
                )
                UPDATE fund_stock_holding h
                SET rank = r.rk, is_top10 = (r.rk <= 10)
                FROM ranked r
                WHERE h.id = r.id
                  AND (h.rank IS DISTINCT FROM r.rk OR h.is_top10 IS DISTINCT FROM (r.rk <= 10))
            """), p)
            updated += res.rowcount or 0
        if idx % 20 == 0 or idx == len(end_dates):
            log.info("compute_stock_holding_ranks %d/%d end_dates (last=%s) updated=%d (%.1fs)",
                     idx, len(end_dates), ed, updated, time.time() - t0)
    return {"end_dates": len(end_dates), "rows_updated": updated, "elapsed_s": round(time.time() - t0, 1)}


def ingest_fund_stock_holding_from_raw(
    *,
    raw_root: Path | None = None,
    recompute_ranks: bool = True,
    task_name: str = "m3_ingest_portfolio_raw",
    force: bool = False,
) -> dict:
    """Resumably bulk-ingest ALL archived Tushare `fund_portfolio` `.json.gz` files into `fund_stock_holding`.

    Ingests period files (19980331..20210930) first, then ts_code batch files (20141231..20260930).
    Uses `collect_task` per relative file path so interruptions resume without re-reading completed files.
    """
    t0 = time.time()
    eng = get_engine()
    root = raw_root or (settings.raw_dir / "tushare" / "fund_portfolio")
    all_files = sorted(root.rglob("*.json.gz")) if root.exists() else []
    done = set() if force else get_done_keys(task_name, engine=eng)
    pending = [fp for fp in all_files if fp.relative_to(root).as_posix() not in done]
    log.info("ingest_fund_stock_holding_from_raw: total_files=%d skipped=%d pending=%d",
             len(all_files), len(all_files) - len(pending), len(pending))

    FLUSH_AT = 200_000
    buf: list[tuple] = []
    batch_keys: list[tuple[str, int]] = []
    total_sent = 0
    files_done = 0

    def _commit_buf() -> None:
        nonlocal total_sent, files_done
        if buf:
            total_sent += _flush_stock_holding_chunk(eng, buf)
        if batch_keys:
            now_df = pd.DataFrame([
                {"task": task_name, "key": k, "status": "ok", "rows": n, "error": None}
                for k, n in batch_keys
            ])
            with eng.begin() as c:
                c.execute(text("""
                    INSERT INTO collect_task (task, key, status, rows, error, started_at, finished_at)
                    VALUES (:task, :key, 'ok', :rows, NULL, now(), now())
                    ON CONFLICT (task, key) DO UPDATE SET
                        status = 'ok', rows = EXCLUDED.rows, error = NULL, finished_at = now()
                """), now_df[["task", "key", "rows"]].to_dict("records"))
            files_done += len(batch_keys)
            batch_keys.clear()

    for fp in pending:
        rel = fp.relative_to(root).as_posix()
        with gzip.open(fp, "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        data = obj.get("data") or []
        if data:
            cols = obj["columns"]
            idx_map = [cols.index(k) for k in (
                "ts_code", "ann_date", "end_date", "symbol", "mkv", "amount", "stk_mkv_ratio", "stk_float_ratio"
            )]
            i0, i1, i2, i3, i4, i5, i6, i7 = idx_map
            for r in data:
                buf.append((r[i0], r[i1], r[i2], r[i3], r[i4], r[i5], r[i6], r[i7]))
        batch_keys.append((rel, len(data)))
        if len(buf) >= FLUSH_AT or len(batch_keys) >= 100:
            _commit_buf()
            if files_done % 500 < 100 or files_done == len(pending):
                log.info("ingest_stock_holding progress %d/%d files, rows_sent=%d (%.1fs)",
                         files_done, len(pending), total_sent, time.time() - t0)
    _commit_buf()

    rank_stats = None
    if recompute_ranks:
        rank_stats = compute_stock_holding_ranks(eng, source="tushare")

    with eng.connect() as c:
        db_rows = int(c.execute(text("SELECT count(*) FROM fund_stock_holding WHERE source='tushare'")).scalar_one())
    stats = {
        "total_files": len(all_files),
        "files_ingested": files_done,
        "rows_sent": total_sent,
        "db_tushare_rows": db_rows,
        "rank_stats": rank_stats,
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("ingest_fund_stock_holding_from_raw done: %s", stats)
    return stats


# ---------------------------------------------------------------------------
# 3. AkShare M3 Collectors (run AFTER Tushare completes per HANDOFF §0.7)
# ---------------------------------------------------------------------------

def collect_ak_scale_change_market(*, force: bool = False) -> dict:
    """Collect market-wide aggregate subscription/redemption/scale via `fund_scale_change_em`."""
    sse_dates = load_sse_open_dates()

    def _one(_k: str) -> int:
        df = akc.call("fund_scale_change_em")
        if df.empty:
            return 0
        out = pd.DataFrame({
            "ts_code": "MARKET",
            "end_date": pd.to_datetime(df["截止日期"], errors="coerce").dt.date,
            "source": "akshare",
            "ann_date": None,
            "fd_share": [to_decimal(v) for v in df["期末总份额"]],
            "share_unit": "亿份",
            "net_asset": [to_decimal(v) for v in df["期末净资产"]],
            "asset_unit": "亿元",
            "purchase_share": [to_decimal(v) for v in df["期间申购"]],
            "redeem_share": [to_decimal(v) for v in df["期间赎回"]],
            "fund_count": pd.to_numeric(df["基金家数"], errors="coerce").astype("Int64"),
            "fund_type": "MARKET_ALL",
            "market": "ALL",
        })
        out = out[out["end_date"].notna()].drop_duplicates(["ts_code", "end_date", "source"], keep="last")
        out["ann_date_est"] = [estimate_ann_date(d, sse_dates, report_type="auto") for d in out["end_date"]]
        out["ann_date_is_est"] = out["ann_date_est"].notna()
        return upsert(FundShareScale.__table__, out, ["ts_code", "end_date", "source"])

    return run_resumable("m3_ak_scale_change_market", ["all"], _one, workers=1, force=force, log_every=1)


def collect_ak_hold_structure_market(*, force: bool = False) -> dict:
    """Collect market-wide aggregate holder structure via `fund_hold_structure_em`."""
    sse_dates = load_sse_open_dates()

    def _one(_k: str) -> int:
        df = akc.call("fund_hold_structure_em")
        if df.empty:
            return 0
        # AkShare 1.20.73 column names carry typo '比列' instead of '比例' — handle both defensively
        c_inst = "机构持有比例" if "机构持有比例" in df.columns else "机构持有比列"
        c_ret = "个人持有比例" if "个人持有比例" in df.columns else "个人持有比列"
        c_int = "内部持有比例" if "内部持有比例" in df.columns else "内部持有比列"
        out = pd.DataFrame({
            "ts_code": "MARKET",
            "end_date": pd.to_datetime(df["截止日期"], errors="coerce").dt.date,
            "ann_date": None,
            "inst_ratio": [to_decimal(v) for v in df[c_inst]],
            "retail_ratio": [to_decimal(v) for v in df[c_ret]],
            "internal_ratio": [to_decimal(v) for v in df[c_int]],
            "total_share": [to_decimal(v) for v in df["总份额"]],
            "share_unit": "亿份",
            "fund_count": pd.to_numeric(df["基金家数"], errors="coerce").astype("Int64"),
            "source": "akshare",
        })
        out = out[out["end_date"].notna()].drop_duplicates(["ts_code", "end_date", "ann_date", "source"], keep="last")
        out["ann_date_est"] = [estimate_ann_date(d, sse_dates, report_type="auto") for d in out["end_date"]]
        out["ann_date_is_est"] = out["ann_date_est"].notna()
        return upsert(FundHolderStructure.__table__, out, ["ts_code", "end_date", "ann_date", "source"])

    return run_resumable("m3_ak_hold_structure_market", ["all"], _one, workers=1, force=force, log_every=1)


def collect_ak_hold_structure_individual(
    codes: list[str], *, force: bool = False, retry_failed_only: bool = False,
) -> dict:
    """Collect individual Eastmoney holder ratios in source percentage units."""
    with get_engine().connect() as c:
        known = c.execute(text("""
            SELECT ts_code, split_part(ts_code, '.', 1)
            FROM fund
            WHERE split_part(ts_code, '.', 1) IN (
                SELECT split_part(code, '.', 1) FROM unnest(CAST(:codes AS text[])) u(code)
            )
        """), {"codes": codes}).all()
    by_prefix: dict[str, list[str]] = defaultdict(list)
    for code, prefix in known:
        by_prefix[prefix].append(code)
    eligible = {
        code for code, prefix in known
        if len(by_prefix[prefix]) == 1 and re.fullmatch(r"[0-9]{6}", prefix)
    }
    skipped = sorted(set(codes) - eligible)
    sse_dates = load_sse_open_dates()

    def _one(tc: str) -> int:
        df = akc.call("fund_holder_structure_individual_em", symbol=tc.split(".")[0])
        if df.empty or df.iloc[0]["holders"] is None:
            return 0
        payload = df.iloc[0]["holders"]
        dates = payload["categories"]
        columns = {"机构持有比例": "inst_ratio", "个人持有比例": "retail_ratio", "内部持有比例": "internal_ratio"}
        series = {
            columns[row["name"]]: row["data"] for row in payload["series"] if row["name"] in columns
        }
        if any(len(values) != len(dates) for values in series.values()):
            raise ValueError(f"Eastmoney holder series length mismatch for {tc}")
        rows = []
        for i, raw_date in enumerate(dates):
            period = date.fromisoformat(raw_date)
            if period > date.today():
                raise ValueError(f"Invalid Eastmoney holder report date {raw_date!r} for {tc}")
            if (period.month, period.day) not in {(6, 30), (12, 31)}:
                # The same series can also contain listing disclosures. Only periodic
                # reports have the half-year / year-end announcement estimator below.
                continue
            ratios = {col: to_decimal(values[i]) for col, values in series.items()}
            if not any(value is not None for value in ratios.values()):
                continue
            if any(value is not None and not 0 <= value <= 100 for value in ratios.values()):
                raise ValueError(f"Invalid Eastmoney holder percentage for {tc} on {period}")
            rows.append({
                "ts_code": tc, "end_date": period, "ann_date": None,
                "ann_date_est": estimate_ann_date(period, sse_dates), "ann_date_is_est": True,
                "source": "eastmoney", **ratios,
            })
        if not rows:
            return 0
        out = pd.DataFrame(rows).drop_duplicates("end_date", keep="last")
        return upsert(FundHolderStructure.__table__, out, ["ts_code", "end_date", "ann_date", "source"])

    summary = run_resumable(
        "m3_eastmoney_holder_individual",
        list(dict.fromkeys(code for code in codes if code in eligible)), _one,
        workers=1, force=force, retry_failed_only=retry_failed_only,
    )
    return {**summary, "unmatched_or_ambiguous": skipped}


def collect_ak_null_status_meta(*, retry_failed_only: bool = False, force: bool = False) -> dict:
    """HANDOFF §6.4: Enrich `status IS NULL` funds that have NAV via `fund_individual_basic_info_xq`;
    flag `status IS NULL` funds without NAV as `suspected_invalid_code` in `data_quality_issue`.
    """
    eng = get_engine()
    with eng.connect() as c:
        with_nav = [
            r[0] for r in c.execute(text("""
                SELECT f.ts_code FROM fund f
                WHERE f.status IS NULL
                  AND EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code)
                ORDER BY f.ts_code
            """))
        ]
        without_nav = [
            r[0] for r in c.execute(text("""
                SELECT f.ts_code FROM fund f
                WHERE f.status IS NULL
                  AND NOT EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code)
                ORDER BY f.ts_code
            """))
        ]

    # Flag status-NULL funds without NAV as suspected_invalid_code (never delete per HANDOFF §6.4!)
    if without_nav:
        iss_df = pd.DataFrame([
            {
                "table_name": "fund",
                "ts_code": tc,
                "date": None,
                "rule": "suspected_invalid_code",
                "detail": "Tushare fund_basic status IS NULL and 0 rows in fund_nav (retained per HANDOFF §6.4)",
            }
            for tc in without_nav
        ])
        upsert(DataQualityIssue.__table__, iss_df, ["table_name", "ts_code", "date", "rule"])

    def _one(tc: str) -> int:
        sym = tc.split(".")[0]
        try:
            df = akc.call("fund_individual_basic_info_xq", symbol=sym)
        except Exception as e:
            if isinstance(e, (ValueError, KeyError, IndexError)):
                return 0
            raise
        if df.empty or "item" not in df.columns or "value" not in df.columns:
            return 0
        kv = {str(r["item"]).strip(): (None if pd.isna(r["value"]) else str(r["value"]).strip())
              for _, r in df.iterrows()}
        fd_raw = kv.get("成立时间") or kv.get("成立日期")
        fd = None
        if fd_raw:
            ts = pd.to_datetime(fd_raw[:10], errors="coerce")
            fd = ts.date() if pd.notna(ts) else None
        status_inf = "D" if any(k in str(kv) for k in ("已清盘", "终止", "清算")) else ("L" if fd else None)
        rec = pd.DataFrame([{
            "ts_code": tc,
            "source": "akshare_xq",
            "name": kv.get("基金名称") or kv.get("基金全称"),
            "fund_type": kv.get("基金类型"),
            "management": kv.get("基金公司"),
            "found_date": fd,
            "status_inferred": status_inf,
            "scale_text": kv.get("最新规模"),
            "raw_kv": kv,
        }])
        return upsert(FundMetaSupplement.__table__, rec, ["ts_code", "source"])

    res = run_resumable(
        "m3_ak_null_status_meta", with_nav, _one,
        workers=1, retry_failed_only=retry_failed_only, force=force, log_every=20,
    )
    res["flagged_suspected_invalid"] = len(without_nav)
    return res


def seed_tushare_operating_fees(engine=None) -> int:
    """Mirror Tushare `fund.m_fee` and `fund.c_fee` into `fund_fee_schedule` (`source='tushare'`),
    so AkShare fees sit side-by-side when conflicts occur (HANDOFF §6.4).
    """
    eng = engine or get_engine()
    with eng.begin() as c:
        r1 = c.execute(text("""
            INSERT INTO fund_fee_schedule (ts_code, fee_type, cond_raw, rate, raw_rate, source, fetched_at)
            SELECT ts_code, '管理费', '年费率', m_fee, m_fee::text || '%', 'tushare', now()
            FROM fund WHERE m_fee IS NOT NULL
            ON CONFLICT (ts_code, fee_type, cond_raw, source) DO UPDATE SET
                rate = EXCLUDED.rate, raw_rate = EXCLUDED.raw_rate, fetched_at = now()
        """))
        r2 = c.execute(text("""
            INSERT INTO fund_fee_schedule (ts_code, fee_type, cond_raw, rate, raw_rate, source, fetched_at)
            SELECT ts_code, '托管费', '年费率', c_fee, c_fee::text || '%', 'tushare', now()
            FROM fund WHERE c_fee IS NOT NULL
            ON CONFLICT (ts_code, fee_type, cond_raw, source) DO UPDATE SET
                rate = EXCLUDED.rate, raw_rate = EXCLUDED.raw_rate, fetched_at = now()
        """))
    total = (r1.rowcount or 0) + (r2.rowcount or 0)
    log.info("seed_tushare_operating_fees upserted=%d", total)
    return total


def _parse_operating_fee_df(tc: str, df: pd.DataFrame) -> list[dict]:
    """Parse Eastmoney `fund_fee_em(indicator='运作费用')` flat key-value table."""
    out: list[dict] = []
    if df.empty:
        return out
    vals = [str(v).strip() for v in df.to_numpy().ravel()]
    label_map = {
        "管理费率": "管理费",
        "托管费率": "托管费",
        "销售服务费率": "销售服务费",
    }
    for i in range(0, len(vals) - 1, 2):
        lbl, raw_r = vals[i], vals[i + 1]
        ft = label_map.get(lbl)
        if not ft:
            continue
        if is_placeholder_fee_text(raw_r):
            continue
        rate, fixed = parse_fee_rate(raw_r)
        out.append({
            "ts_code": tc,
            "fee_type": ft,
            "cond_min": None,
            "cond_max": None,
            "cond_unit": None,
            "cond_raw": "年费率",
            "rate": rate,
            "fixed_fee": fixed,
            "raw_rate": raw_r,
            "source": "akshare",
        })
    return out


def _parse_tiered_fee_df(tc: str, fee_type: str, df: pd.DataFrame) -> list[dict]:
    out: list[dict] = []
    if df.empty:
        return out
    cols = list(df.columns)
    c_cond = next((c for c in cols if any(k in str(c) for k in ("适用金额", "适用期限", "持有期限", "金额", "期限"))), cols[0])
    c_rate = next((c for c in cols if "费率" in str(c)), cols[-1])
    for _, row in df.iterrows():
        cond_raw = str(row[c_cond]).strip() if pd.notna(row[c_cond]) else "---"
        raw_r = str(row[c_rate]).strip() if pd.notna(row[c_rate]) else ""
        rate, fixed = parse_fee_rate(raw_r)
        cmin, cmax, cunit = parse_fee_condition(cond_raw)
        if rate is None and fixed is None and not raw_r:
            continue
        out.append({
            "ts_code": tc,
            "fee_type": fee_type,
            "cond_min": cmin,
            "cond_max": cmax,
            "cond_unit": cunit,
            "cond_raw": cond_raw[:128],
            "rate": rate,
            "fixed_fee": fixed,
            "raw_rate": raw_r[:128],
            "source": "akshare",
        })
    return out


def collect_ak_fees(
    codes: list[str],
    *,
    operating_only: bool = False,
    task_name: str = "m3_ak_fee_em",
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect fee schedules from Eastmoney via `fund_fee_em`.

    When `operating_only=True` (1 call/fund), fetches `运作费用` (管理费/托管费/销售服务费) —
    ideal for quickly filling the 6,476 Tushare null-`m_fee` funds (HANDOFF §6.4).
    When `operating_only=False`, also collects `申购费率（前端）`, `申购费率（后端）`, `赎回费率`, `认购费率`.
    """
    indicators = [("运作费用", None)] if operating_only else [
        ("运作费用", None),
        ("申购费率（前端）", "申购费_前端"),
        ("申购费率（后端）", "申购费_后端"),
        ("赎回费率", "赎回费"),
        ("认购费率", "认购费"),
    ]

    def _one(tc: str) -> int:
        sym = tc.split(".")[0]
        if not (len(sym) == 6 and sym.isdigit()):
            return 0
        recs: list[dict] = []
        avail_inds: set[str] | None = None
        for ind, ftype in indicators:
            if avail_inds is not None and ind not in avail_inds:
                # For front-load-only funds, Eastmoney exposes '申购费率' instead of '申购费率（前端）'
                if ind == "申购费率（前端）" and "申购费率" in avail_inds:
                    ind = "申购费率"
                else:
                    continue
            try:
                df = akc.call("fund_fee_em", symbol=sym, indicator=ind)
            except Exception as exc:
                ename = type(exc).__name__
                msg = str(exc)
                # Expected when a fund lacks a specific fee table (e.g. C-share has no front-load fee)
                if ename in ("InvalidParameterError", "ValueError", "KeyError", "IndexError") or "没有“" in msg:
                    if "可选的 indicator 有：" in msg:
                        raw_opts = msg.split("可选的 indicator 有：", 1)[1].strip()
                        avail_inds = {o.strip() for o in raw_opts.split("、") if o.strip() and o.strip() != "无"}
                        if ind == "申购费率（前端）" and "申购费率" in avail_inds:
                            try:
                                df_fb = akc.call("fund_fee_em", symbol=sym, indicator="申购费率")
                                recs.extend(_parse_tiered_fee_df(tc, "申购费_前端", df_fb))
                            except Exception as exc2:
                                if not (type(exc2).__name__ in ("InvalidParameterError", "ValueError", "KeyError", "IndexError") or "没有“" in str(exc2)):
                                    raise
                    continue
                raise
            if ind == "运作费用":
                recs.extend(_parse_operating_fee_df(tc, df))
            else:
                recs.extend(_parse_tiered_fee_df(tc, ftype or ind, df))
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "fee_type", "cond_raw", "source"], keep="last")
        return upsert(FundFeeSchedule.__table__, out, ["ts_code", "fee_type", "cond_raw", "source"])

    return run_resumable(
        task_name, sorted(set(codes)), _one,
        workers=1, retry_failed_only=retry_failed_only, force=force, log_every=200,
    )


def detect_fee_conflicts(engine=None, *, tol_pct: float = 0.005) -> int:
    """Compare Tushare `fund.m_fee`/`c_fee` vs AkShare `fund_fee_schedule` and log `fee_conflict`."""
    eng = engine or get_engine()
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT t.ts_code, t.fee_type, t.rate AS ts_rate, a.rate AS ak_rate
            FROM fund_fee_schedule t
            JOIN fund_fee_schedule a
              ON a.ts_code = t.ts_code AND a.fee_type = t.fee_type
             AND a.cond_raw = t.cond_raw AND a.source = 'akshare'
            WHERE t.source = 'tushare'
              AND t.rate IS NOT NULL AND a.rate IS NOT NULL
              AND ABS(t.rate - a.rate) > :tol
            ORDER BY t.ts_code, t.fee_type
        """), {"tol": tol_pct}).fetchall()
    if not rows:
        return 0
    # Aggregate multiple conflicts per fund into one issue row per rule if same date=NULL
    by_code: dict[str, list[str]] = defaultdict(list)
    for tc, ft, tr, ar in rows:
        by_code[tc].append(f"{ft}:tushare={tr}% vs akshare={ar}%")
    iss_df = pd.DataFrame([
        {
            "table_name": "fund_fee_schedule",
            "ts_code": tc,
            "date": None,
            "rule": "fee_conflict",
            "detail": "; ".join(parts),
        }
        for tc, parts in sorted(by_code.items())
    ])
    return upsert(DataQualityIssue.__table__, iss_df, ["table_name", "ts_code", "date", "rule"])


def collect_ak_bond_holdings(
    codes: list[str],
    years: list[str],
    *,
    task_name: str = "m3_ak_bond_hold",
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect per-fund bond holdings via `fund_portfolio_bond_hold_em(symbol, date=year)`."""
    sse_dates = load_sse_open_dates()
    keys = [f"{tc}|{y}" for tc in sorted(set(codes)) for y in sorted(years)]

    def _one(key: str) -> int:
        tc, y = key.split("|", 1)
        sym = tc.split(".")[0]
        if not (len(sym) == 6 and sym.isdigit()):
            return 0
        try:
            df = akc.call("fund_portfolio_bond_hold_em", symbol=sym, date=y)
        except Exception as exc:
            if type(exc).__name__ in ("ValueError", "KeyError", "IndexError"):
                return 0
            raise
        if df.empty or "债券代码" not in df.columns:
            return 0
        recs = []
        for _, r in df.iterrows():
            q_lbl = str(r.get("季度") or "").strip()
            ed, q_num = parse_quarter_label(q_lbl)
            bc = str(r.get("债券代码") or "").strip()
            if ed is None or not bc:
                continue
            # Conservative auto estimate (Q1/Q3=15 workdays, 06-30=08-31, 12-31=next 03-31)
            est = estimate_ann_date(ed, sse_dates, report_type="auto")
            recs.append({
                "ts_code": tc,
                "end_date": ed,
                "ann_date": None,
                "ann_date_est": est,
                "ann_date_is_est": est is not None,
                "bond_code": bc[:32],
                "bond_name": (str(r.get("债券名称")).strip()[:128] if pd.notna(r.get("债券名称")) else None),
                "nav_ratio": to_decimal(r.get("占净值比例")),
                "mkv": to_decimal(r.get("持仓市值")),
                "mkv_unit": "万元",
                "rank": int(r["序号"]) if pd.notna(r.get("序号")) and str(r["序号"]).isdigit() else None,
                "quarter_label": q_lbl[:64] if q_lbl else None,
                "source": "akshare",
            })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "bond_code", "source"], keep="last")
        return upsert(FundBondHolding.__table__, out, ["ts_code", "end_date", "ann_date", "bond_code", "source"])

    return run_resumable(task_name, keys, _one, workers=1, retry_failed_only=retry_failed_only, force=force, log_every=200)


def collect_ak_industry_alloc(
    codes: list[str],
    years: list[str],
    *,
    task_name: str = "m3_ak_industry_alloc",
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect per-fund industry allocation via `fund_portfolio_industry_allocation_em(symbol, date=year)`."""
    sse_dates = load_sse_open_dates()
    keys = [f"{tc}|{y}" for tc in sorted(set(codes)) for y in sorted(years)]

    def _one(key: str) -> int:
        tc, y = key.split("|", 1)
        sym = tc.split(".")[0]
        if not (len(sym) == 6 and sym.isdigit()):
            return 0
        try:
            df = akc.call("fund_portfolio_industry_allocation_em", symbol=sym, date=y)
        except Exception as exc:
            if type(exc).__name__ in ("ValueError", "KeyError", "IndexError"):
                return 0
            raise
        if df.empty or "行业类别" not in df.columns:
            return 0
        _ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
        recs = []
        for _, r in df.iterrows():
            raw_dt = str(r.get("截止时间") or "").strip()
            ind = str(r.get("行业类别") or "").strip()
            if not _ISO_DATE_RE.match(raw_dt) or not ind or _ISO_DATE_RE.match(ind):
                continue
            ts = pd.to_datetime(raw_dt, format="%Y-%m-%d", errors="coerce")
            if pd.isna(ts):
                continue
            nav_rat = to_decimal(r.get("占净值比例"))
            mkv_val = to_decimal(r.get("市值"))
            if nav_rat is None and mkv_val is None:
                continue
            ed = ts.date()
            est = estimate_ann_date(ed, sse_dates, report_type="auto", non_quarter_workdays=15)
            recs.append({
                "ts_code": tc,
                "end_date": ed,
                "ann_date": None,
                "ann_date_est": est,
                "ann_date_is_est": est is not None,
                "industry": ind[:128],
                "nav_ratio": nav_rat,
                "mkv": mkv_val,
                "mkv_unit": "万元",
                "rank": int(r["序号"]) if pd.notna(r.get("序号")) and str(r["序号"]).isdigit() else None,
                "source": "akshare",
            })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "industry", "source"], keep="last")
        return upsert(FundIndustryAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "industry", "source"])

    return run_resumable(task_name, keys, _one, workers=1, retry_failed_only=retry_failed_only, force=force, log_every=200)


def collect_ak_asset_alloc(
    codes: list[str],
    quarter_dates: list[str],
    *,
    task_name: str = "m3_ak_asset_alloc",
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect per-fund asset allocation via `fund_individual_detail_hold_xq(symbol, date=YYYYMMDD)`."""
    sse_dates = load_sse_open_dates()
    keys = [f"{tc}|{d}" for tc in sorted(set(codes)) for d in sorted(quarter_dates)]

    def _one(key: str) -> int:
        tc, ds = key.split("|", 1)
        sym = tc.split(".")[0]
        if not (len(sym) == 6 and sym.isdigit()):
            return 0
        try:
            df = akc.call("fund_individual_detail_hold_xq", symbol=sym, date=ds)
        except Exception as exc:
            if type(exc).__name__ in ("ValueError", "KeyError", "IndexError"):
                return 0
            raise
        if df.empty or "资产类型" not in df.columns:
            return 0
        ed = date(int(ds[:4]), int(ds[4:6]), int(ds[6:8]))
        est = estimate_ann_date(ed, sse_dates, report_type="auto")
        recs = []
        for _, r in df.iterrows():
            at = str(r.get("资产类型") or "").strip()
            if not at:
                continue
            recs.append({
                "ts_code": tc,
                "end_date": ed,
                "ann_date": None,
                "ann_date_est": est,
                "ann_date_is_est": est is not None,
                "asset_type": at[:64],
                "ratio": to_decimal(r.get("仓位占比")),
                "mkv": None,
                "mkv_unit": None,
                "source": "akshare_xq",
            })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "asset_type", "source"], keep="last")
        return upsert(FundAssetAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "asset_type", "source"])

    return run_resumable(task_name, keys, _one, workers=1, retry_failed_only=retry_failed_only, force=force, log_every=200)


def collect_ak_stock_holdings_supplement(
    codes: list[str],
    years: list[str],
    *,
    task_name: str = "m3_ak_stock_hold_supp",
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect Eastmoney stock holdings via `fund_portfolio_hold_em` (`source='akshare'`)
    for cross-checking / known Tushare upstream gaps (e.g. `110011.OF`).
    """
    sse_dates = load_sse_open_dates()
    keys = [f"{tc}|{y}" for tc in sorted(set(codes)) for y in sorted(years)]

    def _one(key: str) -> int:
        tc, y = key.split("|", 1)
        sym = tc.split(".")[0]
        if not (len(sym) == 6 and sym.isdigit()):
            return 0
        try:
            df = akc.call("fund_portfolio_hold_em", symbol=sym, date=y)
        except Exception as exc:
            if type(exc).__name__ in ("ValueError", "KeyError", "IndexError"):
                return 0
            raise
        if df.empty or "股票代码" not in df.columns:
            return 0
        recs = []
        for _, r in df.iterrows():
            ed, _ = parse_quarter_label(str(r.get("季度") or ""))
            sc = str(r.get("股票代码") or "").strip()
            if ed is None or not sc:
                continue
            est = estimate_ann_date(ed, sse_dates, report_type="auto")
            recs.append({
                "ts_code": tc,
                "end_date": ed,
                "ann_date": None,
                "ann_date_est": est,
                "ann_date_is_est": est is not None,
                "symbol": sc[:32],
                "stock_name": (str(r.get("股票名称")).strip()[:128] if pd.notna(r.get("股票名称")) else None),
                "mkv": to_decimal(r.get("持仓市值")),
                "mkv_unit": "万元",
                "amount": to_decimal(r.get("持股数")),
                "amount_unit": "万股",
                "stk_mkv_ratio": to_decimal(r.get("占净值比例")),
                "stk_float_ratio": None,
                "source": "akshare",
            })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "symbol", "source"], keep="last")
        # Assign deterministic rank & is_top10 within each (ts_code, end_date)
        out["_mkv_sort"] = out["mkv"].apply(lambda x: float(x) if x is not None else -1.0)
        out["_rat_sort"] = out["stk_mkv_ratio"].apply(lambda x: float(x) if x is not None else -1.0)
        out = out.sort_values(["ts_code", "end_date", "_mkv_sort", "_rat_sort", "symbol"],
                              ascending=[True, True, False, False, True])
        out["rank"] = out.groupby(["ts_code", "end_date"]).cumcount() + 1
        out["is_top10"] = out["rank"] <= 10
        out = out.drop(columns=["_mkv_sort", "_rat_sort"])
        return upsert(FundStockHolding.__table__, out, ["ts_code", "end_date", "ann_date", "symbol", "source"])

    return run_resumable(task_name, keys, _one, workers=1, retry_failed_only=retry_failed_only, force=force, log_every=200)


def crosscheck_missing_managers_with_em(engine=None, *, use_cached_raw: bool = True) -> dict:
    """HANDOFF §4: Cross-check the funds with zero `fund_manager` rows against AkShare `fund_manager_em`."""
    eng = engine or get_engine()
    raw_dir = settings.raw_dir / "akshare" / "fund_manager_em"
    raw_files = sorted(raw_dir.rglob("*.json.gz")) if (use_cached_raw and raw_dir.exists()) else []
    if raw_files:
        with gzip.open(raw_files[-1], "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        em_df = pd.DataFrame(obj["data"], columns=obj["columns"])
    else:
        em_df = akc.call("fund_manager_em")

    em_by_code: dict[str, list[str]] = defaultdict(list)
    if not em_df.empty and "现任基金代码" in em_df.columns:
        for _, r in em_df.iterrows():
            code6 = str(r["现任基金代码"]).strip().zfill(6)
            nm = str(r["姓名"]).strip() if pd.notna(r.get("姓名")) else ""
            co = str(r["所属公司"]).strip() if pd.notna(r.get("所属公司")) else ""
            if nm:
                em_by_code[code6].append(f"{nm}({co})")

    with eng.connect() as c:
        missing = c.execute(text("""
            SELECT f.ts_code, f.name, f.fund_type, f.status
            FROM fund f
            WHERE NOT EXISTS (SELECT 1 FROM fund_manager m WHERE m.ts_code = f.ts_code)
            ORDER BY f.ts_code
        """)).fetchall()

    matched = []
    unmatched = []
    issues = []
    for tc, nm, ft, st in missing:
        c6 = tc.split(".")[0]
        hits = sorted(set(em_by_code.get(c6, [])))
        if hits:
            matched.append({"ts_code": tc, "name": nm, "status": st, "em_managers": hits})
            issues.append({
                "table_name": "fund_manager",
                "ts_code": tc,
                "date": None,
                "rule": "missing_manager_found_in_akshare",
                "detail": f"status={st} fund_type={ft} em_current_managers={', '.join(hits[:10])}",
            })
        else:
            unmatched.append(tc)
            issues.append({
                "table_name": "fund_manager",
                "ts_code": tc,
                "date": None,
                "rule": "missing_manager_both_sources",
                "detail": f"status={st} fund_type={ft} absent from Tushare fund_manager and AkShare fund_manager_em",
            })

    if issues:
        upsert(DataQualityIssue.__table__, pd.DataFrame(issues), ["table_name", "ts_code", "date", "rule"])
    stats = {
        "em_rows": len(em_df),
        "tushare_missing_manager_funds": len(missing),
        "found_in_akshare_em": len(matched),
        "absent_in_both": len(unmatched),
        "matched_samples": matched[:10],
    }
    log.info("crosscheck_missing_managers_with_em done: %s", stats)
    return stats


def collect_ak_cninfo_asset_alloc_market(*, use_cached_raw: bool = True, force: bool = False) -> dict:
    """Ingest market-wide asset allocation (77 quarters) via `fund_report_asset_allocation_cninfo`."""
    sse_dates = load_sse_open_dates()

    def _one(_k: str) -> int:
        raw_dir = settings.raw_dir / "akshare" / "fund_report_asset_allocation_cninfo"
        files = sorted(raw_dir.rglob("*.json.gz")) if (use_cached_raw and raw_dir.exists()) else []
        if files:
            with gzip.open(files[-1], "rt", encoding="utf-8") as fh:
                obj = json.load(fh)
            df = pd.DataFrame(obj["data"], columns=obj["columns"])
        else:
            df = akc.call("fund_report_asset_allocation_cninfo")
        if df.empty:
            return 0
        col_map = [
            ("股票权益类占净资产比例", "股票"),
            ("债券固定收益类占净资产比例", "债券"),
            ("现金货币类占净资产比例", "现金"),
        ]
        recs = []
        for _, r in df.iterrows():
            ts = pd.to_datetime(r.get("报告期"), errors="coerce")
            if pd.isna(ts):
                continue
            ed = ts.date()
            est = estimate_ann_date(ed, sse_dates, report_type="auto")
            tot_nav = to_decimal(r.get("基金市场净资产规模"))  # 亿元
            for col, at in col_map:
                if col not in df.columns:
                    continue
                rat = to_decimal(r.get(col))
                if rat is None:
                    continue
                mkv = (tot_nav * rat / Decimal("100")).quantize(Decimal("0.0001")) if tot_nav is not None else None
                recs.append({
                    "ts_code": "MARKET",
                    "end_date": ed,
                    "ann_date": None,
                    "ann_date_est": est,
                    "ann_date_is_est": est is not None,
                    "asset_type": at,
                    "ratio": rat,
                    "mkv": mkv,
                    "mkv_unit": "亿元" if mkv is not None else None,
                    "source": "akshare_cninfo",
                })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "asset_type", "source"], keep="last")
        return upsert(FundAssetAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "asset_type", "source"])

    return run_resumable("m3_ak_cninfo_asset_market", ["all"], _one, workers=1, force=force, log_every=1)


def collect_ak_cninfo_industry_alloc_market(
    quarter_dates: list[str] | None = None,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    """Collect market-wide CSRC sector allocation per quarter via `fund_report_industry_allocation_cninfo`."""
    sse_dates = load_sse_open_dates()
    if quarter_dates is None:
        quarter_dates = [
            f"{y}{md}"
            for y in range(2016, 2027)
            for md in ("0331", "0630", "0930", "1231")
            if f"{y}{md}" <= "20260930"
        ]

    def _one(ds: str) -> int:
        try:
            df = akc.call("fund_report_industry_allocation_cninfo", date=ds)
        except Exception as exc:
            if type(exc).__name__ in ("ValueError", "KeyError", "IndexError"):
                return 0
            raise
        if df.empty or "证监会行业名称" not in df.columns:
            return 0
        ed = date(int(ds[:4]), int(ds[4:6]), int(ds[6:8]))
        est = estimate_ann_date(ed, sse_dates, report_type="auto")
        recs = []
        for idx, (_, r) in enumerate(df.iterrows(), 1):
            ind = str(r.get("证监会行业名称") or "").strip()
            if not ind:
                continue
            recs.append({
                "ts_code": "MARKET",
                "end_date": ed,
                "ann_date": None,
                "ann_date_est": est,
                "ann_date_is_est": est is not None,
                "industry": ind[:128],
                "nav_ratio": to_decimal(r.get("占净资产比例")),
                "mkv": to_decimal(r.get("行业规模")),
                "mkv_unit": "亿元",
                "rank": idx,
                "source": "akshare_cninfo",
            })
        if not recs:
            return 0
        out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "industry", "source"], keep="last")
        return upsert(FundIndustryAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "industry", "source"])

    return run_resumable(
        "m3_ak_cninfo_industry_market", quarter_dates, _one,
        workers=1, retry_failed_only=retry_failed_only, force=force, log_every=20,
    )


_CN_DATE_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")


def collect_ak_null_status_overview_em(
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    use_cached_purchase: bool = True,
) -> dict:
    """HANDOFF §6.4: Enrich `status IS NULL` funds that have NAV via Eastmoney
    `fund_overview_em(symbol)` + cached `fund_purchase_em` (saves to `fund_meta_supplement`
    with `source='akshare_em'` and also extracts operating fees into `fund_fee_schedule`).
    """
    eng = get_engine()
    with eng.connect() as c:
        with_nav = [
            r[0] for r in c.execute(text("""
                SELECT f.ts_code FROM fund f
                WHERE f.status IS NULL
                  AND EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code)
                ORDER BY f.ts_code
            """))
        ]

    # Load market-wide fund_purchase_em snapshot for purchase/redemption status
    pur_map: dict[str, dict] = {}
    pur_dir = settings.raw_dir / "akshare" / "fund_purchase_em"
    pur_files = sorted(pur_dir.rglob("*.json.gz")) if (use_cached_purchase and pur_dir.exists()) else []
    if pur_files:
        with gzip.open(pur_files[-1], "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        pdf = pd.DataFrame(obj["data"], columns=obj["columns"])
    else:
        pdf = akc.call("fund_purchase_em")
    if not pdf.empty and "基金代码" in pdf.columns:
        for _, r in pdf.iterrows():
            c6 = str(r["基金代码"]).strip().zfill(6)
            pur_map[c6] = {
                "基金简称": None if pd.isna(r.get("基金简称")) else str(r["基金简称"]),
                "基金类型": None if pd.isna(r.get("基金类型")) else str(r["基金类型"]),
                "申购状态": None if pd.isna(r.get("申购状态")) else str(r["申购状态"]),
                "赎回状态": None if pd.isna(r.get("赎回状态")) else str(r["赎回状态"]),
                "手续费": None if pd.isna(r.get("手续费")) else str(r["手续费"]),
            }

    def _one(tc: str) -> int:
        sym = tc.split(".")[0]
        kv: dict[str, str | None] = {}
        ov_ok = False
        if len(sym) == 6 and sym.isdigit():
            try:
                odf = akc.call("fund_overview_em", symbol=sym)
                if not odf.empty:
                    ov_ok = True
                    for col, val in odf.iloc[0].to_dict().items():
                        kv[str(col)] = None if pd.isna(val) else str(val).strip()
            except Exception as exc:
                if type(exc).__name__ not in ("ValueError", "KeyError", "IndexError", "InvalidParameterError"):
                    raise
        pinfo = pur_map.get(sym)
        if pinfo:
            kv["_purchase_em"] = json.dumps(pinfo, ensure_ascii=False)
        if not ov_ok and not pinfo:
            return 0

        fd = None
        fd_raw = kv.get("成立日期/规模") or kv.get("成立日期") or ""
        m_dt = _CN_DATE_RE.search(fd_raw)
        if m_dt:
            fd = date(int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3)))
        else:
            ts = pd.to_datetime(fd_raw[:10], errors="coerce")
            if pd.notna(ts):
                fd = ts.date()

        pur_st = (pinfo or {}).get("申购状态") or ""
        red_st = (pinfo or {}).get("赎回状态") or ""
        if any(k in (fd_raw + str(kv.get("净资产规模") or "")) for k in ("已终止", "已清盘", "清算")):
            status_inf = "D"
        elif pur_st or red_st or fd is not None:
            status_inf = "L"
        else:
            status_inf = None

        rec = pd.DataFrame([{
            "ts_code": tc,
            "source": "akshare_em",
            "name": (kv.get("基金简称") or (pinfo or {}).get("基金简称") or kv.get("基金全称") or "")[:128] or None,
            "fund_type": (kv.get("基金类型") or (pinfo or {}).get("基金类型") or "")[:64] or None,
            "management": (kv.get("基金管理人") or "")[:128] or None,
            "found_date": fd,
            "status_inferred": status_inf,
            "scale_text": (kv.get("净资产规模") or "")[:64] or None,
            "raw_kv": kv,
        }])
        n = upsert(FundMetaSupplement.__table__, rec, ["ts_code", "source"])

        # Also extract operating fees returned by fund_overview_em into fund_fee_schedule
        fee_recs = []
        for lbl, ftype in (("管理费率", "管理费"), ("托管费率", "托管费"), ("销售服务费率", "销售服务费")):
            raw_r = kv.get(lbl)
            if not raw_r:
                continue
            rate, fixed = parse_fee_rate(raw_r)
            if rate is not None or fixed is not None:
                fee_recs.append({
                    "ts_code": tc,
                    "fee_type": ftype,
                    "cond_min": None,
                    "cond_max": None,
                    "cond_unit": None,
                    "cond_raw": "年费率",
                    "rate": rate,
                    "fixed_fee": fixed,
                    "raw_rate": raw_r[:128],
                    "source": "akshare",
                })
        if fee_recs:
            fdf = pd.DataFrame(fee_recs).drop_duplicates(["ts_code", "fee_type", "cond_raw", "source"], keep="last")
            upsert(FundFeeSchedule.__table__, fdf, ["ts_code", "fee_type", "cond_raw", "source"])
        return n

    return run_resumable(
        "m3_ak_null_status_em", with_nav, _one,
        workers=1, retry_failed_only=retry_failed_only, force=force, log_every=20,
    )


def collect_quarterly_tushare_incremental(
    start_date: str,
    end_date: str | None = None,
    *,
    share_batch_size: int = 100,
    portfolio_batch_size: int = 50,
    workers: int | None = None,
    force: bool = True,
    task_prefix: str = "m7_qtr_ts",
) -> dict:
    """Incremental Tushare `fund_share` & `fund_portfolio` update during quarterly disclosure windows.

    Queries live funds in multi-code batches bounded by `start_date`/`end_date`, archives raw
    `.json.gz` via `tushare_client.query`, and directly upserts normalized rows into
    `fund_share_scale` and `fund_stock_holding`. Aborts immediately on `FatalTaskError`.
    """
    eng = get_engine()
    sd = start_date.replace("-", "")
    ed = end_date.replace("-", "") if end_date else date.today().strftime("%Y%m%d")
    w = workers if workers is not None else settings.tushare_workers
    sse_dates = load_sse_open_dates(eng)
    ann_cache: dict[date, date | None] = {}

    def _est(d: date | None) -> date | None:
        if d is None:
            return None
        if d not in ann_cache:
            ann_cache[d] = estimate_ann_date(d, sse_dates, report_type="auto")
        return ann_cache[d]

    with eng.connect() as c:
        live_rows = c.execute(text("""
            SELECT ts_code, fund_type FROM fund
            WHERE status = 'L' OR status IS NULL
            ORDER BY ts_code
        """)).fetchall()

    all_live = [r[0] for r in live_rows]
    non_money_live = [r[0] for r in live_rows if r[1] not in AMORTIZED_TYPES]

    share_bmap = _make_batch_map(all_live, share_batch_size, prefix="sh")
    pf_bmap = _make_batch_map(non_money_live, portfolio_batch_size, prefix="pf")

    def _share_batch(k: str) -> int:
        df = tsc.query(
            "fund_share", paged=True, page_size=3000,
            ts_code=",".join(share_bmap[k]), start_date=sd, end_date=ed,
        )
        if df.empty:
            return 0
        out = df.rename(columns={"trade_date": "end_date"}).copy()
        out = parse_dates(out, ["end_date"])
        out = out[out["ts_code"].notna() & out["end_date"].notna()]
        if out.empty:
            return 0
        out = out.drop_duplicates(["ts_code", "end_date"], keep="last")
        out["source"] = "tushare"
        out["share_unit"] = "万份"
        out["ann_date"] = None
        if "market" not in out.columns:
            out["market"] = None
        out["ann_date_est"] = [
            _est(d) if (mk != "E" or (d.month, d.day) in ((3, 31), (6, 30), (9, 30), (12, 31))) else None
            for d, mk in zip(out["end_date"], out["market"])
        ]
        out["ann_date_is_est"] = out["ann_date_est"].notna()
        return upsert(FundShareScale.__table__, out, ["ts_code", "end_date", "source"])

    def _pf_upsert_codes(codes_sub: list[str]) -> int:
        try:
            df = tsc.query(
                "fund_portfolio", paged=True, page_size=8000,
                ts_code=",".join(codes_sub), start_date=sd, end_date=ed,
            )
        except FatalTaskError:
            raise
        except Exception as exc:
            if _is_offset_limit_error(exc) and len(codes_sub) > 1:
                mid = len(codes_sub) // 2
                return _pf_upsert_codes(codes_sub[:mid]) + _pf_upsert_codes(codes_sub[mid:])
            raise
        if df.empty:
            return 0
        need_cols = ["ts_code", "ann_date", "end_date", "symbol", "mkv", "amount", "stk_mkv_ratio", "stk_float_ratio"]
        for c in need_cols:
            if c not in df.columns:
                df[c] = None
        buf = list(df[need_cols].itertuples(index=False, name=None))
        return _flush_stock_holding_chunk(eng, buf)

    def _pf_batch(k: str) -> int:
        return _pf_upsert_codes(pf_bmap[k])

    share_res = run_resumable(
        f"{task_prefix}_share", list(share_bmap.keys()), _share_batch,
        workers=w, force=force, log_every=100, engine=eng,
    )
    # Incrementally merge recent `fund_nav.net_asset` (元) into `fund_share_scale`
    sd_date = date(int(sd[:4]), int(sd[4:6]), int(sd[6:8]))
    nav_merged = 0
    with eng.begin() as c:
        res_m = c.execute(text("""
            INSERT INTO fund_share_scale (
                ts_code, end_date, source, ann_date, ann_date_est, ann_date_is_est,
                net_asset, asset_unit, fetched_at
            )
            SELECT
                n.ts_code, n.nav_date, 'tushare', n.ann_date, NULL, false,
                n.net_asset, '元', now()
            FROM fund_nav n
            WHERE n.nav_date >= :d0 AND n.net_asset IS NOT NULL
            ON CONFLICT (ts_code, end_date, source) DO UPDATE SET
                net_asset = EXCLUDED.net_asset,
                asset_unit = '元',
                ann_date = COALESCE(fund_share_scale.ann_date, EXCLUDED.ann_date),
                ann_date_is_est = CASE
                    WHEN COALESCE(fund_share_scale.ann_date, EXCLUDED.ann_date) IS NOT NULL THEN false
                    ELSE fund_share_scale.ann_date_is_est
                END,
                fetched_at = now()
        """), {"d0": sd_date})
        nav_merged = int(res_m.rowcount or 0)
    pf_res = run_resumable(
        f"{task_prefix}_portfolio", list(pf_bmap.keys()), _pf_batch,
        workers=w, force=force, log_every=200, engine=eng,
    )
    return {"share": share_res, "nav_net_asset_merged": nav_merged, "portfolio": pf_res}
