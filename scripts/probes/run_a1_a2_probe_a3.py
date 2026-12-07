"""Execute A1 (gap-date nav_daily), A2 (test .OF/.SH/.SZ history for 2026-06+ old funds), and A3 probes."""
from __future__ import annotations

import logging
import sys
import time

import pandas as pd
from sqlalchemy import text

from fund_quant.collect.nav import collect_fund_nav_daily, _prepare_nav_df
from fund_quant.collect.upsert import upsert
from fund_quant.db import get_engine
from fund_quant.models import FundNav
from fund_quant.sources import tushare_client as tsc

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)


def main():
    eng = get_engine()

    print("=== A1: Re-pull fund_nav by nav_date for 20240911, 20210906, 20211227 ===", flush=True)
    gap_dates = ["20240911", "20210906", "20211227"]
    for d in gap_dates:
        iso = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        with eng.connect() as c:
            before = c.execute(text("SELECT count(*) FROM fund_nav WHERE nav_date = :d"), {"d": iso}).scalar_one()
        res = collect_fund_nav_daily(d, force=True)
        with eng.connect() as c:
            after = c.execute(text("SELECT count(*) FROM fund_nav WHERE nav_date = :d"), {"d": iso}).scalar_one()
        print(f"A1 {d}: before={before}, fetched={res['rows']}, after={after}, net_added={after - before}", flush=True)

    print("\n=== A2: Probe old funds with min(nav_date) >= 2026-06-01 & no pre-2026-06 .OF history ===", flush=True)
    with eng.connect() as c:
        a2_df = pd.read_sql(text("""
            WITH fn AS (
                SELECT f.ts_code, f.name, f.market, f.found_date,
                       split_part(f.ts_code, '.', 1) c6,
                       split_part(f.ts_code, '.', 2) sfx,
                       (SELECT min(nav_date) FROM fund_nav n WHERE n.ts_code = f.ts_code) min_d,
                       (SELECT count(*) FROM fund_nav n WHERE n.ts_code = f.ts_code) rows
                FROM fund f
                WHERE f.status = 'L' AND f.found_date < '2026-01-01'
            )
            SELECT a.ts_code, a.name, a.market, a.found_date, a.c6, a.sfx, a.min_d, a.rows
            FROM fn a
            WHERE a.min_d >= '2026-06-01'
              AND NOT EXISTS (
                  SELECT 1 FROM fund_nav n2
                  WHERE n2.ts_code = a.c6 || '.OF' AND n2.nav_date < '2026-06-01'
              )
            ORDER BY a.ts_code
        """), c)
    print(f"Found {len(a2_df)} candidate funds (all status=L, found<2026-01-01, min_nav>=2026-06-01):", flush=True)
    print(a2_df[["ts_code", "name", "found_date", "min_d", "rows"]].to_string(index=False), flush=True)

    # Also find ALL exchange funds (not just status=L, or including any found_date) starting 2026-06-02 with no .OF
    with eng.connect() as c:
        a2_ex = pd.read_sql(text("""
            WITH fn AS (
                SELECT f.ts_code, f.name, f.status, f.market, f.found_date,
                       split_part(f.ts_code, '.', 1) c6,
                       split_part(f.ts_code, '.', 2) sfx,
                       (SELECT min(nav_date) FROM fund_nav n WHERE n.ts_code = f.ts_code) min_d,
                       (SELECT count(*) FROM fund_nav n WHERE n.ts_code = f.ts_code) rows
                FROM fund f
                WHERE f.ts_code LIKE '%.SZ' OR f.ts_code LIKE '%.SH'
            )
            SELECT a.ts_code, a.name, a.status, a.found_date, a.c6, a.sfx, a.min_d, a.rows
            FROM fn a
            WHERE a.min_d >= '2026-06-01'
              AND (a.found_date IS NULL OR a.found_date < '2026-05-01')
              AND NOT EXISTS (
                  SELECT 1 FROM fund_nav n2
                  WHERE n2.ts_code = a.c6 || '.OF' AND n2.nav_date < '2026-06-01'
              )
            ORDER BY a.ts_code
        """), c)
    print(f"\nExchange (.SZ/.SH) funds with min_nav>=2026-06-01 & found<2026-05-01 & no .OF history ({len(a2_ex)}):", flush=True)
    print(a2_ex[["ts_code", "name", "status", "found_date", "min_d", "rows"]].to_string(index=False), flush=True)

    # Try .OF for all exchange codes in a2_ex (and .SZ/.SH for 501054.OF / 501066.OF / 16xxxx.OF)
    probe_alt_codes: list[tuple[str, str]] = []
    seen_alt: set[str] = set()
    for r in a2_ex.itertuples(index=False):
        alt = f"{r.c6}.OF"
        if alt not in seen_alt:
            probe_alt_codes.append((r.ts_code, alt))
            seen_alt.add(alt)
    for r in a2_df.itertuples(index=False):
        if r.sfx == "OF" and (r.c6.startswith("16") or r.c6.startswith("50")):
            alt = f"{r.c6}.SH" if r.c6.startswith("50") else f"{r.c6}.SZ"
            if alt not in seen_alt:
                probe_alt_codes.append((r.ts_code, alt))
                seen_alt.add(alt)

    print(f"\nTrying {len(probe_alt_codes)} alternate-suffix fund_nav queries:", flush=True)
    for orig, alt in probe_alt_codes:
        t0 = time.time()
        try:
            df = tsc.query("fund_nav", paged=True, ts_code=alt)
            span = f"{df['nav_date'].min()}..{df['nav_date'].max()}" if len(df) else "-"
            print(f"  {orig:10s} -> try {alt:10s}: rows={len(df):<5d} span={span} ({time.time()-t0:.1f}s)", flush=True)
        except Exception as e:
            print(f"  {orig:10s} -> try {alt:10s}: FAIL {e}", flush=True)

    print("\n=== A3 Pre-probe: Remaining M3/M4 Tushare endpoints ===", flush=True)
    a3_probes = [
        ("fund_share(trade_date=20261127)", "fund_share", dict(trade_date="20261127", paged=True)),
        ("fund_share(start/end 20261125..27)", "fund_share", dict(start_date="20261125", end_date="20261127", paged=False)),
        ("fund_portfolio(period=20260930,p0)", "fund_portfolio", dict(period="20260930", offset=0, limit=5000, paged=False)),
        ("fund_portfolio(period=20260930,p1)", "fund_portfolio", dict(period="20260930", offset=5000, limit=5000, paged=False)),
        ("index_basic(market=SSE)", "index_basic", dict(market="SSE", paged=True)),
        ("index_basic(market=CSI)", "index_basic", dict(market="CSI", paged=True)),
        ("index_global(ts_code=SPX)", "index_global", dict(ts_code="SPX", start_date="20200101", end_date="20261202", paged=True)),
        ("index_global(ts_code=HSI)", "index_global", dict(ts_code="HSI", start_date="20200101", end_date="20261202", paged=True)),
        ("index_global(ts_code=IXIC)", "index_global", dict(ts_code="IXIC", start_date="20200101", end_date="20261202", paged=True)),
        ("yc_cb(ts_code=1001.CB,202611)", "yc_cb", dict(ts_code="1001.CB", start_date="20261101", end_date="20261202", paged=True)),
        ("index_daily(CBA00101.CS)", "index_daily", dict(ts_code="CBA00101.CS", start_date="20260101", end_date="20261202", paged=True)),
        ("index_daily(H11001.CSI)", "index_daily", dict(ts_code="H11001.CSI", start_date="20260101", end_date="20261202", paged=True)),
        ("index_daily(000012.SH)", "index_daily", dict(ts_code="000012.SH", start_date="20260101", end_date="20261202", paged=True)),
        ("index_daily(000832.CSI)", "index_daily", dict(ts_code="000832.CSI", start_date="20260101", end_date="20261202", paged=True)),
        ("fund_daily(trade_date=20261127)", "fund_daily", dict(trade_date="20261127", paged=True)),
        ("fund_adj(trade_date=20261127)", "fund_adj", dict(trade_date="20261127", paged=True)),
    ]
    for label, api, kw in a3_probes:
        t0 = time.time()
        try:
            df = tsc.query(api, **kw)
            extra = ""
            if len(df):
                for dc in ("trade_date", "ann_date", "end_date", "date"):
                    if dc in df.columns:
                        extra += f" {dc}={df[dc].min()}..{df[dc].max()}"
                        break
                if "ts_code" in df.columns:
                    extra += f" codes={df['ts_code'].nunique()}"
            print(f"  [OK]   {label:38s} rows={len(df):<6d} ({time.time()-t0:4.1f}s){extra}", flush=True)
        except Exception as e:
            print(f"  [FAIL] {label:38s} ({time.time()-t0:4.1f}s) {str(e)[:150]}", flush=True)


if __name__ == "__main__":
    main()
