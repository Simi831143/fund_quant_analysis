"""Probe Tushare relay: check each fund-related endpoint returns data and which fields."""
import os
import sys
import time

import tushare as ts
from dotenv import load_dotenv

load_dotenv()
token = os.environ["TUSHARE_TOKEN"]
pro = ts.pro_api(token)
pro._DataApi__http_url = os.environ.get("TUSHARE_HTTP_URL", "https://t.xiaodefa.top/")

SAMPLE = "110011.OF"  # 易方达优质精选(原中小盘) - long history, dividends
ETF = "510300.SH"

probes = [
    ("trade_cal", dict(exchange="SSE", start_date="20260101", end_date="20260131")),
    ("fund_basic_E", ("fund_basic", dict(market="E"))),
    ("fund_basic_O", ("fund_basic", dict(market="O"))),
    ("fund_basic_O_delisted", ("fund_basic", dict(market="O", status="D"))),
    ("fund_company", dict()),
    ("fund_manager", dict(ts_code=SAMPLE)),
    ("fund_share", dict(ts_code=ETF)),
    ("fund_nav", dict(ts_code=SAMPLE)),
    ("fund_div", dict(ts_code=SAMPLE)),
    ("fund_portfolio", dict(ts_code=SAMPLE)),
    ("fund_daily", dict(ts_code=ETF, start_date="20260101", end_date="20261130")),
    ("fund_adj", dict(ts_code=ETF, start_date="20260101", end_date="20261130")),
    ("index_daily", dict(ts_code="000300.SH", start_date="20260101", end_date="20261130")),
    ("shibor", dict(start_date="20260101", end_date="20261130")),
]

for name, spec in probes:
    api, kw = spec if isinstance(spec, tuple) else (name, spec)
    t0 = time.time()
    try:
        df = pro.query(api, **kw)
        n = len(df)
        cols = list(df.columns)
        extra = ""
        if api == "fund_nav" and n:
            extra = f" range={df['nav_date'].min()}..{df['nav_date'].max()}"
        if api == "fund_basic" and n:
            extra = f" status={df['status'].value_counts().to_dict()}"
        print(f"[OK]   {name:24s} rows={n:<6d} {time.time()-t0:4.1f}s{extra}\n       cols={cols}")
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] {name:24s} {type(e).__name__}: {str(e)[:200]}")
    sys.stdout.flush()
    time.sleep(0.3)
