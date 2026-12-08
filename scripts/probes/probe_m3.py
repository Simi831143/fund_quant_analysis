"""M3 endpoint probe: verify multi-ts_code fidelity, page sizes, row/disk estimates, and AkShare schemas."""
from __future__ import annotations

import argparse
import inspect
import random
import time

import akshare as ak
from sqlalchemy import text

from fund_quant.db import get_engine
from fund_quant.sources import akshare_client as akc
from fund_quant.sources import tushare_client as tsc


def probe_tushare() -> None:
    eng = get_engine()
    with eng.connect() as c:
        sample_eq = [
            r[0] for r in c.execute(text("""
                SELECT ts_code FROM fund
                WHERE fund_type IN ('股票型', '混合型', '债券型')
                  AND (delist_date IS NULL OR delist_date >= '2014-12-31')
                ORDER BY ts_code
            """))
        ]
        all_codes = [r[0] for r in c.execute(text("SELECT ts_code FROM fund ORDER BY ts_code"))]

    # 1. Verify multi-ts_code fidelity on fund_portfolio vs single-code sum (10 funds)
    test10 = ["000001.OF", "000003.OF", "000011.OF", "000042.OF", "000051.OF",
              "000083.OF", "000172.OF", "000311.OF", "510300.SH", "161725.SZ"]
    single_total = 0
    single_counts = {}
    for tc in test10:
        df = tsc.query("fund_portfolio", paged=True, page_size=8000, ts_code=tc, start_date="20250101")
        single_counts[tc] = len(df)
        single_total += len(df)
    df_batch10 = tsc.query(
        "fund_portfolio", paged=True, page_size=8000, ts_code=",".join(test10), start_date="20250101"
    )
    batch_counts = df_batch10["ts_code"].value_counts().to_dict() if len(df_batch10) else {}
    mismatches = {tc: (single_counts[tc], int(batch_counts.get(tc, 0)))
                  for tc in test10 if single_counts[tc] != int(batch_counts.get(tc, 0))}
    print(f"\n[fund_portfolio multi-10] single_total={single_total}, batch_total={len(df_batch10)}, mismatches={mismatches}")

    # Test multi-50 on a single Q3 period
    rng = random.Random(42)
    rand50 = sorted(rng.sample(sample_eq, 50))
    t0 = time.time()
    try:
        df_b50 = tsc.query("fund_portfolio", paged=True, page_size=8000, ts_code=",".join(rand50), period="20250930")
        print(f"[fund_portfolio multi-50 period=20250930] rows={len(df_b50)}, distinct_codes={df_b50['ts_code'].nunique() if len(df_b50) else 0} in {time.time()-t0:.2f}s")
    except Exception as e:
        print(f"[fund_portfolio multi-50] ERROR: {e}")

    # Estimate total rows for start_date=20141231 using rand50 (5 batches of 10)
    t0 = time.time()
    pilot_rows = 0
    pilot_max_fund = ("", 0)
    for i in range(0, 50, 10):
        b = rand50[i:i + 10]
        df = tsc.query("fund_portfolio", paged=True, page_size=8000, ts_code=",".join(b), start_date="20141231")
        pilot_rows += len(df)
        if len(df):
            vc = df["ts_code"].value_counts()
            if int(vc.iloc[0]) > pilot_max_fund[1]:
                pilot_max_fund = (str(vc.index[0]), int(vc.iloc[0]))
    dt = time.time() - t0
    est_total_rows = int(pilot_rows / 50 * len(sample_eq))
    print(f"[fund_portfolio pilot50 start=20141231] rows={pilot_rows} (avg={pilot_rows/50:.1f}/fund, max={pilot_max_fund}), "
          f"5 calls in {dt:.1f}s -> est_total_rows={est_total_rows:,} across {len(sample_eq):,} eq/mix/bond funds")

    # Test multi-ts_code on fund_share vs single-code (5 funds)
    test5_sh = ["000001.OF", "000042.OF", "510300.SH", "161725.SZ", "020357.OF"]
    sh_single = {tc: len(tsc.query("fund_share", paged=True, ts_code=tc)) for tc in test5_sh}
    try:
        df_sh_b = tsc.query("fund_share", paged=True, ts_code=",".join(test5_sh))
        sh_batch = df_sh_b["ts_code"].value_counts().to_dict() if len(df_sh_b) else {}
        sh_mis = {tc: (sh_single[tc], int(sh_batch.get(tc, 0))) for tc in test5_sh if sh_single[tc] != int(sh_batch.get(tc, 0))}
        print(f"\n[fund_share multi-5] single={sum(sh_single.values())}, batch={len(df_sh_b)}, mismatches={sh_mis}")
    except Exception as e:
        print(f"\n[fund_share multi-5] ERROR: {e}")

    # Test single worst-case all-share index fund (e.g. 512100.SH CSI 1000 ETF)
    df_1000 = tsc.query("fund_portfolio", paged=True, page_size=8000, ts_code="512100.SH", start_date="20141231")
    print(f"[fund_portfolio 512100.SH start=20141231] rows={len(df_1000)}")
    print(f"Total funds={len(all_codes)}, eq/mix/bond post-2014={len(sample_eq)}")


def probe_akshare() -> None:
    print("\n=== Available akshare M3-related functions ===")
    fns = [
        n for n in dir(ak)
        if n.startswith("fund_") and any(k in n for k in (
            "scale", "hold", "portfolio", "bond", "industry", "asset", "fee", "manager", "basic", "info", "purchase"
        ))
    ]
    for n in sorted(fns):
        sig = str(inspect.signature(getattr(ak, n)))
        print(f"  {n}{sig}")

    print("\n=== Sample AkShare calls (110011 / 000001) ===")
    probes = [
        ("fund_scale_change_em", {}),
        ("fund_hold_structure_em", {}),
        ("fund_portfolio_bond_hold_em", {"symbol": "000001", "date": "2025"}),
        ("fund_portfolio_industry_allocation_em", {"symbol": "000001", "date": "2025"}),
        ("fund_portfolio_hold_em", {"symbol": "110011", "date": "2025"}),
        ("fund_individual_detail_hold_xq", {"symbol": "000001", "date": "20250930"}),
        ("fund_individual_basic_info_xq", {"symbol": "000001"}),
        ("fund_fee_em", {"symbol": "000001", "indicator": "认购费率"}),
        ("fund_fee_em", {"symbol": "000001", "indicator": "申购费率"}),
        ("fund_fee_em", {"symbol": "000001", "indicator": "赎回费率"}),
        ("fund_fee_em", {"symbol": "000001", "indicator": "运作费用"}),
        ("fund_manager_em", {}),
    ]
    for api, kw in probes:
        try:
            df = akc.call(api, **kw)
            print(f"\n[{api} {kw}] rows={len(df)} cols={list(df.columns)}")
            if len(df):
                print(df.head(2).to_string(index=False))
        except Exception as e:
            print(f"\n[{api} {kw}] ERROR: {type(e).__name__}: {e}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tushare", action="store_true")
    ap.add_argument("--akshare", action="store_true")
    args = ap.parse_args()
    if args.tushare or (not args.tushare and not args.akshare):
        probe_tushare()
    if args.akshare:
        probe_akshare()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
