"""Probe how many concurrent requests the relay tolerates, and fund_nav by-date paging."""
import os
import time
from concurrent.futures import ThreadPoolExecutor

import tushare as ts
from dotenv import load_dotenv

load_dotenv()


def make():
    p = ts.pro_api(os.environ["TUSHARE_TOKEN"])
    p._DataApi__http_url = os.environ["TUSHARE_HTTP_URL"]
    return p


pro = make()
codes = ["110011.OF", "000001.OF", "161725.OF", "110022.OF", "519674.OF",
         "001938.OF", "005827.OF", "163406.OF", "260108.OF", "000083.OF",
         "002190.OF", "001714.OF", "000248.OF", "001156.OF", "003095.OF", "000751.OF"]


def one(code):
    t = time.time()
    try:
        df = pro.query("fund_nav", ts_code=code)
        return code, len(df), time.time() - t, None
    except Exception as e:  # noqa: BLE001
        return code, 0, time.time() - t, str(e)[:120]


for workers in (4, 8, 16):
    t0 = time.time()
    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, codes))
    errs = [r for r in res if r[3]]
    print(f"workers={workers} 16 fund_nav calls in {time.time()-t0:.1f}s, errors={len(errs)}")
    for e in errs[:3]:
        print("   ", e)
    time.sleep(2)

# by-date paging
off, tot = 0, 0
while True:
    df = pro.query("fund_nav", nav_date="20261127", offset=off, limit=5000)
    tot += len(df)
    print(f"nav_date paging offset={off} rows={len(df)}")
    if len(df) < 5000:
        break
    off += 5000
print("nav_date total", tot)
