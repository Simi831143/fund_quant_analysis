"""50-fund pilot: benchmark speed, estimate full backfill time, verify NAV/div/split/adj correctness."""
from __future__ import annotations

import logging
import sys
import time

import pandas as pd
from sqlalchemy import text

from fund_quant.calc.nav_adj import CALC_VERSION_V1, calculate_nav_adj_all
from fund_quant.calc.validate_m2 import validate_m2_all
from fund_quant.collect.nav import (
    collect_fund_dividends_by_code,
    collect_fund_nav_backfill,
    collect_fund_splits_market,
)
from fund_quant.db import get_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)

ANCHOR_CODES = [
    "110011.OF",  # 易方达优质精选
    "000001.OF",  # 华夏成长 (2001, 26 divs, >5000 rows)
    "161725.SZ",  # 招商中证白酒 (LOF, 9 splits + 3 divs)
    "510300.SH",  # 华泰柏瑞沪深300ETF (2012, reverse split + divs)
    "510050.SH",  # 华夏上证50ETF (2004, divs + splits)
    "040001.OF",  # 华安创新 (2001, >6000 rows)
]


def pick_pilot_codes() -> tuple[list[str], list[str]]:
    """Return (all_50_codes, 44_uniform_sample_codes) from fund table."""
    eng = get_engine()
    with eng.connect() as c:
        total_funds = c.execute(text("SELECT count(*) FROM fund")).scalar_one()
        # Deterministic uniform sample across all funds (excluding anchor codes) for unbiased timing
        sample44 = [
            r[0] for r in c.execute(
                text("""
                    SELECT ts_code
                    FROM fund
                    WHERE ts_code <> ALL(:anchors)
                    ORDER BY md5(ts_code || '-pilot50')
                    LIMIT 44
                """),
                {"anchors": ANCHOR_CODES},
            )
        ]
    return ANCHOR_CODES + sample44, sample44, total_funds


def main():
    eng = get_engine()
    all50, sample44, total_funds = pick_pilot_codes()
    print(f"Total funds in DB: {total_funds}; pilot={len(all50)} (6 anchors + 44 uniform sample)")

    # 1. Market-wide splits via AkShare (one-shot ~85s, covers all 33,594 funds!)
    print("\n=== Step 1: Market-wide fund_split via AkShare fund_cf_em ===")
    t0 = time.time()
    res_split = collect_fund_splits_market()
    print(f"splits result ({time.time() - t0:.1f}s): {res_split}")

    # 2. NAV backfill for 44 uniform sample funds FIRST (unbiased speed estimate)
    print("\n=== Step 2a: fund_nav on 44 uniform-random funds (speed benchmark) ===")
    t0 = time.time()
    res_nav_44 = collect_fund_nav_backfill(sample44, task_name="fund_nav_backfill")
    dt44 = time.time() - t0
    rate44 = len(sample44) / dt44 * 60.0 if dt44 > 0 else 0.0
    est_hours_44 = (total_funds / (len(sample44) / dt44)) / 3600.0 if dt44 > 0 else 0.0
    print(f"44 uniform funds: dt={dt44:.1f}s ({rate44:.1f} funds/min), rows={res_nav_44['rows']}, "
          f"failed={res_nav_44['failed_count']} -> est full {total_funds} funds: {est_hours_44:.2f} hours")

    # 2b. NAV backfill for 6 anchor old funds
    print("\n=== Step 2b: fund_nav on 6 anchor old funds ===")
    t0 = time.time()
    res_nav_6 = collect_fund_nav_backfill(ANCHOR_CODES, task_name="fund_nav_backfill")
    dt6 = time.time() - t0
    dt50 = dt44 + dt6
    est_hours_50 = (total_funds / (len(all50) / dt50)) / 3600.0 if dt50 > 0 else 0.0
    print(f"6 anchor funds: dt={dt6:.1f}s, rows={res_nav_6['rows']}, failed={res_nav_6['failed_count']}")
    print(f"Combined 50 funds: dt={dt50:.1f}s ({len(all50)/dt50*60:.1f} funds/min), "
          f"rows={res_nav_44['rows'] + res_nav_6['rows']} -> est full: {est_hours_50:.2f} hours")

    # 2c. Verify resume idempotency: rerun all 50 -> must skip 50, attempt 0!
    print("\n=== Step 2c: Verify checkpoint resume on 50 funds ===")
    res_resume = collect_fund_nav_backfill(all50, task_name="fund_nav_backfill")
    print(f"resume check: skipped={res_resume['skipped']} attempted={res_resume['attempted']}")

    # 3. Dividends by code for the 50 pilot funds
    print("\n=== Step 3: fund_div on 50 pilot funds ===")
    t0 = time.time()
    res_div = collect_fund_dividends_by_code(all50, task_name="fund_div_pilot50")
    dt_div = time.time() - t0
    print(f"50 fund_div calls: dt={dt_div:.1f}s ({len(all50)/dt_div*60:.1f} calls/min), "
          f"rows={res_div['rows']}, failed={res_div['failed_count']}")
    est_div_by_date_h = (10480 / (len(all50) / dt_div)) / 3600.0 if dt_div > 0 else 0.0
    est_div_by_code_h = (total_funds / (len(all50) / dt_div)) / 3600.0 if dt_div > 0 else 0.0
    print(f"Est fund_div by_date (~10,480 days): {est_div_by_date_h:.2f}h vs by_code ({total_funds}): {est_div_by_code_h:.2f}h")

    # Inspect dividend metadata: null ann_date, div_proc values, ex_date vs net_ex_date
    print("\n--- Pilot dividend stats ---")
    print(pd.read_sql(text("""
        SELECT div_proc, count(*) n,
               count(*) FILTER (WHERE ann_date IS NULL) null_ann,
               count(*) FILTER (WHERE ex_date IS NULL) null_ex,
               count(*) FILTER (WHERE ex_date IS DISTINCT FROM net_ex_date AND net_ex_date IS NOT NULL) diff_net_ex
        FROM fund_dividend
        GROUP BY 1 ORDER BY 2 DESC
    """), eng).to_string(index=False))

    diff_ex = pd.read_sql(text("""
        SELECT ts_code, ann_date, div_proc, record_date, ex_date, net_ex_date, div_cash
        FROM fund_dividend
        WHERE ex_date IS DISTINCT FROM net_ex_date AND net_ex_date IS NOT NULL
        LIMIT 15
    """), eng)
    if len(diff_ex):
        print("\n--- Sample where ex_date != net_ex_date ---")
        print(diff_ex.to_string(index=False))

    # 4. Calculate fund_nav_adj for the 50 pilot funds
    print("\n=== Step 4: Calculate fund_nav_adj for 50 pilot funds ===")
    res_adj = calculate_nav_adj_all(all50, calc_version=CALC_VERSION_V1)
    print("nav_adj result:", res_adj)

    # 5. Validate 50 pilot funds
    print("\n=== Step 5: Validate M2 on 50 pilot funds ===")
    res_val = validate_m2_all(all50, calc_version=CALC_VERSION_V1)
    print("validate_m2 result:", res_val)

    # 6. Inspect anchor funds comparison: self adj_nav vs Tushare adj_nav_src
    print("\n=== Step 6: Anchor funds self adj_nav vs Tushare adj_nav_src ===")
    for code in ANCHOR_CODES:
        df = pd.read_sql(text("""
            SELECT n.nav_date, n.unit_nav, n.accum_nav, n.adj_nav_src, a.adj_factor, a.adj_nav
            FROM fund_nav n
            JOIN fund_nav_adj a ON a.ts_code = n.ts_code AND a.nav_date = n.nav_date AND a.calc_version = :ver
            WHERE n.ts_code = :code
            ORDER BY n.nav_date
        """), eng, params={"code": code, "ver": CALC_VERSION_V1})
        if df.empty:
            print(f"{code}: NO DATA")
            continue
        first_row, last_row = df.iloc[0], df.iloc[-1]
        c_ret = float(last_row["adj_nav"]) / float(first_row["adj_nav"]) - 1.0
        s_ret = float(last_row["adj_nav_src"]) / float(first_row["adj_nav_src"]) - 1.0
        # Daily gross return diff
        df["g_c"] = df["adj_nav"].astype(float) / df["adj_nav"].astype(float).shift(1)
        df["g_s"] = df["adj_nav_src"].astype(float) / df["adj_nav_src"].astype(float).shift(1)
        df["rdiff"] = (df["g_c"] / df["g_s"] - 1.0).abs()
        n_over = int((df["rdiff"] > 0.001).sum())
        max_rd = float(df["rdiff"].max()) if df["rdiff"].notna().any() else 0.0
        print(f"{code:10s} rows={len(df):4d} {first_row['nav_date']}..{last_row['nav_date']} "
              f"calc_cum_ret={c_ret:8.2%} src_cum_ret={s_ret:8.2%} "
              f"days>0.1%={n_over:2d} max_day_rdiff={max_rd:.4%}")
        if n_over > 0:
            bad = df[df["rdiff"] > 0.001][["nav_date", "unit_nav", "adj_nav", "adj_nav_src", "rdiff"]].head(8)
            print(bad.to_string(index=False))

    print("\n=== Step 7: Pilot data_quality_issue summary ===")
    print(pd.read_sql(text("""
        SELECT rule, count(*) n, count(DISTINCT ts_code) funds
        FROM data_quality_issue
        GROUP BY 1 ORDER BY 2 DESC
    """), eng).to_string(index=False))


if __name__ == "__main__":
    main()
