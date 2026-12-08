"""Repeatable read-only Milestone 4 acceptance check (HANDOFF §7 M4 & §9).

Exits 0 iff all 16 strict assertions pass; exits 1 otherwise.
Zero database writes, zero external network calls.
"""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import date
from pathlib import Path

from sqlalchemy import text

from fund_quant.collect.market import (
    REQUIRED_BOND_INDICES,
    REQUIRED_DOMESTIC_INDICES,
    REQUIRED_GLOBAL_INDICES,
)
from fund_quant.config import settings
from fund_quant.db import get_engine

ROOT = Path(__file__).resolve().parent.parent

# M2 audited baseline invariants (must remain 100% untouched)
M2_FUND_NAV_COUNT = 38_961_474
M2_FUND_NAV_SUM_UNIT = "54895406.961828"
M2_FUND_NAV_SUM_ACCUM = "49710064.696508"
M2_FUND_NAV_MAX_FETCH = "2026-12-03 11:27:05.668844+08"
M2_V2_COUNT = 38_961_474
M2_V2_NONNULL = 34_624_308
M2_V2_SUM_ADJ = "49623666.465027"

M4_TABLES = [
    "index_basic",
    "index_daily",
    "risk_free_rate",
    "etf_daily",
    "etf_premium_discount",
]


def main() -> int:
    t0 = time.time()
    eng = get_engine()
    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {name}: {detail}")

    with eng.connect() as c:
        print("=== 1. M4 table row counts ===")
        tbl_counts: dict[str, int] = {}
        for t in M4_TABLES:
            cnt = int(c.execute(text(f'SELECT count(*) FROM "{t}"')).scalar())
            tbl_counts[t] = cnt
            print(f"  {t:24s}: {cnt:12,d}")

        print("\n=== 2. M4 collect_task summary ===")
        ct_rows = c.execute(text("""
            SELECT task, status, count(*) AS key_cnt, COALESCE(sum(rows), 0) AS total_rows
            FROM collect_task
            WHERE task LIKE 'raw_m4_%' OR task LIKE 'm4_%'
            GROUP BY task, status
            ORDER BY task, status
        """)).fetchall()
        print(f"  {'task':30s} {'status':8s} {'key_cnt':>8s} {'total_rows':>12s}")
        for task, st, kcnt, trows in ct_rows:
            print(f"  {task:30s} {st:8s} {kcnt:8d} {trows:12d}")

        print("\n=== 3. index_daily coverage ===")
        idx_rows = c.execute(text("""
            SELECT d.ts_code, COALESCE(b.name, '<MISSING>') AS name, b.market, d.source, d.api,
                   count(*) AS days, min(d.trade_date) AS d_min, max(d.trade_date) AS d_max
            FROM index_daily d
            LEFT JOIN index_basic b ON b.ts_code = d.ts_code
            GROUP BY d.ts_code, b.name, b.market, d.source, d.api
            ORDER BY b.market NULLS LAST, d.ts_code
        """)).fetchall()
        idx_map: dict[str, tuple[int, date, date]] = {}
        for tc, nm, mkt, src, api, days, dmin, dmax in idx_rows:
            idx_map[tc] = (int(days), dmin, dmax)
            print(f"  {tc:13s} | {str(mkt):6s} | {src:7s} | {days:5d}d [{dmin} .. {dmax}] | {nm}")

        print("\n=== 4. risk_free_rate coverage ===")
        rf_rows = c.execute(text("""
            SELECT rate_type, tenor, source, count(*) AS days,
                   min(rate_date) AS d_min, max(rate_date) AS d_max,
                   min(rate) AS r_min, max(rate) AS r_max
            FROM risk_free_rate
            GROUP BY rate_type, tenor, source
            ORDER BY rate_type, tenor, source
        """)).fetchall()
        rf_map: dict[tuple[str, str], tuple[int, date, date]] = {}
        for rt, ten, src, days, dmin, dmax, rmin, rmax in rf_rows:
            rf_map[(rt, ten)] = (int(days), dmin, dmax)
            print(f"  {rt:13s} {ten:7s} ({src:7s}): {days:5d}d [{dmin} .. {dmax}]  min={rmin}  max={rmax}")

        print("\n=== 5. Bond index cross-check (CBA00101.CS vs H11009.CSI aligned overlap) ===")
        bc = c.execute(text("""
            WITH j AS (
                SELECT a.trade_date, a.close AS ca, b.close AS cb
                FROM index_daily a
                JOIN index_daily b ON b.ts_code = 'H11009.CSI' AND b.trade_date = a.trade_date
                WHERE a.ts_code = 'CBA00101.CS'
            ),
            dret AS (
                SELECT trade_date,
                       (ca / lag(ca) OVER (ORDER BY trade_date) - 1)::float8 AS ra,
                       (cb / lag(cb) OVER (ORDER BY trade_date) - 1)::float8 AS rb
                FROM j
            ),
            mo AS (
                SELECT date_trunc('month', trade_date)::date AS ym,
                       (array_agg(ca ORDER BY trade_date DESC))[1] AS ca,
                       (array_agg(cb ORDER BY trade_date DESC))[1] AS cb
                FROM j GROUP BY 1
            ),
            mret AS (
                SELECT (ca / lag(ca) OVER (ORDER BY ym) - 1)::float8 AS ra,
                       (cb / lag(cb) OVER (ORDER BY ym) - 1)::float8 AS rb
                FROM mo
            )
            SELECT (SELECT count(*) FROM j) AS overlap_days,
                   (SELECT corr(ca::float8, cb::float8) FROM j) AS level_corr,
                   (SELECT corr(ra, rb) FROM dret WHERE ra IS NOT NULL AND rb IS NOT NULL) AS daily_corr_all,
                   (SELECT corr(ra, rb) FROM dret WHERE trade_date >= '2015-01-01' AND ra IS NOT NULL AND rb IS NOT NULL) AS daily_corr_2015,
                   (SELECT corr(ra, rb) FROM mret WHERE ra IS NOT NULL AND rb IS NOT NULL) AS monthly_corr
        """)).one()
        if bc.level_corr is not None:
            print(
                f"  overlap_days={bc.overlap_days}, level_corr={bc.level_corr:.6f}, "
                f"monthly_corr={bc.monthly_corr:.6f}, daily_corr_2015+={bc.daily_corr_2015:.6f}, "
                f"daily_corr_all={bc.daily_corr_all:.6f}"
            )
        else:
            print("  no overlap")

        print("\n=== 6. Strict M4 acceptance assertions ===")

        # 1. M2 invariants untouched
        fn = c.execute(text("""
            SELECT count(*)::bigint AS cnt,
                   sum(unit_nav)::text AS su,
                   sum(accum_nav)::text AS sa,
                   to_char(max(fetched_at) AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD HH24:MI:SS.US') || '+08' AS mf
            FROM fund_nav
        """)).one()
        v2 = c.execute(text("""
            SELECT count(*)::bigint AS cnt,
                   count(adj_nav)::bigint AS nn,
                   sum(adj_nav)::text AS sa
            FROM fund_nav_adj WHERE calc_version = 'v2'
        """)).one()
        ok1 = (
            fn.cnt == M2_FUND_NAV_COUNT
            and fn.su == M2_FUND_NAV_SUM_UNIT
            and fn.sa == M2_FUND_NAV_SUM_ACCUM
            and fn.mf == M2_FUND_NAV_MAX_FETCH
            and v2.cnt == M2_V2_COUNT
            and v2.nn == M2_V2_NONNULL
            and v2.sa == M2_V2_SUM_ADJ
        )
        record(
            "1. M2 raw fund_nav & fund_nav_adj(v2) invariants untouched",
            ok1,
            f"fund_nav={fn.cnt}, v2={v2.cnt}(nonnull={v2.nn}, sum={v2.sa})",
        )

        # 2. All 5 M4 tables populated
        empty = [t for t, n in tbl_counts.items() if n == 0]
        record(
            "2. All 5 M4 tables populated",
            len(empty) == 0,
            f"populated={len(M4_TABLES)-len(empty)}/{len(M4_TABLES)}, empty={empty}",
        )

        # 3. M4 collect_task zero failures
        failed_m4 = int(c.execute(text("""
            SELECT count(*) FROM collect_task
            WHERE (task LIKE 'raw_m4_%' OR task LIKE 'm4_%') AND status != 'ok'
        """)).scalar())
        ok_m4 = int(c.execute(text("""
            SELECT count(*) FROM collect_task
            WHERE (task LIKE 'raw_m4_%' OR task LIKE 'm4_%') AND status = 'ok'
        """)).scalar())
        record(
            "3. M4 collect_task 0 failures",
            failed_m4 == 0 and ok_m4 >= 6136,
            f"ok_keys={ok_m4}, non_ok_keys={failed_m4}",
        )

        # 4. index_basic markets & 0 orphan index_daily codes
        mkts = {
            r[0]: int(r[1]) for r in c.execute(
                text("SELECT market, count(*) FROM index_basic GROUP BY market ORDER BY market")
            ).fetchall()
        }
        expected_mkts = {"CSI", "SSE", "SZSE", "CNI", "SW", "MSCI", "CICC", "OTH", "GLOBAL", "CBOND"}
        miss_mkts = sorted(expected_mkts - set(mkts.keys()))
        orphan_idx = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT d.ts_code FROM index_daily d
                LEFT JOIN index_basic b ON b.ts_code = d.ts_code
                WHERE b.ts_code IS NULL ORDER BY d.ts_code
            """)).fetchall()
        ]
        record(
            "4. index_basic covers all markets & 0 orphan index_daily codes",
            not miss_mkts and not orphan_idx and tbl_counts["index_basic"] >= 18_800,
            f"total={tbl_counts['index_basic']}, markets={len(mkts)}, miss_mkts={miss_mkts}, orphan_daily={orphan_idx}",
        )

        # 5. All 8 required domestic equity indices present
        miss_dom = [k for k in REQUIRED_DOMESTIC_INDICES if k not in idx_map or idx_map[k][0] < 3500]
        hs300_days = idx_map.get("000300.SH", (0, None, None))[0]
        stale_dom = [k for k in REQUIRED_DOMESTIC_INDICES if k in idx_map and idx_map[k][2] < date(2026, 12, 2)]
        record(
            "5. Required 8 domestic equity indices complete (>=3500d, max>=2026-12-02)",
            not miss_dom and not stale_dom and hs300_days >= 6000,
            f"present={len(REQUIRED_DOMESTIC_INDICES)-len(miss_dom)}/8, 000300.SH={hs300_days}d, stale={stale_dom}",
        )

        # 6. Required bond indices present & aligned correlation check
        miss_bond = [k for k in REQUIRED_BOND_INDICES if k not in idx_map or idx_map[k][0] < 5500]
        corr_ok = (
            bc.level_corr is not None and bc.level_corr > 0.999
            and bc.monthly_corr is not None and bc.monthly_corr > 0.90
            and bc.daily_corr_2015 is not None and bc.daily_corr_2015 > 0.90
        )
        record(
            "6. Bond indices complete (CBA00101.CS + H11009.CSI + H11001.CSI) & correlated",
            not miss_bond and corr_ok,
            f"CBA00101.CS={idx_map.get('CBA00101.CS',(0,))[0]}d, H11009.CSI={idx_map.get('H11009.CSI',(0,))[0]}d, "
            f"H11001.CSI={idx_map.get('H11001.CSI',(0,))[0]}d, "
            f"lvl={bc.level_corr:.5f}, mo={bc.monthly_corr:.4f}, d15+={bc.daily_corr_2015:.4f}",
        )

        # 7. Required global indices present (HSI, SPX, NDX + bonus HKTECH/IXIC)
        miss_glb = [k for k in REQUIRED_GLOBAL_INDICES if k not in idx_map or idx_map[k][0] < 3000]
        record(
            "7. Global indices complete (HSI, SPX, NDX + HKTECH/IXIC)",
            not miss_glb and "HKTECH" in idx_map and "IXIC" in idx_map,
            f"HSI={idx_map.get('HSI',(0,))[0]}d, SPX={idx_map.get('SPX',(0,))[0]}d, "
            f"NDX={idx_map.get('NDX',(0,))[0]}d, HKTECH={idx_map.get('HKTECH',(0,))[0]}d, total_indices={len(idx_map)}",
        )

        # 8. index_daily OHLC sanity (0 close<=0 globally; 0 null/HL inversion on all 17 primary/required indices;
        #    all residual upstream index_global anomalies documented in data_quality_issue)
        primary_indices = list(
            REQUIRED_DOMESTIC_INDICES + ("H00300.CSI",) + REQUIRED_BOND_INDICES
            + REQUIRED_GLOBAL_INDICES + ("HKTECH", "IXIC")
        )
        bad_idx = c.execute(text("""
            SELECT count(*) FILTER (WHERE close IS NOT NULL AND close <= 0) AS nonpos_close,
                   count(*) FILTER (
                       WHERE ts_code = ANY(:prim)
                         AND (close IS NULL OR close <= 0 OR (high IS NOT NULL AND low IS NOT NULL AND high < low))
                   ) AS bad_primary,
                   count(*) FILTER (
                       WHERE close IS NULL OR close <= 0 OR (high IS NOT NULL AND low IS NOT NULL AND high < low)
                   ) AS bad_total,
                   count(DISTINCT ts_code) FILTER (
                       WHERE close IS NULL OR close <= 0 OR (high IS NOT NULL AND low IS NOT NULL AND high < low)
                   ) AS bad_codes
            FROM index_daily
        """), {"prim": primary_indices}).one()
        logged_bad_idx = int(c.execute(text("""
            SELECT count(DISTINCT ts_code) FROM data_quality_issue
            WHERE table_name = 'index_daily' AND rule = 'index_invalid_ohlc'
        """)).scalar())
        record(
            "8. index_daily OHLC sanity (0 close<=0, 0 primary anomalies, all upstream logged)",
            bad_idx.nonpos_close == 0 and bad_idx.bad_primary == 0 and bad_idx.bad_codes == logged_bad_idx,
            f"total_rows={tbl_counts['index_daily']}, nonpos_close={bad_idx.nonpos_close}, "
            f"bad_primary(17)={bad_idx.bad_primary}, upstream_global_anomalies={bad_idx.bad_total}rows/{bad_idx.bad_codes}codes(logged={logged_bad_idx})",
        )

        # 9. risk_free_rate completeness & value bounds
        sh_3m = rf_map.get(("shibor", "3m"), (0, None, None))
        sh_tenors = sum(1 for (rt, _), (d, _, _) in rf_map.items() if rt == "shibor" and d >= 5000)
        cn_10y = rf_map.get(("cn_gov_yield", "10y"), (0, None, None))
        us_10y = rf_map.get(("us_gov_yield", "10y"), (0, None, None))
        lpr_1y = rf_map.get(("lpr", "1y"), (0, None, None))
        bad_rf = int(c.execute(text("""
            SELECT count(*) FROM risk_free_rate
            WHERE tenor != '10y_2y' AND (rate IS NULL OR rate < 0 OR rate > 25)
        """)).scalar())
        record(
            "9. risk_free_rate complete (Shibor 8 tenors, LPR, CN/US gov yields) & sane",
            sh_tenors == 8 and sh_3m[0] >= 5000 and sh_3m[1] == date(2006, 10, 8)
            and cn_10y[0] >= 4000 and us_10y[0] >= 4000 and lpr_1y[0] >= 50 and bad_rf == 0,
            f"shibor_tenors={sh_tenors}/8(3m={sh_3m[0]}d from {sh_3m[1]}), lpr_1y={lpr_1y[0]}d, "
            f"cn_10y={cn_10y[0]}d, us_10y={us_10y[0]}d, bad_point_rates={bad_rf}",
        )

        # 10. etf_daily coverage (incl. delisted, §0.8) & has_quote consistency
        es = c.execute(text("""
            SELECT count(*) AS total_rows,
                   count(*) FILTER (WHERE has_quote) AS quote_rows,
                   count(*) FILTER (WHERE NOT has_quote) AS adj_only_rows,
                   count(*) FILTER (WHERE has_quote IS DISTINCT FROM (close IS NOT NULL)) AS bad_flag,
                   count(DISTINCT ts_code) AS total_funds,
                   count(DISTINCT ts_code) FILTER (WHERE has_quote) AS quote_funds
            FROM etf_daily
        """)).one()
        delisted_e = int(c.execute(text("""
            SELECT count(DISTINCT e.ts_code)
            FROM etf_daily e JOIN fund f ON f.ts_code = e.ts_code
            WHERE f.market = 'E' AND f.status = 'D' AND e.has_quote
        """)).scalar())
        live_e_q = int(c.execute(text("""
            SELECT count(DISTINCT e.ts_code)
            FROM etf_daily e JOIN fund f ON f.ts_code = e.ts_code
            WHERE f.market = 'E' AND f.status = 'L' AND e.has_quote
        """)).scalar())
        record(
            "10. etf_daily coverage (incl. delisted §0.8) & has_quote exact",
            es.total_rows >= 3_450_000 and es.quote_rows >= 3_290_000
            and es.bad_flag == 0 and delisted_e >= 600 and live_e_q >= 2200,
            f"total={es.total_rows:,d}, quotes={es.quote_rows:,d}, adj_only={es.adj_only_rows:,d}, "
            f"funds={es.total_funds}(live_q={live_e_q}, delisted_q={delisted_e}), bad_flag={es.bad_flag}",
        )

        # 11. etf_daily OHLC / volume / adj_factor sanity
        eb = c.execute(text("""
            SELECT count(*) FILTER (WHERE has_quote AND close <= 0) AS bad_close,
                   count(*) FILTER (WHERE has_quote AND high IS NOT NULL AND low IS NOT NULL AND high < low) AS bad_hl,
                   count(*) FILTER (WHERE has_quote AND (vol < 0 OR amount < 0)) AS neg_va,
                   count(*) FILTER (WHERE adj_factor IS NOT NULL AND adj_factor <= 0) AS bad_af
            FROM etf_daily
        """)).one()
        record(
            "11. etf_daily value sanity (0 bad close/high<low/neg vol/bad adj_factor)",
            eb.bad_close == 0 and eb.bad_hl == 0 and eb.neg_va == 0 and eb.bad_af == 0,
            f"bad_close={eb.bad_close}, bad_hl={eb.bad_hl}, neg_vol_amt={eb.neg_va}, bad_af={eb.bad_af}",
        )

        # 12. etf_premium_discount exact formula, flag & adj_close consistency (calc_version='v1')
        pm = c.execute(text("""
            SELECT count(*) AS total_rows,
                   count(DISTINCT ts_code) AS funds,
                   count(*) FILTER (WHERE is_outlier) AS out_rows,
                   count(*) FILTER (WHERE premium_rate IS DISTINCT FROM round((close / unit_nav) - 1, 8)) AS bad_prem,
                   count(*) FILTER (WHERE is_outlier IS DISTINCT FROM (abs((close / unit_nav) - 1) > 0.30)) AS bad_out
            FROM etf_premium_discount
            WHERE calc_version = 'v1'
        """)).one()
        bad_ac = int(c.execute(text("""
            SELECT count(*)
            FROM etf_premium_discount p
            JOIN etf_daily e ON e.ts_code = p.ts_code AND e.trade_date = p.trade_date
            WHERE p.calc_version = 'v1'
              AND p.adj_close IS DISTINCT FROM (
                  CASE WHEN e.adj_factor IS NOT NULL AND e.adj_factor > 0
                       THEN round(e.close * e.adj_factor, 6) ELSE NULL END
              )
        """)).scalar())
        record(
            "12. etf_premium_discount(v1) exact formula & outlier/adj_close invariants (§0.9)",
            pm.total_rows >= 2_500_000 and pm.bad_prem == 0 and pm.bad_out == 0 and bad_ac == 0,
            f"rows={pm.total_rows:,d}, funds={pm.funds}, outliers={pm.out_rows:,d}, "
            f"bad_prem={pm.bad_prem}, bad_out={pm.bad_out}, bad_adj_close={bad_ac}",
        )

        # 13. Liquid benchmark ETFs median |premium_rate| < 0.5%
        bench_etfs = ("510300.SH", "510050.SH", "159915.SZ", "511010.SH")
        b_stats = c.execute(text("""
            SELECT ts_code, count(*) AS cnt,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY abs(premium_rate)::float8) AS med_abs_pr
            FROM etf_premium_discount
            WHERE calc_version = 'v1' AND ts_code = ANY(:codes)
            GROUP BY ts_code ORDER BY ts_code
        """), {"codes": list(bench_etfs)}).fetchall()
        b_dict = {tc: (int(cnt), float(med)) for tc, cnt, med in b_stats}
        ok13 = len(b_dict) == len(bench_etfs) and all(cnt >= 1000 and med < 0.005 for cnt, med in b_dict.values())
        record(
            "13. Benchmark ETFs median |premium_rate| < 0.5%",
            ok13,
            ", ".join(f"{k}={b_dict[k][1]*100:.3f}%({b_dict[k][0]}d)" for k in sorted(b_dict)),
        )

    # 14. Raw archive retention check
    raw_dirs = [
        ("tushare", "index_basic"),
        ("tushare", "index_daily"),
        ("tushare", "index_global"),
        ("tushare", "shibor"),
        ("tushare", "shibor_lpr"),
        ("tushare", "fund_daily"),
        ("tushare", "fund_adj"),
        ("akshare", "bond_zh_us_yield_em"),
        ("akshare", "bond_new_composite_index_cbond"),
        ("akshare", "index_us_daily_sina"),
    ]
    raw_counts = {}
    for src, api in raw_dirs:
        p = settings.raw_dir / src / api
        raw_counts[f"{src}/{api}"] = sum(1 for _ in p.rglob("*.json.gz")) if p.exists() else 0
    empty_raw = [k for k, v in raw_counts.items() if v == 0]
    record(
        "14. Raw .json.gz archives retained for all M4 endpoints (§0.2)",
        not empty_raw,
        f"dirs={len(raw_dirs)-len(empty_raw)}/{len(raw_dirs)}, empty={empty_raw}",
    )

    # 15. Alembic ORM <-> DB schema zero drift
    alembic_exe = Path(sys.executable).parent / ("alembic.exe" if sys.platform == "win32" else "alembic")
    r_al = subprocess.run([str(alembic_exe), "check"], cwd=str(ROOT), capture_output=True, text=True)
    record(
        "15. Alembic ORM <-> DB schema zero drift (`alembic check`)",
        r_al.returncode == 0,
        f"returncode={r_al.returncode}",
    )

    # 16. Deep audit guards: paging non-truncation, 0 empty/orphan etf_daily rows, pct_chg identity,
    #     10y_2y spread identity, shibor 3m 0 missing SSE days, NDX↔IXIC & H00300↔000300 correlation
    with eng.connect() as c:
        g_etf = c.execute(text("""
            WITH pf AS (
                SELECT ts_code,
                       count(*) FILTER (WHERE has_quote) AS q_cnt,
                       count(*) FILTER (WHERE adj_factor IS NOT NULL) AS af_cnt
                FROM etf_daily GROUP BY ts_code
            )
            SELECT (SELECT count(*) FROM etf_daily WHERE NOT has_quote AND adj_factor IS NULL) AS empty_rows,
                   (SELECT count(DISTINCT e.ts_code) FROM etf_daily e
                    LEFT JOIN fund f ON f.ts_code = e.ts_code
                    WHERE f.ts_code IS NULL OR f.market != 'E') AS non_e_or_orphan,
                   (SELECT count(*) FROM etf_daily
                    WHERE has_quote AND pre_close > 0 AND pct_chg IS NOT NULL
                      AND (abs(pct_chg - ((close / pre_close - 1) * 100)) > 1.0
                           OR abs(change - (close - pre_close)) > 0.01)) AS bad_etf_chg,
                   (SELECT count(*) FROM pf WHERE q_cnt > 5000) AS q_gt_5000,
                   (SELECT count(*) FROM pf WHERE q_cnt = 5000) AS q_eq_5000,
                   (SELECT count(*) FROM pf WHERE af_cnt > 2000) AS af_gt_2000,
                   (SELECT count(*) FROM pf WHERE af_cnt = 2000) AS af_eq_2000
        """)).one()
        bad_idx_pc = int(c.execute(text("""
            SELECT count(*) FROM index_daily
            WHERE pct_chg IS NOT NULL AND pre_close > 0 AND close IS NOT NULL
              AND abs(pct_chg - ((close / pre_close - 1) * 100)) > 0.05
        """)).scalar())
        bad_spread = int(c.execute(text("""
            SELECT count(*)
            FROM risk_free_rate y10
            JOIN risk_free_rate y2 ON y2.rate_date = y10.rate_date AND y2.rate_type = y10.rate_type AND y2.tenor = '2y'
            JOIN risk_free_rate sp ON sp.rate_date = y10.rate_date AND sp.rate_type = y10.rate_type AND sp.tenor = '10y_2y'
            WHERE y10.rate_type IN ('cn_gov_yield', 'us_gov_yield') AND y10.tenor = '10y'
              AND abs((y10.rate - y2.rate) - sp.rate) > 0.01
        """)).scalar())
        sh_miss_sse = int(c.execute(text("""
            SELECT count(*) FROM trade_calendar tc
            WHERE tc.exchange = 'SSE' AND tc.is_open = true
              AND tc.cal_date BETWEEN '2006-10-08' AND '2026-12-02'
              AND NOT EXISTS (
                  SELECT 1 FROM risk_free_rate r
                  WHERE r.rate_type = 'shibor' AND r.tenor = '3m' AND r.rate_date = tc.cal_date
              )
        """)).scalar())
        ndx_corr = float(c.execute(text("""
            WITH j AS (
                SELECT a.trade_date, a.close AS ca, b.close AS cb
                FROM index_daily a JOIN index_daily b ON b.ts_code = 'IXIC' AND b.trade_date = a.trade_date
                WHERE a.ts_code = 'NDX'
            ), r AS (
                SELECT (ca / lag(ca) OVER (ORDER BY trade_date) - 1)::float8 AS ra,
                       (cb / lag(cb) OVER (ORDER BY trade_date) - 1)::float8 AS rb FROM j
            )
            SELECT corr(ra, rb) FROM r WHERE ra IS NOT NULL
        """)).scalar() or 0.0)
        h300_corr = float(c.execute(text("""
            WITH j AS (
                SELECT a.trade_date, a.close AS ca, b.close AS cb
                FROM index_daily a JOIN index_daily b ON b.ts_code = '000300.SH' AND b.trade_date = a.trade_date
                WHERE a.ts_code = 'H00300.CSI'
            ), r AS (
                SELECT (ca / lag(ca) OVER (ORDER BY trade_date) - 1)::float8 AS ra,
                       (cb / lag(cb) OVER (ORDER BY trade_date) - 1)::float8 AS rb FROM j
            )
            SELECT corr(ra, rb) FROM r WHERE ra IS NOT NULL
        """)).scalar() or 0.0)
        ok16 = (
            g_etf.empty_rows == 0 and g_etf.non_e_or_orphan == 0 and g_etf.bad_etf_chg == 0
            and g_etf.q_gt_5000 >= 20 and g_etf.q_eq_5000 == 0
            and g_etf.af_gt_2000 >= 400 and g_etf.af_eq_2000 == 0
            and bad_idx_pc == 0 and bad_spread == 0 and sh_miss_sse == 0
            and ndx_corr > 0.95 and h300_corr > 0.999
        )
        record(
            "16. Audit guards: no truncation/orphans, pct_chg & spread identities, cross-index corrs",
            ok16,
            f"empty={g_etf.empty_rows}, non_e={g_etf.non_e_or_orphan}, bad_etf_chg={g_etf.bad_etf_chg}, "
            f"q>5k={g_etf.q_gt_5000}(eq={g_etf.q_eq_5000}), af>2k={g_etf.af_gt_2000}(eq={g_etf.af_eq_2000}), "
            f"bad_idx_pc={bad_idx_pc}, bad_spread={bad_spread}, shibor_miss_sse={sh_miss_sse}, "
            f"ndx_ixic={ndx_corr:.4f}, h300_300={h300_corr:.5f}",
        )

    print("\n=== 7. M4 raw archive counts ===")
    for k, v in raw_counts.items():
        print(f"  {k:44s}: {v:6,d} .json.gz")

    elapsed = time.time() - t0
    failed = [name for name, ok, _ in checks if not ok]
    print()
    if failed:
        print(f"M4 CHECK FAILED ({len(failed)}/{len(checks)} failed) in {elapsed:.1f}s: {failed}")
        return 1
    print(f"M4 CHECK PASSED: ALL {len(checks)} ASSERTIONS SUCCEEDED in {elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
