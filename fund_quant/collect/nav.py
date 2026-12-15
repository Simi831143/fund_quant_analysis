"""Milestone 2 collectors: fund_nav (backfill & daily), fund_dividend, fund_split."""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import select, text

from ..config import settings
from ..db import get_engine
from ..models import Fund, FundDividend, FundNav, FundSplit
from ..sources import akshare_client as akc
from ..sources import tushare_client as tsc
from .checkpoint import run_resumable
from .upsert import parse_dates, upsert

log = logging.getLogger(__name__)

DIV_DATE_COLS = [
    "ann_date", "imp_anndate", "base_date", "record_date", "ex_date",
    "pay_date", "earpay_date", "net_ex_date", "account_date",
]
_SPLIT_RATIO_RE = re.compile(r"1\s*:\s*([0-9]+(?:\.[0-9]+)?)")


def _all_fund_codes() -> list[str]:
    with get_engine().connect() as c:
        return [r[0] for r in c.execute(select(Fund.ts_code).order_by(Fund.ts_code))]


def _code6_to_ts_codes() -> dict[str, list[str]]:
    """Map 6-digit fund code -> all matching ts_codes in `fund` table."""
    mapping: dict[str, list[str]] = {}
    with get_engine().connect() as c:
        for (code,) in c.execute(select(Fund.ts_code).order_by(Fund.ts_code)):
            c6 = code.split(".", 1)[0]
            mapping.setdefault(c6, []).append(code)
    return mapping


def _prepare_nav_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    if "adj_nav" in out.columns and "adj_nav_src" not in out.columns:
        out = out.rename(columns={"adj_nav": "adj_nav_src"})
    out = parse_dates(out, ["ann_date", "nav_date"])
    out = out[out["ts_code"].notna() & out["nav_date"].notna()].copy()
    if out.empty:
        return out
    # Deduplicate (ts_code, nav_date): prefer higher update_flag, later ann_date, non-null net_asset/unit_nav.
    out["_uf"] = pd.to_numeric(out.get("update_flag", 0), errors="coerce").fillna(-1)
    out["_has_na"] = out["net_asset"].notna().astype(int) if "net_asset" in out.columns else 0
    out["_has_un"] = out["unit_nav"].notna().astype(int) if "unit_nav" in out.columns else 0
    out = out.sort_values(
        ["ts_code", "nav_date", "_uf", "ann_date", "_has_un", "_has_na"],
        ascending=[True, True, True, True, True, True],
        na_position="first",
    )
    out = out.drop_duplicates(["ts_code", "nav_date"], keep="last")
    out = out.drop(columns=["_uf", "_has_na", "_has_un"])
    if "update_flag" in out.columns:
        out["update_flag"] = out["update_flag"].astype(object).where(out["update_flag"].notna(), None)
        out["update_flag"] = out["update_flag"].map(lambda v: str(v) if v is not None else None)
    out["source"] = "tushare"
    return out


def _nav_one_fund(code: str) -> int:
    df = tsc.query("fund_nav", paged=True, ts_code=code)
    df = _prepare_nav_df(df)
    if df.empty:
        return 0
    return upsert(FundNav.__table__, df, ["ts_code", "nav_date"])


def collect_fund_nav_backfill(
    codes: list[str] | None = None,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_nav_backfill",
) -> dict:
    """Full backfill of fund_nav by ts_code, with per-fund resume checkpoints."""
    target_codes = codes if codes is not None else _all_fund_codes()
    return run_resumable(
        task_name,
        target_codes,
        _nav_one_fund,
        workers=settings.tushare_workers,
        retry_failed_only=retry_failed_only,
        force=force,
    )


def _nav_one_date(dstr: str) -> int:
    df = tsc.query("fund_nav", paged=True, nav_date=dstr)
    df = _prepare_nav_df(df)
    if df.empty:
        return 0
    return upsert(FundNav.__table__, df, ["ts_code", "nav_date"])


def collect_fund_nav_daily(
    nav_dates: list[str] | str | date,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_nav_daily",
    workers: int | None = None,
) -> dict:
    """Incremental daily fund_nav fetch across the whole market by nav_date."""
    if isinstance(nav_dates, date):
        date_keys = [nav_dates.strftime("%Y%m%d")]
    elif isinstance(nav_dates, str):
        date_keys = [nav_dates.replace("-", "")]
    else:
        date_keys = [d.strftime("%Y%m%d") if isinstance(d, date) else str(d).replace("-", "") for d in nav_dates]

    eff_workers = min(settings.tushare_workers, max(1, len(date_keys))) if workers is None else max(1, min(workers, settings.tushare_workers))
    return run_resumable(
        task_name,
        date_keys,
        _nav_one_date,
        workers=eff_workers,
        retry_failed_only=retry_failed_only,
        force=force,
        log_every=50,
    )


def _prepare_div_df(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out = parse_dates(out, DIV_DATE_COLS)
    out = out[out["ts_code"].notna()].copy()
    if out.empty:
        return out
    if "base_year" in out.columns:
        out["base_year"] = out["base_year"].astype(object).where(out["base_year"].notna(), None)
        out["base_year"] = out["base_year"].map(lambda v: str(v).strip()[:16] if v is not None and str(v).strip() else None)
    if "div_proc" in out.columns:
        out["div_proc"] = out["div_proc"].astype(object).where(out["div_proc"].notna(), None)
        out["div_proc"] = out["div_proc"].map(lambda v: str(v).strip()[:32] if v is not None and str(v).strip() else None)

    out["_has_cash"] = out["div_cash"].notna().astype(int) if "div_cash" in out.columns else 0
    out["_has_pay"] = out["pay_date"].notna().astype(int) if "pay_date" in out.columns else 0
    out = out.sort_values(
        ["ts_code", "ann_date", "div_proc", "ex_date", "_has_cash", "_has_pay"],
        na_position="first",
    )
    out = out.drop_duplicates(["ts_code", "ann_date", "div_proc", "ex_date"], keep="last")
    out = out.drop(columns=["_has_cash", "_has_pay"])
    out["source"] = "tushare"
    return out


def _div_one_fund(code: str) -> int:
    df = tsc.query("fund_div", paged=True, ts_code=code)
    df = _prepare_div_df(df)
    if df.empty:
        return 0
    return upsert(FundDividend.__table__, df, ["ts_code", "ann_date", "div_proc", "ex_date"])


def _div_one_ann_date(dstr: str) -> int:
    df = tsc.query("fund_div", paged=True, ann_date=dstr)
    df = _prepare_div_df(df)
    if df.empty:
        return 0
    return upsert(FundDividend.__table__, df, ["ts_code", "ann_date", "div_proc", "ex_date"])


def collect_fund_dividends_by_code(
    codes: list[str] | None = None,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_div_by_code",
) -> dict:
    """Collect fund_dividend per fund ts_code."""
    target_codes = codes if codes is not None else _all_fund_codes()
    return run_resumable(
        task_name,
        target_codes,
        _div_one_fund,
        workers=settings.tushare_workers,
        retry_failed_only=retry_failed_only,
        force=force,
    )


def collect_fund_dividends_by_date(
    start_date: str = "19980327",
    end_date: str | None = None,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_div_by_date",
) -> dict:
    """Collect market-wide fund_dividend day by day via ann_date.

    Tushare fund_div does not support start_date/end_date range queries, only single
    ann_date/ex_date/pay_date or ts_code. Calendar days from 1998-03-27 to today (~10,480 calls)
    are ~3.2x fewer requests than querying 33,594 individual funds and include weekend announcements.
    """
    d0 = date.fromisoformat(f"{start_date[:4]}-{start_date[4:6]}-{start_date[6:8]}")
    d1 = date.today() if end_date is None else date.fromisoformat(f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]}")
    keys: list[str] = []
    cur = d0
    while cur <= d1:
        keys.append(cur.strftime("%Y%m%d"))
        cur += timedelta(days=1)

    return run_resumable(
        task_name,
        keys,
        _div_one_ann_date,
        workers=settings.tushare_workers,
        retry_failed_only=retry_failed_only,
        force=force,
    )


def collect_fund_dividends_missing_sweep(
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_div_missing_sweep",
) -> dict:
    """Targeted by-code sweep for any fund whose fund_nav indicates dividends/adjustments
    (accum_nav != unit_nav or accum_div > 0) yet currently has 0 rows in fund_dividend.

    Catches any rare dividend records whose ann_date was NULL or outside scanned dates.
    """
    sql = text("""
        SELECT DISTINCT n.ts_code
        FROM fund_nav n
        JOIN fund f ON f.ts_code = n.ts_code
        LEFT JOIN (SELECT DISTINCT ts_code FROM fund_dividend) d ON d.ts_code = n.ts_code
        LEFT JOIN (SELECT DISTINCT ts_code FROM fund_split) s ON s.ts_code = n.ts_code
        WHERE d.ts_code IS NULL
          AND COALESCE(f.fund_type, '') <> '货币型'
          AND (
              (n.accum_div IS NOT NULL AND n.accum_div > 0)
              OR (n.accum_nav IS NOT NULL AND n.unit_nav IS NOT NULL AND ABS(n.accum_nav - n.unit_nav) > 0.005)
              OR (n.adj_nav_src IS NOT NULL AND n.unit_nav IS NOT NULL AND ABS(n.adj_nav_src - n.unit_nav) > 0.005 AND s.ts_code IS NULL)
          )
        ORDER BY n.ts_code
    """)
    with get_engine().connect() as c:
        codes = [r[0] for r in c.execute(sql)]
    log.info("fund_div_missing_sweep candidates=%d", len(codes))
    return collect_fund_dividends_by_code(
        codes,
        retry_failed_only=retry_failed_only,
        force=force,
        task_name=task_name,
    )


def parse_split_ratio(val) -> float | None:
    """Parse numeric ratio or '1:1.4982' text into float split multiplier."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    if isinstance(val, (int, float)):
        v = float(val)
        return v if v > 0 else None
    s = str(val).strip()
    if not s or s == "-":
        return None
    m = _SPLIT_RATIO_RE.search(s)
    if m:
        v = float(m.group(1))
        return v if v > 0 else None
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        return None


def _parse_cf_em_df(raw_df: pd.DataFrame, code6_map: dict[str, list[str]]) -> tuple[pd.DataFrame, int, int]:
    """Parse raw `ak.fund_cf_em` DataFrame into `fund_split` rows.

    Preserves rows where `split_ratio` is blank/NaN (stored as split_ratio=NULL)
    so no split event is silently dropped; validation flags them as `split_ratio_missing`.
    """
    if raw_df.empty:
        return pd.DataFrame(), 0, 0
    rows_out = []
    unmatched = 0
    blank_ratio = 0
    for row in raw_df.itertuples(index=False):
        c6 = str(getattr(row, "基金代码", "")).strip().zfill(6)
        sdate = getattr(row, "拆分折算日", None)
        stype = str(getattr(row, "拆分类型", "")).strip() or None
        raw_r = getattr(row, "拆分折算", None)
        if sdate is None or pd.isna(sdate):
            continue
        ratio = parse_split_ratio(raw_r)
        if ratio is None:
            blank_ratio += 1
        ts_codes = code6_map.get(c6)
        if not ts_codes:
            unmatched += 1
            ts_codes = [f"{c6}.OF"]
        for tc in ts_codes:
            rows_out.append({
                "ts_code": tc,
                "fund_code": c6,
                "split_date": pd.to_datetime(sdate).date(),
                "split_type": stype,
                "split_ratio": ratio,
                "raw_ratio": None if raw_r is None or pd.isna(raw_r) else str(raw_r).strip()[:64],
                "source": "akshare",
            })
    if not rows_out:
        return pd.DataFrame(), unmatched, blank_ratio
    df = pd.DataFrame(rows_out)
    df["_has_r"] = df["split_ratio"].notna().astype(int)
    df = df.sort_values(["ts_code", "split_date", "split_type", "_has_r"])
    df = df.drop_duplicates(["ts_code", "split_date", "split_type"], keep="last").drop(columns="_has_r")
    return df, unmatched, blank_ratio


def collect_fund_splits_market(*, force: bool = False, task_name: str = "fund_split_market") -> dict:
    """Collect market-wide historical fund splits via AkShare `fund_cf_em(year='')`."""
    code6_map = _code6_to_ts_codes()

    def _run_all(_key: str) -> int:
        raw_df = akc.call("fund_cf_em", year="")
        df, unmatched, blank_ratio = _parse_cf_em_df(raw_df, code6_map)
        if df.empty:
            return 0
        n = upsert(FundSplit.__table__, df, ["ts_code", "split_date", "split_type"])
        log.info(
            "fund_split_market raw=%d expanded=%d unmatched_code6=%d blank_ratio=%d",
            len(raw_df), n, unmatched, blank_ratio,
        )
        return n

    return run_resumable(task_name, ["all"], _run_all, workers=1, force=force, log_every=1)


def reingest_fund_splits_from_raw() -> dict:
    """Re-parse the latest archived `fund_cf_em` raw file into `fund_split` (no network call)."""
    import gzip
    import json

    raw_root = settings.raw_dir / "akshare" / "fund_cf_em"
    files = sorted(raw_root.rglob("*.json.gz")) if raw_root.exists() else []
    if not files:
        raise FileNotFoundError(f"no raw fund_cf_em archive found under {raw_root}")
    latest = files[-1]
    with gzip.open(latest, "rt", encoding="utf-8") as f:
        payload = json.load(f)
    raw_df = pd.DataFrame(payload["data"], columns=payload["columns"])
    code6_map = _code6_to_ts_codes()
    df, unmatched, blank_ratio = _parse_cf_em_df(raw_df, code6_map)
    n = upsert(FundSplit.__table__, df, ["ts_code", "split_date", "split_type"])
    log.info(
        "reingest_fund_splits_from_raw file=%s raw=%d expanded=%d unmatched=%d blank_ratio=%d",
        latest, len(raw_df), n, unmatched, blank_ratio,
    )
    return {"file": str(latest), "raw": len(raw_df), "expanded": n, "unmatched": unmatched, "blank_ratio": blank_ratio}


def collect_fund_splits_by_code(
    codes: list[str],
    *,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = "fund_split_em_detail",
) -> dict:
    """Supplemental split collection via `ak.fund_open_fund_info_em(symbol, indicator='拆分详情')`.

    Uses ON CONFLICT DO NOTHING so higher-precision 6-decimal ratios from `fund_cf_em` are preserved.
    Also preserves rows with missing/unparseable ratio as split_ratio=NULL.
    """
    def _one(ts_code: str) -> int:
        c6 = ts_code.split(".", 1)[0]
        if len(c6) != 6 or not c6.isdigit():
            log.info("splits_by_code skip non-6-digit code %s", ts_code)
            return 0
        try:
            raw_df = akc.call("fund_open_fund_info_em", symbol=c6, indicator="拆分详情")
        except Exception as e:  # noqa: BLE001
            if isinstance(e, (IndexError, ValueError, KeyError)) or type(e).__name__.startswith("JS"):
                # Eastmoney page missing/404 for delisted or legacy fund: treat as 0 splits
                log.info("splits_by_code %s unavailable on Eastmoney (%s): %s",
                         ts_code, type(e).__name__, str(e)[:120])
                return 0
            raise
        if raw_df.empty:
            return 0
        rows_out = []
        for row in raw_df.itertuples(index=False):
            sdate = getattr(row, "拆分折算日", None)
            stype = str(getattr(row, "拆分类型", "")).strip() or None
            raw_r = getattr(row, "拆分折算比例", None)
            if sdate is None or pd.isna(sdate):
                continue
            try:
                parsed_d = pd.to_datetime(sdate).date()
            except Exception:  # noqa: BLE001
                continue
            ratio = parse_split_ratio(raw_r)
            rows_out.append({
                "ts_code": ts_code,
                "fund_code": c6,
                "split_date": parsed_d,
                "split_type": stype,
                "split_ratio": ratio,
                "raw_ratio": None if raw_r is None or pd.isna(raw_r) else str(raw_r).strip()[:64],
                "source": "akshare",
            })
        if not rows_out:
            return 0
        df = pd.DataFrame(rows_out).drop_duplicates(["ts_code", "split_date", "split_type"], keep="last")
        return upsert(FundSplit.__table__, df, ["ts_code", "split_date", "split_type"], update=False)

    return run_resumable(
        task_name,
        codes,
        _one,
        workers=1,
        retry_failed_only=retry_failed_only,
        force=force,
        log_every=50,
    )
