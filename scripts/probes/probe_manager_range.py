"""Can fund_manager be pulled market-wide by ann_date range instead of per fund?"""
import os
import time

import pandas as pd
import tushare as ts
from dotenv import load_dotenv

load_dotenv()
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
pro._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]

for kw in ({"start_date": "20260101", "end_date": "20261130"},
           {"ann_date": "20261127"}):
    t0 = time.time()
    try:
        df = pro.query("fund_manager", offset=0, limit=5000, **kw)
        print(kw, "rows", len(df), "codes", df["ts_code"].nunique() if len(df) else 0,
              f"{time.time()-t0:.1f}s")
        if len(df):
            print("  ann_date range", df["ann_date"].min(), df["ann_date"].max(),
                  "begin range", df["begin_date"].min(), df["begin_date"].max())
    except Exception as e:  # noqa: BLE001
        print(kw, "FAIL", str(e)[:200])

# per-fund reference: does a range query return the same rows as per-code for one fund?
one = pro.query("fund_manager", ts_code="110011.OF")
print("per-code 110011.OF rows", len(one))
print(one[["name", "ann_date", "begin_date", "end_date"]].to_string(index=False))
