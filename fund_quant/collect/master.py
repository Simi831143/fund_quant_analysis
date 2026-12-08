"""Milestone 1 collectors: trade calendar, fund companies, fund list, fund managers."""
from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy import select

from ..calc.m3_meta import sync_fund_history_scd2
from ..config import settings
from ..db import get_engine
from ..models import Fund, FundCompany, FundManager, TradeCalendar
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
    n = upsert(Fund.__table__, df, ["ts_code"])
    if record_history:
        hist_stats = sync_fund_history_scd2(df, source="tushare")
        log.info("fund_history scd2 sync: %s", hist_stats)
    log.info("fund rows=%d by market=%s by status=%s", n,
             df["market"].value_counts(dropna=False).to_dict(),
             df["status"].value_counts(dropna=False).to_dict())
    return n


def _manager_one(code: str) -> int:
    df = tsc.query("fund_manager", paged=True, ts_code=code)
    if not len(df):
        return 0
    df = parse_dates(df, ["ann_date", "begin_date", "end_date"])
    df = df.drop_duplicates(["ts_code", "name", "begin_date"], keep="last")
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
