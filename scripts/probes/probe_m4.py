"""M4 interface probe: verify unverified Tushare & AkShare endpoints before building ingestors.

Usage:
    python -X utf8 scripts/probes/probe_m4.py --tushare
    python -X utf8 scripts/probes/probe_m4.py --akshare
"""
from __future__ import annotations

import argparse
import inspect
import logging
import sys
import time

import akshare as ak
from sqlalchemy import text

from fund_quant.db import get_engine
from fund_quant.exceptions import TushareFatalError
from fund_quant.sources import akshare_client as akc
from fund_quant.sources import tushare_client as tsc


def probe_tushare() -> None:
    print("=== M4 Tushare Probes ===")
    # 1. yc_cb (ChinaBond treasury yield curve)
    for label, api, kw in [
        ("yc_cb 1001.CB sample", "yc_cb", dict(ts_code="1001.CB", curve_type="0", start_date="20261125", end_date="20261202")),
        ("yc_cb 1001.CB cap-probe", "yc_cb", dict(ts_code="1001.CB", curve_type="0", start_date="20240101", end_date="20261202", limit=10000)),
        ("shibor_lpr sample", "shibor_lpr", dict(start_date="20260101", end_date="20261202")),
        ("index_global NDX", "index_global", dict(ts_code="NDX", start_date="20261101", end_date="20261202")),
        ("index_global HSCEI", "index_global", dict(ts_code="HSCEI", start_date="20261101", end_date="20261202")),
        ("index_global HKTECH", "index_global", dict(ts_code="HKTECH", start_date="20261101", end_date="20261202")),
        ("index_global XIN9", "index_global", dict(ts_code="XIN9", start_date="20261101", end_date="20261202")),
        ("index_basic CNI", "index_basic", dict(market="CNI", limit=20)),
        ("index_daily H00300.CSI (HS300 TR)", "index_daily", dict(ts_code="H00300.CSI", start_date="20261101", end_date="20261202")),
        ("fund_daily by trade_date", "fund_daily", dict(trade_date="20261202", limit=5000)),
        ("fund_adj by trade_date", "fund_adj", dict(trade_date="20261202", limit=5000)),
    ]:
        t0 = time.time()
        try:
            df = tsc.query(api, paged=False, **kw)
            print(f"  [OK] {label}: rows={len(df)}, cols={list(df.columns)} ({time.time()-t0:.2f}s)")
            if not df.empty:
                print(f"       head0={df.iloc[0].to_dict()}")
        except TushareFatalError as exc:
            print(f"  [FATAL:{type(exc).__name__}] {label}: {exc}")
            if "Auth" in type(exc).__name__:
                raise
        except Exception as exc:
            print(f"  [ERR:{type(exc).__name__}] {label}: {exc}")

    eng = get_engine()
    with eng.connect() as c:
        mx = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
        print(f"  [DB] fund_nav max(nav_date) = {mx}")


def probe_akshare() -> None:
    print("=== M4 AkShare Signatures ===")
    for fn_name in (
        "bond_zh_us_rate",
        "bond_zh_us_yield_em",
        "bond_china_yield",
        "bond_new_composite_index_cbond",
        "index_global_hist_em",
        "index_global_name_table",
        "index_us_daily_sina",
        "index_hk_daily_em",
    ):
        fn = getattr(ak, fn_name, None)
        print(f"  {fn_name}: {inspect.signature(fn) if fn else 'MISSING'}")

    print("\n=== M4 AkShare Live One-Shot Probes ===")
    probes = [
        ("bond_zh_us_yield_em", "bond_zh_us_yield_em", dict(start_date="20240101")),
        ("bond_new_composite_index_cbond", "bond_new_composite_index_cbond", dict(indicator="财富", period="总值")),
        ("index_global_hist_em NDX", "index_global_hist_em", dict(symbol="纳斯达克100")),
        ("index_global_hist_em HSTECH", "index_global_hist_em", dict(symbol="恒生科技")),
        ("index_us_daily_sina .NDX", "index_us_daily_sina", dict(symbol=".NDX")),
    ]
    for label, fn_name, kw in probes:
        if not hasattr(ak, fn_name):
            print(f"  [SKIP] {label}: function missing")
            continue
        t0 = time.time()
        try:
            df = akc.call(fn_name, **kw)
            print(f"  [OK] {label}: rows={len(df)}, cols={list(df.columns)} ({time.time()-t0:.2f}s)")
            if not df.empty:
                print(f"       first={df.iloc[0].to_dict()}")
                print(f"       last ={df.iloc[-1].to_dict()}")
        except Exception as exc:
            print(f"  [ERR:{type(exc).__name__}] {label}: {exc}")
        time.sleep(1.5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tushare", action="store_true")
    ap.add_argument("--akshare", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout)
    if args.tushare:
        probe_tushare()
    if args.akshare:
        probe_akshare()
    if not args.tushare and not args.akshare:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
