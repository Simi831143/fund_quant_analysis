"""Probe M2 endpoints: Tushare single-page limits, fund_nav/fund_div capabilities, AkShare splits."""
from __future__ import annotations

import inspect
import os
import sys
import time

import akshare as ak
import pandas as pd
import tushare as ts
from dotenv import load_dotenv
from sqlalchemy import text

from fund_quant.db import get_engine

load_dotenv()
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
if os.environ.get("TUSHARE_HTTP_URL"):
    pro._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]


def q_db(sql: str) -> pd.DataFrame:
    return pd.read_sql(text(sql), get_engine())


def probe_ts(label: str, api: str, **kw):
    t0 = time.time()
    try:
        df = pro.query(api, **kw)
        extra = ""
        if len(df):
            for dcol in ("nav_date", "cal_date", "trade_date", "ann_date", "ex_date", "date"):
                if dcol in df.columns:
                    extra += f" {dcol}={df[dcol].min()}..{df[dcol].max()}"
                    break
            if "ts_code" in df.columns:
                extra += f" codes={df['ts_code'].nunique()}"
        print(f"[OK]   {label:42s} rows={len(df):<6d} {time.time()-t0:4.1f}s{extra}")
        return df
    except Exception as e:
        print(f"[FAIL] {label:42s} {time.time()-t0:4.1f}s {type(e).__name__}: {str(e)[:180]}")
        return None


def main():
    print("=== 1. DB samples ===")
    print(q_db("""
        select ts_code, name, fund_type, invest_type, market, status, found_date
        from fund
        where ts_code like '110011%' or ts_code like '000001%' or ts_code like '161725%' or ts_code like '510300%'
        order by ts_code
    """).to_string(index=False))

    print("\n--- Oldest 10 funds ---")
    oldest = q_db("""
        select ts_code, name, fund_type, market, status, found_date, delist_date
        from fund where found_date is not null order by found_date asc limit 10
    """)
    print(oldest.to_string(index=False))

    print("\n--- Oldest live OTC open-end equity/mixed funds (for >5000 nav rows test) ---")
    oldest_live = q_db("""
        select ts_code, name, fund_type, market, status, found_date
        from fund where status='L' and market='O' and found_date is not null
        order by found_date asc limit 5
    """)
    print(oldest_live.to_string(index=False))

    print("\n--- Sample by (market, fund_type) ---")
    by_type = q_db("""
        select distinct on (market, fund_type) ts_code, name, fund_type, market, status, found_date
        from fund where status='L' and found_date < '2024-01-01'
        order by market, fund_type, found_date asc
    """)
    print(by_type.to_string(index=False))

    print("\n=== 2. Tushare single-page limit probes ===")
    old_code = oldest_live.iloc[0]["ts_code"]  # likely 000001.OF or 040001.OF
    limit_tests = [
        ("trade_cal(nolimit)", "trade_cal", dict(exchange="SSE", start_date="19900101", end_date="20271231")),
        ("trade_cal(limit=50000)", "trade_cal", dict(exchange="SSE", start_date="19900101", end_date="20271231", limit=50000)),
        ("fund_basic(O,nolimit)", "fund_basic", dict(market="O")),
        ("fund_basic(O,limit=50000)", "fund_basic", dict(market="O", limit=50000)),
        ("fund_manager(range,nolimit)", "fund_manager", dict(start_date="20200101", end_date="20261202")),
        ("fund_manager(range,limit=50000)", "fund_manager", dict(start_date="20200101", end_date="20261202", limit=50000)),
        (f"fund_nav({old_code},nolimit)", "fund_nav", dict(ts_code=old_code)),
        (f"fund_nav({old_code},limit=50000)", "fund_nav", dict(ts_code=old_code, limit=50000)),
        (f"fund_nav({old_code},off=5000,lim=5000)", "fund_nav", dict(ts_code=old_code, offset=5000, limit=5000)),
        ("fund_nav(nav_date,nolimit)", "fund_nav", dict(nav_date="20261127")),
        ("fund_nav(nav_date,limit=50000)", "fund_nav", dict(nav_date="20261127", limit=50000)),
        ("fund_nav(nav_date,off=5000,lim=5000)", "fund_nav", dict(nav_date="20261127", offset=5000, limit=5000)),
        ("fund_nav(start/end,limit=50000)", "fund_nav", dict(start_date="20261125", end_date="20261127", limit=50000)),
        ("fund_nav(market=E,nav_date)", "fund_nav", dict(market="E", nav_date="20261127", limit=50000)),
        ("fund_share(510300,nolimit)", "fund_share", dict(ts_code="510300.SH")),
        ("fund_share(510300,limit=50000)", "fund_share", dict(ts_code="510300.SH", limit=50000)),
        ("fund_share(510300,off=2000,lim=3000)", "fund_share", dict(ts_code="510300.SH", offset=2000, limit=3000)),
        ("fund_share(110011.OF)", "fund_share", dict(ts_code="110011.OF")),
        ("fund_portfolio(ann_date,limit=50000)", "fund_portfolio", dict(ann_date="20261025", limit=50000)),
        ("fund_portfolio(end_date,limit=50000)", "fund_portfolio", dict(end_date="20260930", limit=50000)),
        ("fund_daily(510300,limit=50000)", "fund_daily", dict(ts_code="510300.SH", limit=50000)),
        ("fund_adj(510300,limit=50000)", "fund_adj", dict(ts_code="510300.SH", limit=50000)),
        ("index_daily(000300,limit=50000)", "index_daily", dict(ts_code="000300.SH", limit=50000)),
        ("shibor(limit=50000)", "shibor", dict(start_date="20060101", end_date="20261202", limit=50000)),
    ]
    for label, api, kw in limit_tests:
        probe_ts(label, api, **kw)
        sys.stdout.flush()

    print("\n=== 3. fund_div parameter & limit probes ===")
    div_tests = [
        ("fund_div(110011.OF)", "fund_div", dict(ts_code="110011.OF")),
        ("fund_div(000001.OF)", "fund_div", dict(ts_code="000001.OF")),
        ("fund_div(ann_date=20261127)", "fund_div", dict(ann_date="20261127")),
        ("fund_div(ex_date=20261127)", "fund_div", dict(ex_date="20261127")),
        ("fund_div(pay_date=20261127)", "fund_div", dict(pay_date="20261127")),
        ("fund_div(start/end 2026)", "fund_div", dict(start_date="20260101", end_date="20261202", limit=50000)),
        ("fund_div(nolimit empty)", "fund_div", dict(limit=50000)),
    ]
    for label, api, kw in div_tests:
        df = probe_ts(label, api, **kw)
        if df is not None and len(df) and label in ("fund_div(110011.OF)", "fund_div(ann_date=20261127)"):
            print("  cols:", list(df.columns))
            print("  div_proc counts:", df["div_proc"].value_counts(dropna=False).to_dict())
            print(df.head(5).to_string(index=False))
        sys.stdout.flush()

    print("\n=== 4. fund_nav coverage probes (ETF / LOF / REITs / Money / Delisted / NullStatus) ===")
    money_code = q_db("select ts_code from fund where fund_type='货币型' and status='L' and found_date < '2020-01-01' order by found_date limit 1").iloc[0, 0]
    reit_df = q_db("select ts_code from fund where fund_type='REITs' or name like '%REIT%' limit 1")
    reit_code = reit_df.iloc[0, 0] if len(reit_df) else None
    delist_code = q_db("select ts_code from fund where status='D' and found_date < '2018-01-01' limit 1").iloc[0, 0]
    null_code = q_db("select ts_code from fund where status is null limit 1").iloc[0, 0]
    lof_df = q_db("select ts_code from fund where ts_code like '161725%'")
    cov_codes = [
        ("ETF 510300.SH", "510300.SH"),
        (f"Money {money_code}", money_code),
        (f"Delisted {delist_code}", delist_code),
        (f"NullStatus {null_code}", null_code),
    ]
    for c in lof_df["ts_code"].tolist():
        cov_codes.append((f"161725 ({c})", c))
    if reit_code:
        cov_codes.append((f"REIT {reit_code}", reit_code))

    for label, code in cov_codes:
        df = probe_ts(f"fund_nav {label}", "fund_nav", ts_code=code, limit=5000)
        if df is not None and len(df):
            print("  cols:", list(df.columns))
            print(df.head(3).to_string(index=False))
        sys.stdout.flush()

    print("\n=== 5. AkShare split / dividend functions ===")
    ak_funcs = [n for n in dir(ak) if "fund" in n]
    print("Split/div related:", [n for n in ak_funcs if any(k in n for k in ("cf", "fh", "split", "div", "open", "info", "money"))])
    print("fund_open_fund_info_em sig:", inspect.signature(ak.fund_open_fund_info_em))
    doc = ak.fund_open_fund_info_em.__doc__ or ""
    print("fund_open_fund_info_em doc:\n", doc[:1800])

    # Try calling fund_cf_em if it exists
    for fn_name in ("fund_cf_em", "fund_fh_em"):
        if hasattr(ak, fn_name):
            t0 = time.time()
            try:
                df = getattr(ak, fn_name)()
                print(f"[OK] ak.{fn_name}() rows={len(df)} {time.time()-t0:.1f}s cols={list(df.columns)}")
                print(df.head(5).to_string(index=False))
            except Exception as e:
                print(f"[FAIL] ak.{fn_name}(): {type(e).__name__}: {str(e)[:180]}")

    # Try fund_open_fund_info_em split detail on 161725 & 110011
    for sym in ("161725", "110011"):
        for ind in ("拆分详情", "分红送配详情"):
            t0 = time.time()
            try:
                df = ak.fund_open_fund_info_em(symbol=sym, indicator=ind)
                print(f"[OK] ak.fund_open_fund_info_em({sym}, {ind}) rows={len(df)} {time.time()-t0:.1f}s cols={list(df.columns)}")
                if len(df):
                    print(df.head(5).to_string(index=False))
            except Exception as e:
                print(f"[FAIL] ak.fund_open_fund_info_em({sym}, {ind}): {type(e).__name__}: {str(e)[:180]}")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
