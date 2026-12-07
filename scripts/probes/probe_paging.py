"""Probe fund_basic pagination (offset/limit) and status values, plus a quick rate check."""
import os
import time

import tushare as ts
from dotenv import load_dotenv

load_dotenv()
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
pro._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]

for market in ("E", "O"):
    frames, offset = [], 0
    while True:
        df = pro.query("fund_basic", market=market, offset=offset, limit=5000)
        frames.append(df)
        print(f"market={market} offset={offset} rows={len(df)}")
        if len(df) < 5000:
            break
        offset += 5000
    import pandas as pd
    all_df = pd.concat(frames, ignore_index=True)
    print(f"market={market} total={len(all_df)} unique={all_df['ts_code'].nunique()} "
          f"status={all_df['status'].value_counts(dropna=False).to_dict()}")
    print("  fund_type:", all_df["fund_type"].value_counts(dropna=False).to_dict())
    print("  invest_type top:", all_df["invest_type"].value_counts(dropna=False).head(12).to_dict())
    print("  suffixes:", all_df["ts_code"].str.split(".").str[1].value_counts().to_dict())

# fund_nav for one date across market (alternative backfill strategy)
t0 = time.time()
df = pro.query("fund_nav", nav_date="20261127")
print(f"fund_nav by date rows={len(df)} {time.time()-t0:.1f}s")

# rate check: 10 quick calls
t0 = time.time()
ok = 0
for i in range(10):
    try:
        pro.query("fund_div", ts_code="110011.OF")
        ok += 1
    except Exception as e:  # noqa: BLE001
        print("err", i, str(e)[:150])
print(f"10 calls: ok={ok} {time.time()-t0:.1f}s")
