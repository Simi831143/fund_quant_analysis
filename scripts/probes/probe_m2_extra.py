"""Quick follow-up probe: fund_cf_em completeness, fund_portfolio/fund_daily/fund_div caps, and adj_nav math verification."""
from __future__ import annotations

import os
import time

import akshare as ak
import pandas as pd
import tushare as ts
from dotenv import load_dotenv

load_dotenv()
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
if os.environ.get("TUSHARE_HTTP_URL"):
    pro._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]


def main():
    print("=== 1. Remaining Tushare single-page caps ===")
    tests = [
        ("fund_portfolio(period=20260930,lim=50000)", "fund_portfolio", dict(period="20260930", limit=50000)),
        ("fund_daily(510050.SH,lim=50000)", "fund_daily", dict(ts_code="510050.SH", limit=50000)),
        ("fund_daily(trade_date=20261127,lim=50000)", "fund_daily", dict(trade_date="20261127", limit=50000)),
        ("fund_div(ann_date=20251218,lim=50000)", "fund_div", dict(ann_date="20251218", limit=50000)),
        ("fund_div(ex_date=20251218,lim=50000)", "fund_div", dict(ex_date="20251218", limit=50000)),
    ]
    for label, api, kw in tests:
        t0 = time.time()
        try:
            df = pro.query(api, **kw)
            print(f"[OK]   {label:46s} rows={len(df):<6d} {time.time()-t0:4.1f}s")
        except Exception as e:
            print(f"[FAIL] {label:46s} {e}")

    print("\n=== 2. Check fund_nav around dividend & split dates ===")
    for code, d1, d2 in [
        ("110011.OF", "20210220", "20210301"),
        ("161725.SZ", "20200820", "20200901"),
        ("161725.SZ", "20211228", "20220106"),
        ("510300.SH", "20120504", "20120525"),
    ]:
        df = pro.query("fund_nav", ts_code=code, start_date=d1, end_date=d2)
        print(f"\n--- fund_nav {code} {d1}..{d2} (rows={len(df)}) ---")
        if len(df):
            print(df.sort_values("nav_date").to_string(index=False))

    print("\n=== 3. Check fund_cf_em coverage vs fund_open_fund_info_em ===")
    for yr, target in [("2020", "161725"), ("2012", "510300"), ("2007", "000001"), ("", "161725")]:
        t0 = time.time()
        try:
            df = ak.fund_cf_em(year=yr)
            hit = df[df["基金代码"] == target] if len(df) else pd.DataFrame()
            print(f"fund_cf_em(year={yr!r}): total_rows={len(df)}, hits_for_{target}={len(hit)}, {time.time()-t0:.1f}s")
            if len(hit):
                print(hit.to_string(index=False))
        except Exception as e:
            print(f"fund_cf_em(year={yr!r}) FAIL: {e}")

    for sym in ("510300", "000001"):
        try:
            df = ak.fund_open_fund_info_em(symbol=sym, indicator="拆分详情")
            print(f"fund_open_fund_info_em({sym}, 拆分详情): rows={len(df)}")
            if len(df):
                print(df.to_string(index=False))
        except Exception as e:
            print(f"fund_open_fund_info_em({sym}, 拆分详情) FAIL: {e}")


if __name__ == "__main__":
    main()
