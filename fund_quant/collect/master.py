"""Milestone 1 collectors: trade calendar, fund companies, fund list, fund managers."""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy import select

from ..calc.m3_meta import sync_fund_history_scd2
from ..config import settings
from ..db import get_engine
from ..models import Fund, FundCompany, FundManager, FundMetaSupplement, StockBasic, TradeCalendar
from ..sources import tushare_client as tsc
from .checkpoint import run_resumable
from .upsert import parse_dates, upsert

log = logging.getLogger(__name__)

FUND_DATE_COLS = ["found_date", "due_date", "list_date", "issue_date", "delist_date",
                  "purc_startdate", "redm_startdate"]


def collect_trade_calendar(start: str = "19900101", end: str | None = None) -> int:
    end = end or f"{date.today().year + 1}1231"
    total = 0
    for ex in ("SSE", "SZSE"):
        df = tsc.query("trade_cal", paged=True, exchange=ex, start_date=start, end_date=end)
        df = parse_dates(df, ["cal_date", "pretrade_date"])
        df["is_open"] = df["is_open"].astype(int).astype(bool)
        total += upsert(TradeCalendar.__table__, df, ["exchange", "cal_date"])
        log.info("trade_cal %s rows=%d", ex, len(df))
    return total


def collect_fund_company() -> int:
    df = tsc.query("fund_company", paged=True)
    df = parse_dates(df, ["setup_date", "end_date"])
    df = df.drop_duplicates("name")
    n = upsert(FundCompany.__table__, df, ["name"])
    log.info("fund_company rows=%d", n)
    return n


def fetch_fund_list() -> pd.DataFrame:
    """Pull each market unfiltered and per status, then union + dedupe, so a fund missed
    by one query (e.g. blank status) is still caught by another."""
    frames = []
    for market in ("E", "O"):
        for status in (None, "L", "D", "I"):
            kw = {"market": market}
            if status:
                kw["status"] = status
            df = tsc.query("fund_basic", paged=True, **kw)
            log.info("fund_basic market=%s status=%s rows=%d unique=%d",
                     market, status, len(df), df["ts_code"].nunique() if len(df) else 0)
            frames.append(df)
    all_df = pd.concat(frames, ignore_index=True)
    # prefer rows that carry a status value when the same code appears with and without one
    all_df["_has_status"] = all_df["status"].notna()
    all_df = all_df.sort_values(["ts_code", "_has_status"], ascending=[True, False])
    return all_df.drop_duplicates("ts_code").drop(columns="_has_status")


def collect_fund_list(*, record_history: bool = True) -> int:
    df = fetch_fund_list()
    df = parse_dates(df, FUND_DATE_COLS)  # tushare 'type' col maps to DB column 'type' (ORM attr sub_type)
    df["source"] = "tushare"
    df = _apply_verified_trading_status(df)
    df = _apply_issuer_notices(df)
    n = upsert(Fund.__table__, df, ["ts_code"])
    if record_history:
        hist_stats = sync_fund_history_scd2(df, source="tushare")
        log.info("fund_history scd2 sync: %s", hist_stats)
    log.info("fund rows=%d by market=%s by status=%s", n,
             df["market"].value_counts(dropna=False).to_dict(),
             df["status"].value_counts(dropna=False).to_dict())
    return n


def _apply_issuer_notices(df: pd.DataFrame) -> pd.DataFrame:
    """Apply issuer disclosures to matching primary-list share classes."""
    with get_engine().connect() as c:
        notices = c.execute(
            select(FundMetaSupplement).where(
                FundMetaSupplement.source == "issuer_notice",
            )
        ).mappings().all()
    for notice in notices:
        evidence = notice["raw_kv"] or {}
        if not notice["found_date"]:
            continue
        mask = (
            df["ts_code"].eq(notice["ts_code"])
            & df["found_date"].eq(notice["found_date"])
            & df["name"].eq(notice["name"])
            & df["status"].eq("L")
        )
        if not mask.any():
            continue
        for field in ("purc_startdate", "redm_startdate"):
            if evidence.get(field):
                if field not in df:
                    df[field] = None
                df.loc[mask & df[field].isna(), field] = date.fromisoformat(evidence[field])
        if notice["status_inferred"] == "D" and evidence.get("last_operating_day"):
            if "source" not in df:
                df["source"] = "tushare"
            df.loc[mask, ["status", "due_date", "source"]] = [
                "D", date.fromisoformat(evidence["last_operating_day"]), "issuer_notice",
            ]
    return df


def _apply_verified_trading_status(df: pd.DataFrame) -> pd.DataFrame:
    """Keep a verified live status when the primary feed leaves status blank."""
    with get_engine().connect() as c:
        verified = c.execute(select(
            FundMetaSupplement.ts_code, FundMetaSupplement.name, FundMetaSupplement.found_date,
        ).where(
            FundMetaSupplement.source == "eastmoney_trade",
            FundMetaSupplement.status_inferred == "L",
            FundMetaSupplement.found_date.is_not(None),
        )).all()
    for code, name, found in verified:
        matches = df["ts_code"].eq(code) & df["name"].eq(name) & df["found_date"].eq(found)
        df.loc[matches & df["status"].isna(), "status"] = "L"
    return df


def _prepare_manager_rows(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = parse_dates(df, ["ann_date", "begin_date", "end_date"])
    invalid = pd.Series(False, index=df.index)
    if {"begin_date", "end_date"} <= set(df.columns):
        b = pd.to_datetime(df["begin_date"], errors="coerce")
        e = pd.to_datetime(df["end_date"], errors="coerce")
        invalid = b.notna() & e.notna() & (b > e)
    if invalid.any():
        log.warning("Rejected fund_manager rows with end date before begin date: %s",
                    df.loc[invalid, ["ts_code", "name", "begin_date", "end_date"]].to_dict("records"))
    df = df.loc[~invalid & df["ts_code"].notna()].copy()
    df["source"] = "tushare"
    return df.drop_duplicates(["ts_code", "name", "begin_date"], keep="last")


def _manager_one(code: str) -> int:
    df = _prepare_manager_rows(tsc.query("fund_manager", paged=True, ts_code=code))
    if df.empty:
        return 0
    return upsert(FundManager.__table__, df, ["ts_code", "name", "begin_date"])


def collect_fund_managers(
    codes: list[str] | None = None,
    *,
    retry_failed_only: bool = False,
    force: bool = False,
) -> dict:
    if codes is None:
        with get_engine().connect() as c:
            codes = [r[0] for r in c.execute(select(Fund.ts_code).order_by(Fund.ts_code))]
    return run_resumable(
        "fund_manager",
        codes,
        _manager_one,
        workers=settings.tushare_workers,
        retry_failed_only=retry_failed_only,
        force=force,
    )


def collect_fund_managers_incremental(
    start_date: str,
    end_date: str | None = None,
) -> int:
    """Market-wide incremental `fund_manager` sync by announcement date range (M7 weekly job).

    Probed in HANDOFF §5.1: `fund_manager(start_date=..., end_date=...)` returns all
    manager announcements across the market in 1–2 paged calls (~3s) instead of 33k calls.
    """
    kw: dict[str, str] = {"start_date": start_date.replace("-", "")}
    if end_date:
        kw["end_date"] = end_date.replace("-", "")
    df = _prepare_manager_rows(tsc.query("fund_manager", paged=True, **kw))
    if df.empty:
        return 0
    n = upsert(FundManager.__table__, df, ["ts_code", "name", "begin_date"])
    log.info("fund_manager incremental (%s..%s) rows=%d", kw["start_date"], kw.get("end_date", "latest"), n)
    return n


def _prepare_stock_basic_rows(df: pd.DataFrame, *, is_hk: bool = False) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=["ts_code", "symbol", "name", "market", "industry", "list_status", "list_date", "delist_date", "source"])
    out = df.copy()
    out = parse_dates(out, ["list_date", "delist_date"])
    out["ts_code"] = out["ts_code"].astype(str).str.strip().str.upper()
    out = out[out["ts_code"].ne("") & out["name"].notna()].copy()
    out["name"] = out["name"].astype(str).str.strip()
    out = out[out["name"].ne("")].copy()
    if "symbol" not in out.columns:
        out["symbol"] = out["ts_code"].str.split(".", n=1).str[0]
    else:
        out["symbol"] = out["symbol"].fillna(out["ts_code"].str.split(".", n=1).str[0]).astype(str).str.strip()
    if is_hk:
        if "market" in out.columns:
            out["market"] = out["market"].map(lambda v: f"港股{v}" if pd.notna(v) and str(v).strip() else "港股")
        else:
            out["market"] = "港股"
        if "industry" not in out.columns:
            out["industry"] = None
    for col in ("market", "industry", "list_status", "list_date", "delist_date"):
        if col not in out.columns:
            out[col] = None
    out["source"] = "tushare"
    return out[["ts_code", "symbol", "name", "market", "industry", "list_status", "list_date", "delist_date", "source"]].drop_duplicates(["ts_code"], keep="last")


def collect_stock_basic(*, include_hk: bool = True) -> int:
    """Sync A-share (`stock_basic`) & HK (`hk_basic`) security name dictionary (~9,500 rows, ~6s)."""
    frames: list[pd.DataFrame] = []
    a_fields = "ts_code,symbol,name,industry,market,list_status,list_date,delist_date"
    for st in ("L", "D", "P"):
        raw = tsc.query("stock_basic", paged=True, list_status=st, fields=a_fields)
        if not raw.empty:
            frames.append(_prepare_stock_basic_rows(raw, is_hk=False))
    if include_hk:
        for st in ("L", "D"):
            try:
                raw_hk = tsc.query("hk_basic", paged=True, list_status=st)
                if not raw_hk.empty:
                    frames.append(_prepare_stock_basic_rows(raw_hk, is_hk=True))
            except Exception as exc:  # noqa: BLE001
                log.warning("hk_basic(list_status=%s) skipped: %s: %s", st, type(exc).__name__, exc)
    if not frames:
        return 0
    merged = pd.concat(frames, ignore_index=True)
    # Prefer listed ('L') over delisted ('D') if same ts_code appears in both
    merged["_ord"] = merged["list_status"].map({"L": 1, "P": 0, "D": -1}).fillna(-2)
    merged = merged.sort_values(["ts_code", "_ord"]).drop_duplicates(["ts_code"], keep="last").drop(columns=["_ord"])
    n = upsert(StockBasic.__table__, merged, ["ts_code"])
    log.info("stock_basic rows=%d (A+HK)", n)
    return n
