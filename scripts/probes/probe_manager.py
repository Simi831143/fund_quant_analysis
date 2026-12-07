"""Check fund_manager without ts_code (market-wide paging) and inspect fund_basic duplicates."""
import os
import time

import pandas as pd
import tushare as ts
from dotenv import load_dotenv

load_dotenv()
pro = ts.pro_api(os.environ["TUSHARE_TOKEN"])
pro._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]

t0 = time.time()
try:
    df = pro.query("fund_manager", offset=0, limit=5000)
    print(f"fund_manager no-code rows={len(df)} {time.time()-t0:.1f}s codes={df['ts_code'].nunique() if len(df) else 0}")
    df2 = pro.query("fund_manager", offset=5000, limit=5000)
    print(f"  page2 rows={len(df2)} overlap={len(set(df.index) & set(df2.index)) if False else 'n/a'}")
except Exception as e:  # noqa: BLE001
    print("fund_manager no-code FAIL", str(e)[:200])

frames = []
for off in range(0, 35000, 5000):
    d = pro.query("fund_basic", market="O", offset=off, limit=5000)
    frames.append(d.assign(_page=off))
    if len(d) < 5000:
        break
a = pd.concat(frames, ignore_index=True)
dup = a[a.duplicated("ts_code", keep=False)].sort_values("ts_code")
print("dup rows", len(dup), "dup codes", dup["ts_code"].nunique())
same = dup.drop(columns="_page").drop_duplicates()
print("distinct dup rows after dropping page col", len(same))
print(dup[["ts_code", "name", "status", "_page"]].head(12).to_string())
