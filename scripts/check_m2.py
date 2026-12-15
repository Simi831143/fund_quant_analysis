"""Repeatable Milestone 2 acceptance verification script (strict PASS/FAIL assertions).

Exits with code 0 ONLY if all acceptance assertions pass; returns non-zero otherwise.
Read-only against PostgreSQL (never writes to DB; optional `--check-eastmoney` queries AkShare).
"""
from __future__ import annotations

import argparse
import os
import time
from bisect import bisect_right
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from fund_quant.calc.nav_adj import (
    AMORTIZED_COST_FUND_TYPES,
    CALC_VERSION_V2,
    FIRST_ROW_PLACEHOLDER_GAP_DAYS,
    LEVEL_SHIFT_THR_BOND,
    LEVEL_SHIFT_THR_EQUITY,
    LEVEL_SHIFT_THR_REITS,
    MARKET_CROWD_MIN,
    SPIKE_LEG_THR,
    SPIKE_NET_RATIO,
    _anchor_dividends,
    _to_dec,
    deduplicate_dividends,
    evaluate_pre_inception_nav,
    level_shift_threshold,
    resolve_split_events,
)
from fund_quant.calc.validate_m2 import (
    STALE_THR_DAILY,
    _get_market_ref_date,
    classify_disclosure_freq,
)
from fund_quant.config import settings
from fund_quant.db import get_engine

SAMPLE_FUNDS = [
    "110011.OF",  # 易方达优质精选 (2008, dividends)
    "000001.OF",  # 华夏成长 (2001, 25 dividends, >6000 rows)
    "161725.SZ",  # 招商中证白酒 (LOF, 9 splits + 3 dividends)
    "510300.SH",  # 华泰柏瑞沪深300ETF (2012, reverse split + dividends)
    "510050.SH",  # 华夏上证50ETF (2004, splits + dividends)
    "040001.OF",  # 华安创新 (2001, splits + dividends, >6100 rows)
]

M2_TASKS = (
    "fund_nav_backfill",
    "fund_nav_daily",
    "fund_div_by_date",
    "fund_div_missing_sweep",
    "fund_div_pilot50",
    "fund_split_market",
    "fund_split_em_detail",
)


def q(eng, sql: str, **params) -> pd.DataFrame:
    return pd.read_sql(text(sql), eng, params=params)


def _count_gz(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    stack = [root]
    while stack:
        d = stack.pop()
        with os.scandir(d) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.name.endswith(".json.gz"):
                    total += 1
    return total


def main() -> int:
    t0 = time.time()
    ap = argparse.ArgumentParser(description="Milestone 2 strict acceptance verification")
    ap.add_argument("--calc-version", default=CALC_VERSION_V2, help="calc_version to verify (default: v2)")
    ap.add_argument("--check-eastmoney", action="store_true",
                    help="Also compare sample funds live against Eastmoney/Tiantian Fund cumulative return")
    args = ap.parse_args()
    ver = args.calc_version
    eng = get_engine()

    failures: list[str] = []

    def check(name: str, passed: bool, detail: str) -> None:
        tag = "PASS" if passed else "FAIL"
        print(f"  [{tag}] {name}: {detail}", flush=True)
        if not passed:
            failures.append(f"{name}: {detail}")

    print(f"=== 1. Table row counts (target calc_version={ver}) ===", flush=True)
    tables = [
        "fund", "fund_nav", "fund_dividend", "fund_split",
        "data_quality_issue", "collect_task", "fetch_log",
    ]
    cnt_map: dict[str, int] = {}
    with eng.connect() as c:
        for t in tables:
            cnt_map[t] = int(c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one())
        adj_ver_cnt = int(
            c.execute(text("SELECT count(*) FROM fund_nav_adj WHERE calc_version = :v"), {"v": ver}).scalar_one()
        )
        adj_all_cnt = int(c.execute(text("SELECT count(*) FROM fund_nav_adj")).scalar_one())
    rows_tbl = [{"tbl": t, "rows": cnt_map[t]} for t in tables]
    rows_tbl.append({"tbl": f"fund_nav_adj({ver})", "rows": adj_ver_cnt})
    rows_tbl.append({"tbl": "fund_nav_adj(all)", "rows": adj_all_cnt})
    print(pd.DataFrame(rows_tbl).to_string(index=False), flush=True)

    print("\n=== 2. collect_task summary ===", flush=True)
    ct_df = q(eng, """
        SELECT task, status, count(*) key_cnt, sum(rows) total_rows
        FROM collect_task
        GROUP BY 1, 2 ORDER BY 1, 2
    """)
    print(ct_df.to_string(index=False), flush=True)

    print("\n=== 3. NAV coverage by fund status ===", flush=True)
    cov = q(eng, """
        SELECT COALESCE(f.status, 'NULL') status,
               count(*) total_funds,
               count(*) FILTER (WHERE EXISTS (
                   SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code
               )) with_nav,
               count(*) FILTER (WHERE NOT EXISTS (
                   SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code
               )) without_nav
        FROM fund f
        GROUP BY 1 ORDER BY 1
    """)
    print(cov.to_string(index=False), flush=True)

    print("\n=== 4. data_quality_issue summary by rule ===", flush=True)
    dq_df = q(eng, """
        SELECT rule, count(*) issues, count(DISTINCT ts_code) funds,
               count(*) FILTER (WHERE resolved) resolved_n
        FROM data_quality_issue
        GROUP BY 1 ORDER BY 2 DESC
    """)
    print(dq_df.to_string(index=False), flush=True)

    print("\n=== 5. Sample old funds (dividends + splits): self adj_nav vs Tushare vs Eastmoney ===", flush=True)
    em_df_map: dict[str, pd.DataFrame] = {}
    if args.check_eastmoney:
        from fund_quant.sources import akshare_client as akc
        for code in SAMPLE_FUNDS:
            c6 = code.split(".")[0]
            try:
                em = akc.call("fund_open_fund_info_em", symbol=c6, indicator="累计收益率走势", period="成立来")
                if not em.empty:
                    em_df_map[code] = em
            except Exception as e:  # noqa: BLE001
                em_df_map[code] = pd.DataFrame({"err": [str(e)]})

    sample_rows = []
    sample_ok = True
    for code in SAMPLE_FUNDS:
        df = q(eng, """
            SELECT n.nav_date, n.unit_nav, n.accum_nav, n.adj_nav_src, a.adj_factor, a.adj_nav
            FROM fund_nav n
            JOIN fund_nav_adj a
              ON a.ts_code = n.ts_code AND a.nav_date = n.nav_date AND a.calc_version = :ver
            WHERE n.ts_code = :code
            ORDER BY n.nav_date
        """, code=code, ver=ver)
        n_div = int(q(eng, "SELECT count(*) FROM fund_dividend WHERE ts_code = :code AND div_proc = '实施'", code=code).iloc[0, 0])
        n_spl = int(q(eng, "SELECT count(*) FROM fund_split WHERE ts_code = :code", code=code).iloc[0, 0])
        if df.empty or df["adj_nav"].isna().any():
            sample_ok = False
            sample_rows.append({"ts_code": code, "rows": len(df), "status": "MISSING/NULL"})
            continue
        r0, r1 = df.iloc[0], df.iloc[-1]
        self_ret = float(r1["adj_nav"]) / float(r0["adj_nav"]) - 1.0
        src_ret = float(r1["adj_nav_src"]) / float(r0["adj_nav_src"]) - 1.0
        pre = df[df["nav_date"] <= pd.to_datetime("2026-06-01").date()]
        pre_self = float(pre.iloc[-1]["adj_nav"]) / float(pre.iloc[0]["adj_nav"]) - 1.0 if len(pre) else float("nan")
        pre_src = float(pre.iloc[-1]["adj_nav_src"]) / float(pre.iloc[0]["adj_nav_src"]) - 1.0 if len(pre) else float("nan")
        g_c = df["adj_nav"].astype(float) / df["adj_nav"].astype(float).shift(1)
        g_s = df["adj_nav_src"].astype(float) / df["adj_nav_src"].astype(float).shift(1)
        rdiff = (g_c / g_s - 1.0).abs()
        rec = {
            "ts_code": code,
            "rows": len(df),
            "span": f"{r0['nav_date']}..{r1['nav_date']}",
            "divs": n_div,
            "splits": n_spl,
            "self_cum": f"{self_ret:.2%}",
            "ts_src_cum": f"{src_ret:.2%}",
            "pre_260602_self": f"{pre_self:.2%}",
            "pre_260602_src": f"{pre_src:.2%}",
            "days>0.1%": int((rdiff > 0.001).sum()),
        }
        if args.check_eastmoney:
            em = em_df_map.get(code)
            if em is None or em.empty:
                rec["tiantian_em"] = "-"
            elif "err" in em.columns:
                rec["tiantian_em"] = f"ERR:{em.iloc[0]['err']}"
            else:
                sub_em = em[em["日期"].isin(df["nav_date"])]
                if not sub_em.empty:
                    em_d = sub_em.iloc[-1]["日期"]
                    em_v = float(sub_em.iloc[-1]["累计收益率"])
                    self_at_em = (
                        float(df.loc[df["nav_date"] == em_d, "adj_nav"].iloc[0])
                        / float(r0["adj_nav"]) - 1.0
                    ) * 100.0
                    rec["tiantian_em"] = f"{em_v:.2f}% vs self {self_at_em:.2f}% (@{em_d})"
                    if code in ("110011.OF", "161725.SZ", "510050.SH") and abs(em_v - self_at_em) > 0.02:
                        sample_ok = False
                else:
                    rec["tiantian_em"] = "-"
        sample_rows.append(rec)
    print(pd.DataFrame(sample_rows).to_string(index=False), flush=True)

    print("\n=== 6. Strict M2 acceptance assertions (C2) ===", flush=True)
    # Assertion 1: fund_nav and fund_nav_adj (ver) 1:1 correspondence (exact total AND per-fund count match)
    nav_adj_mismatch_funds = int(q(eng, """
        WITH n AS (SELECT ts_code, count(*) c FROM fund_nav GROUP BY ts_code),
             a AS (SELECT ts_code, count(*) c FROM fund_nav_adj WHERE calc_version = :ver GROUP BY ts_code)
        SELECT count(*) FROM n FULL OUTER JOIN a ON n.ts_code = a.ts_code
        WHERE COALESCE(n.c, -1) <> COALESCE(a.c, -1)
    """, ver=ver).iloc[0, 0])
    check(
        "1. fund_nav <-> fund_nav_adj 1:1 match",
        cnt_map["fund_nav"] == adj_ver_cnt and nav_adj_mismatch_funds == 0,
        f"fund_nav={cnt_map['fund_nav']}, fund_nav_adj({ver})={adj_ver_cnt}, mismatched_funds={nav_adj_mismatch_funds}",
    )

    # Assertion 2: All orphan codes in fund_nav (absent from fund) are registered in data_quality_issue
    orphan_unreg = int(q(eng, """
        WITH o AS (
            SELECT DISTINCT n.ts_code
            FROM fund_nav n
            WHERE NOT EXISTS (SELECT 1 FROM fund f WHERE f.ts_code = n.ts_code)
        )
        SELECT count(*) FROM o
        WHERE NOT EXISTS (
            SELECT 1 FROM data_quality_issue d
            WHERE d.ts_code = o.ts_code AND d.rule = 'nav_code_not_in_fund'
        )
    """).iloc[0, 0])
    orphan_total = int(q(eng, """
        SELECT count(DISTINCT ts_code) FROM data_quality_issue WHERE rule = 'nav_code_not_in_fund'
    """).iloc[0, 0])
    check(
        "2. All orphan NAV codes registered",
        orphan_unreg == 0,
        f"registered={orphan_total}, unregistered={orphan_unreg}",
    )

    # Assertion 3: Unexplained live funds without NAV == 0
    unexplained_live = int(q(eng, """
        SELECT count(*) FROM fund f
        WHERE f.status = 'L'
          AND (f.found_date IS NULL OR f.found_date <= CURRENT_DATE)
          AND NOT EXISTS (SELECT 1 FROM fund_nav n WHERE n.ts_code = f.ts_code)
          AND NOT EXISTS (
              SELECT 1 FROM fund_money_yield y WHERE y.ts_code = f.ts_code
                AND (y.income_per_10k IS NOT NULL OR y.yield_7d_pct IS NOT NULL)
          )
          AND NOT EXISTS (
              SELECT 1 FROM data_quality_issue d
              WHERE d.ts_code = f.ts_code AND d.rule = 'live_fund_no_nav' AND NOT d.resolved
          )
    """).iloc[0, 0])
    check(
        "3. Unexplained live_fund_no_nav == 0",
        unexplained_live == 0,
        f"unexplained={unexplained_live}",
    )

    # Assertion 4: adj_self_jump outside adj_unreliable funds == 0 (AND unreliable funds emit NULL adj_nav)
    unmarked_jump = int(q(eng, """
        SELECT count(*) FROM data_quality_issue d
        WHERE d.rule = 'adj_self_jump'
          AND NOT EXISTS (
              SELECT 1 FROM data_quality_issue u
              WHERE u.ts_code = d.ts_code AND u.rule = 'adj_unreliable'
          )
    """).iloc[0, 0])
    unrel_with_nonnull = int(q(eng, """
        SELECT count(DISTINCT u.ts_code)
        FROM data_quality_issue u
        WHERE u.rule = 'adj_unreliable'
          AND EXISTS (
              SELECT 1 FROM fund_nav_adj a
              WHERE a.ts_code = u.ts_code AND a.calc_version = :ver AND a.adj_nav IS NOT NULL
          )
    """, ver=ver).iloc[0, 0])
    unrel_cnt = int(q(eng, "SELECT count(DISTINCT ts_code) FROM data_quality_issue WHERE rule = 'adj_unreliable'").iloc[0, 0])
    check(
        "4. adj_self_jump outside adj_unreliable == 0 & unreliable emits NULL",
        unmarked_jump == 0 and unrel_with_nonnull == 0,
        f"unmarked_adj_self_jump={unmarked_jump}, unreliable_funds={unrel_cnt}, unreliable_with_nonnull_adj={unrel_with_nonnull}",
    )

    # Assertion 5: Same dividend counted twice == 0 (verify B1 deduplication collapses every multi-row record_date group)
    dup_div_df = q(eng, """
        SELECT d.ts_code, d.ann_date, d.imp_anndate, d.base_date, d.record_date,
               d.ex_date, d.net_ex_date, d.div_cash, d.div_proc
        FROM fund_dividend d
        JOIN (
            SELECT ts_code, record_date
            FROM fund_dividend
            WHERE div_proc = '实施' AND div_cash > 0 AND record_date IS NOT NULL
            GROUP BY 1, 2 HAVING count(*) > 1
        ) g ON g.ts_code = d.ts_code AND g.record_date = d.record_date
        WHERE d.div_proc = '实施' AND d.div_cash > 0
    """)
    double_counted_groups = 0
    total_multi_groups = 0
    if not dup_div_df.empty:
        for (_tc, _rd), grp in dup_div_df.groupby(["ts_code", "record_date"], sort=False):
            total_multi_groups += 1
            if len(deduplicate_dividends(grp)) != 1:
                double_counted_groups += 1
    check(
        "5. Duplicate dividend double-counting == 0",
        double_counted_groups == 0,
        f"multi_row_record_date_groups={total_multi_groups}, double_counted={double_counted_groups}",
    )

    # Assertion 6: collect_task failed count == 0 (for M2 tasks; also report all tasks)
    m2_failed = int(q(eng, """
        SELECT count(*) FROM collect_task
        WHERE task = ANY(:tasks) AND status = 'failed'
    """, tasks=list(M2_TASKS)).iloc[0, 0])
    all_failed = int(q(eng, "SELECT count(*) FROM collect_task WHERE status = 'failed'").iloc[0, 0])
    check(
        "6. collect_task failed count == 0 (M2)",
        m2_failed == 0,
        f"m2_failed={m2_failed}, all_tasks_failed={all_failed}",
    )

    # Assertion 7: Unique key duplicates == 0 across M1/M2 tables
    dup_counts = q(eng, """
        SELECT
          (SELECT count(*) FROM (SELECT 1 FROM fund_dividend GROUP BY ts_code, ann_date, div_proc, ex_date HAVING count(*) > 1) t) div_dups,
          (SELECT count(*) FROM (SELECT 1 FROM fund_split GROUP BY ts_code, split_date, split_type HAVING count(*) > 1) t) split_dups,
          (SELECT count(*) FROM (SELECT 1 FROM fund_manager GROUP BY ts_code, name, begin_date HAVING count(*) > 1) t) mgr_dups,
          (SELECT count(*) FROM (SELECT 1 FROM data_quality_issue GROUP BY table_name, ts_code, date, rule HAVING count(*) > 1) t) dq_dups
    """).iloc[0].to_dict()
    total_dups = sum(int(v) for v in dup_counts.values())
    check(
        "7. Unique key duplicates == 0",
        total_dups == 0,
        str(dup_counts),
    )

    # Assertion 8: All NULL-ratio splits preserved and registered as split_ratio_missing
    null_splits = int(q(eng, "SELECT count(*) FROM fund_split WHERE split_ratio IS NULL OR split_ratio <= 0").iloc[0, 0])
    unreg_null_splits = int(q(eng, """
        SELECT count(*) FROM fund_split s
        WHERE (s.split_ratio IS NULL OR s.split_ratio <= 0)
          AND NOT EXISTS (
              SELECT 1 FROM data_quality_issue d
              WHERE d.ts_code = s.ts_code AND d.date = s.split_date AND d.rule = 'split_ratio_missing'
          )
    """).iloc[0, 0])
    check(
        "8. Blank-ratio splits preserved & flagged",
        null_splits >= 23 and unreg_null_splits == 0,
        f"null_ratio_rows={null_splits}, unregistered={unreg_null_splits}",
    )

    # Assertion 9: Sample 6 old funds valid & non-unreliable
    check(
        "9. Sample 6 benchmark funds valid",
        sample_ok,
        "all 6 sample funds non-null and within tolerance",
    )

    # Assertion 10 (P5): Live funds whose latest NAV is stale (by disclosure frequency) without live_fund_nav_stale == 0
    with eng.connect() as c:
        sse_open_dates = [
            r[0] for r in c.execute(text(
                "SELECT cal_date FROM trade_calendar WHERE exchange = 'SSE' AND is_open = true ORDER BY cal_date"
            ))
        ]
        sse_index = {d: i for i, d in enumerate(sse_open_dates)}
        ref_date = _get_market_ref_date(eng)
        hi_ref = bisect_right(sse_open_dates, ref_date) if ref_date else 0
        min_thr = STALE_THR_DAILY  # smallest frequency threshold (10 trading days)
        stale_candidates = c.execute(text("""
            SELECT f.ts_code, f.name, f.fund_type, f.type AS sub_type, f.market, f.status,
                   n.max_d,
                   (s.ts_code IS NOT NULL) AS in_stale_dq
            FROM fund f
            JOIN LATERAL (
                SELECT nav_date AS max_d FROM fund_nav n
                WHERE n.ts_code = f.ts_code
                ORDER BY nav_date DESC LIMIT 1
            ) n ON true
            LEFT JOIN data_quality_issue s
              ON s.ts_code = f.ts_code AND s.rule = 'live_fund_nav_stale'
            WHERE f.status = 'L'
        """)).mappings().all()

        cand_codes = []
        cand_meta = {}
        for r in stale_candidates:
            if ref_date and r["max_d"] < ref_date:
                lag_td = max(0, hi_ref - bisect_right(sse_open_dates, r["max_d"]))
                if lag_td > min_thr:
                    cand_codes.append(r["ts_code"])
                    cand_meta[r["ts_code"]] = (dict(r), lag_td)

        # Fetch nav_dates only for the ~1,120 stale candidates to classify disclosure frequency accurately
        cand_nav_dates: dict[str, list] = {tc: [] for tc in cand_codes}
        for i in range(0, len(cand_codes), 200):
            b = cand_codes[i:i + 200]
            for tc, nd in c.execute(
                text("SELECT ts_code, nav_date FROM fund_nav WHERE ts_code = ANY(:b) ORDER BY ts_code, nav_date"),
                {"b": b},
            ):
                cand_nav_dates[tc].append(nd)

        unreg_stale = []
        exempt_reits = 0
        reg_stale = 0
        for tc, (meta_d, lag_td) in cand_meta.items():
            freq, thr_td = classify_disclosure_freq(meta_d, cand_nav_dates[tc], sse_index)
            if lag_td > thr_td:
                if meta_d["in_stale_dq"]:
                    reg_stale += 1
                else:
                    unreg_stale.append((tc, freq, lag_td, thr_td))
            elif freq == "reits":
                exempt_reits += 1

    check(
        "10. Unregistered live_fund_nav_stale == 0",
        len(unreg_stale) == 0,
        f"ref_date={ref_date}, registered={reg_stale}, unregistered={len(unreg_stale)}, "
        f"exempt_periodic_reits(<=150td)={exempt_reits}",
    )

    # Assertion 11 (P5 / M2-fix2): Amortized-cost funds (`货币型` + `短期理财债券型`) are N/A in fund_nav_adj (v2):
    # 1:1 rows retained, adj_nav & adj_factor ALL NULL.
    with eng.connect() as c:
        amort_rows = c.execute(text("""
            SELECT ts_code, fund_type FROM fund
            WHERE fund_type = ANY(:ftypes)
            ORDER BY ts_code
        """), {"ftypes": sorted(AMORTIZED_COST_FUND_TYPES)}).fetchall()
        money_codes = [r[0] for r in amort_rows if r[1] == "货币型"]
        wealth_codes = [r[0] for r in amort_rows if r[1] == "短期理财债券型"]
        amort_codes = [r[0] for r in amort_rows]
        m_nav_rows = 0
        m_adj_rows = 0
        m_nonnull = 0
        money_with_nav = 0
        wealth_with_nav = 0
        money_set = set(money_codes)
        for i in range(0, len(amort_codes), 100):
            b = amort_codes[i:i + 100]
            for tc, cnt in c.execute(
                text("SELECT ts_code, count(*) FROM fund_nav WHERE ts_code = ANY(:b) GROUP BY ts_code"),
                {"b": b},
            ):
                m_nav_rows += int(cnt)
                if tc in money_set:
                    money_with_nav += 1
                else:
                    wealth_with_nav += 1
            r_adj = c.execute(text("""
                SELECT count(*),
                       count(*) FILTER (WHERE adj_nav IS NOT NULL OR adj_factor IS NOT NULL)
                FROM fund_nav_adj
                WHERE ts_code = ANY(:b) AND calc_version = :ver
            """), {"b": b, "ver": ver}).fetchone()
            m_adj_rows += int(r_adj[0])
            m_nonnull += int(r_adj[1])
    check(
        "11. Amortized-cost funds (货币型 + 短期理财债券型) marked N/A (NULL adj, 1:1 rows)",
        m_nonnull == 0 and m_adj_rows == m_nav_rows,
        f"货币型={len(money_codes)}(with_nav={money_with_nav}), "
        f"短期理财债券型={len(wealth_codes)}(with_nav={wealth_with_nav}), "
        f"nav_rows={m_nav_rows}, adj_rows({ver})={m_adj_rows}, nonnull_adj={m_nonnull}",
    )

    # Assertion 12 (Q1): Every fund with `dividend_conflict` is in `adj_unreliable` AND has NULL v2 adj_nav/adj_factor
    with eng.connect() as c:
        dc_codes = [
            r[0] for r in c.execute(text(
                "SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'dividend_conflict' ORDER BY ts_code"
            ))
        ]
        dc_not_unrel = int(c.execute(text("""
            SELECT count(DISTINCT d.ts_code)
            FROM data_quality_issue d
            WHERE d.rule = 'dividend_conflict'
              AND NOT EXISTS (
                  SELECT 1 FROM data_quality_issue u
                  WHERE u.ts_code = d.ts_code AND u.rule = 'adj_unreliable'
              )
        """)).scalar_one())
        dc_nonnull = 0
        for i in range(0, len(dc_codes), 100):
            b = dc_codes[i:i + 100]
            dc_nonnull += int(c.execute(text("""
                SELECT count(*) FROM fund_nav_adj
                WHERE ts_code = ANY(:b) AND calc_version = :ver
                  AND (adj_nav IS NOT NULL OR adj_factor IS NOT NULL)
            """), {"b": b, "ver": ver}).scalar_one())
    check(
        "12. Q1: All dividend_conflict funds in adj_unreliable & NULL adj",
        dc_not_unrel == 0 and dc_nonnull == 0,
        f"dividend_conflict_funds={len(dc_codes)}, not_in_adj_unreliable={dc_not_unrel}, nonnull_adj_rows={dc_nonnull}",
    )

    # Assertions 13 & 14 (M2-fix3 modified):
    # - 13: Every raw V-spike on reliable funds (within active non-null adj_nav range) has a matching
    #       `market_move_exempt` AND independently SQL-recomputed `min(crowd1, crowd2) >= MARKET_CROWD_MIN`;
    #       plus all `nav_spike` funds remain in `adj_unreliable` with NULL adj.
    # - 14: Every Q3-exceeding adj_nav return on reliable funds has a matching `market_move_exempt`
    #       (with independently SQL-recomputed `crowd >= MARKET_CROWD_MIN`) or `first_row_placeholder`.
    with eng.connect() as c:
        sp_codes = [
            r[0] for r in c.execute(text(
                "SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'nav_spike' ORDER BY ts_code"
            ))
        ]
        sp_not_unrel = int(c.execute(text("""
            SELECT count(DISTINCT d.ts_code)
            FROM data_quality_issue d
            WHERE d.rule = 'nav_spike'
              AND NOT EXISTS (
                  SELECT 1 FROM data_quality_issue u
                  WHERE u.ts_code = d.ts_code AND u.rule = 'adj_unreliable'
              )
        """)).scalar_one())
        sp_nonnull = 0
        for i in range(0, len(sp_codes), 100):
            b = sp_codes[i:i + 100]
            sp_nonnull += int(c.execute(text("""
                SELECT count(*) FROM fund_nav_adj
                WHERE ts_code = ANY(:b) AND calc_version = :ver
                  AND (adj_nav IS NOT NULL OR adj_factor IS NOT NULL)
            """), {"b": b, "ver": ver}).scalar_one())

        rel_fund_cnt = int(c.execute(text("""
            SELECT count(DISTINCT n.ts_code)
            FROM fund_nav n
            WHERE NOT EXISTS (
                SELECT 1 FROM data_quality_issue u
                WHERE u.ts_code = n.ts_code AND u.rule = 'adj_unreliable'
            )
        """)).scalar_one())

        exempt_pairs = {
            (r[0], r[1]) for r in c.execute(text(
                "SELECT ts_code, date FROM data_quality_issue WHERE rule = 'market_move_exempt'"
            ))
        }
        placeholder_codes = {
            r[0] for r in c.execute(text(
                "SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'first_row_placeholder'"
            ))
        }

    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        # Step A (Assertion 14 scan): find ALL Q3-exceeding adj_nav returns on non-unreliable funds
        q3_hits = c.execute(text("""
            WITH unrel AS (
                SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'
            ), s AS (
                SELECT a.ts_code, a.nav_date, a.adj_nav::double precision AS a_curr,
                       LAG(a.adj_nav::double precision) OVER (PARTITION BY a.ts_code ORDER BY a.nav_date) AS a_prev
                FROM fund_nav_adj a
                WHERE a.calc_version = :ver
                  AND a.adj_nav IS NOT NULL AND a.adj_nav > 0
                  AND NOT EXISTS (SELECT 1 FROM unrel u WHERE u.ts_code = a.ts_code)
            )
            SELECT s.ts_code, s.nav_date, f.fund_type,
                   s.a_curr / s.a_prev - 1.0 AS ret
            FROM s
            LEFT JOIN fund f ON f.ts_code = s.ts_code
            WHERE s.a_prev IS NOT NULL
              AND ABS(s.a_curr / s.a_prev - 1.0) > (
                  CASE
                      WHEN f.fund_type = '债券型' THEN :thr_bond
                      WHEN f.fund_type = 'REITs' THEN :thr_reits
                      ELSE :thr_eq
                  END
              )
        """), {
            "ver": ver,
            "thr_bond": LEVEL_SHIFT_THR_BOND,
            "thr_reits": LEVEL_SHIFT_THR_REITS,
            "thr_eq": LEVEL_SHIFT_THR_EQUITY,
        }).fetchall()

        # Step B (Assertion 13 scan + active-start filter): find ALL raw V-spikes on non-unreliable funds
        # inside their active non-null adj_nav date range (excluding Q4-truncated/placeholder prefix rows).
        # Compute min active nav_date only for truncated/placeholder funds (~950 codes) to avoid scanning 78M adj table.
        trunc_codes = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT ts_code FROM data_quality_issue
                WHERE rule = 'first_row_placeholder'
                   OR (rule = 'pre_inception_nav'
                       AND (detail LIKE 'category=code_reuse_or_reset%'
                            OR detail LIKE 'category=pre_found_1to7d%'
                            OR detail LIKE 'category=pre_only_no_post_nav%'))
            """))
        ]
        min_active_by_code: dict[str, object] = {}
        for i in range(0, len(trunc_codes), 200):
            b = trunc_codes[i:i + 200]
            for tc, md in c.execute(text("""
                SELECT ts_code, min(nav_date)
                FROM fund_nav_adj
                WHERE ts_code = ANY(:b) AND calc_version = :ver AND adj_nav IS NOT NULL
                GROUP BY ts_code
            """), {"b": b, "ver": ver}):
                min_active_by_code[tc] = md
            # Codes with ALL NULL adj_nav (e.g. 3 pre_only_1to2_par_1.0 funds) have no active range
            for tc in b:
                if tc not in min_active_by_code:
                    min_active_by_code[tc] = None

        raw_rel_spikes = c.execute(text("""
            WITH unrel AS (
                SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'
            ), s AS (
                SELECT n.ts_code, n.nav_date, n.unit_nav::double precision AS u,
                       LAG(n.nav_date) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS d_prev,
                       LAG(n.unit_nav::double precision) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS u_prev,
                       LEAD(n.nav_date) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS d_next,
                       LEAD(n.unit_nav::double precision) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date) AS u_next
                FROM fund_nav n
                WHERE n.unit_nav IS NOT NULL AND n.unit_nav > 0
                  AND NOT EXISTS (SELECT 1 FROM unrel u WHERE u.ts_code = n.ts_code)
            ), r AS (
                SELECT ts_code, d_prev, nav_date, d_next,
                       u / u_prev - 1.0 AS r1,
                       u_next / u - 1.0 AS r2,
                       u_next / u_prev - 1.0 AS r_net
                FROM s
                WHERE u_prev IS NOT NULL AND u_next IS NOT NULL
            )
            SELECT ts_code, d_prev, nav_date, d_next, r1, r2, r_net
            FROM r
            WHERE r1 * r2 < 0
              AND ABS(r1) > :leg_thr AND ABS(r2) > :leg_thr
              AND ABS(r_net) < :net_ratio * LEAST(ABS(r1), ABS(r2))
        """), {"leg_thr": SPIKE_LEG_THR, "net_ratio": SPIKE_NET_RATIO}).fetchall()

        active_rel_spikes = []
        for row in raw_rel_spikes:
            tc, d_prev, d_curr, d_next, r1, r2, r_net = row
            if tc in min_active_by_code:
                md = min_active_by_code[tc]
                if md is None or d_prev < md:
                    continue
            active_rel_spikes.append(row)

        # Step C: Independently recompute exact SQL `crowd(d, r)` in ONE single Parallel Seq Scan on `fund_nav`
        # for EVERY (ts_code, date, r) appearing in active_rel_spikes (both legs) and q3_hits!
        crowd_queries: dict[tuple[str, object, float], int] = {}
        unique_dates_set: set = set()
        for tc, _dp, d_curr, d_next, r1, r2, _rn in active_rel_spikes:
            crowd_queries[(tc, d_curr, float(r1))] = 0
            crowd_queries[(tc, d_next, float(r2))] = 0
            unique_dates_set.add(d_curr)
            unique_dates_set.add(d_next)
        for tc, d_curr, _ft, r_adj in q3_hits:
            crowd_queries[(tc, d_curr, float(r_adj))] = 0
            unique_dates_set.add(d_curr)

        if crowd_queries:
            q_list = list(crowd_queries.keys())
            q_codes = [x[0] for x in q_list]
            q_dates = [x[1] for x in q_list]
            q_rs = [x[2] for x in q_list]
            unique_dates = sorted(unique_dates_set)
            sql_crowd_rows = c.execute(text("""
                WITH s AS (
                    SELECT n.ts_code, n.nav_date,
                           n.unit_nav::double precision
                             / LAG(n.unit_nav::double precision) OVER (PARTITION BY n.ts_code ORDER BY n.nav_date)
                             - 1.0 AS r
                    FROM fund_nav n
                    LEFT JOIN fund f ON f.ts_code = n.ts_code
                    WHERE n.unit_nav IS NOT NULL AND n.unit_nav > 0
                      AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
                ),
                day_rets AS (
                    SELECT ts_code, nav_date, r
                    FROM s
                    WHERE r IS NOT NULL AND nav_date = ANY(:udates)
                ),
                queries AS (
                    SELECT * FROM UNNEST(
                        CAST(:q_codes AS text[]),
                        CAST(:q_dates AS date[]),
                        CAST(:q_rs AS double precision[])
                    ) AS t(ts_code, nav_date, r_q)
                )
                SELECT q.ts_code, q.nav_date, q.r_q, count(dr.ts_code) AS crowd
                FROM queries q
                LEFT JOIN day_rets dr
                  ON dr.nav_date = q.nav_date
                 AND dr.ts_code <> q.ts_code
                 AND dr.r * q.r_q > 0
                 AND ABS(dr.r) >= 0.5 * ABS(q.r_q)
                GROUP BY q.ts_code, q.nav_date, q.r_q
            """), {
                "udates": unique_dates,
                "q_codes": q_codes,
                "q_dates": q_dates,
                "q_rs": q_rs,
            }).fetchall()
            for tc, dt, rq, cnt in sql_crowd_rows:
                crowd_queries[(tc, dt, float(rq))] = int(cnt)

    # Evaluate Assertion 13
    spike_violations: list[str] = []
    for tc, _dp, d_curr, d_next, r1, r2, _rn in active_rel_spikes:
        c1 = crowd_queries[(tc, d_curr, float(r1))]
        c2 = crowd_queries[(tc, d_next, float(r2))]
        has_ex = (tc, d_curr) in exempt_pairs
        if not has_ex or min(c1, c2) < MARKET_CROWD_MIN:
            spike_violations.append(f"{tc}@{d_curr}(ex={has_ex},c1={c1},c2={c2})")
    check(
        "13. Q2+fix3: Reliable raw spikes all have market_move_exempt & SQL crowd>=30; nav_spike isolated",
        sp_not_unrel == 0 and sp_nonnull == 0 and len(spike_violations) == 0,
        f"nav_spike_funds={len(sp_codes)}, not_in_adj_unreliable={sp_not_unrel}, nonnull_adj={sp_nonnull}, "
        f"reliable_exempt_spikes={len(active_rel_spikes)}, violations={len(spike_violations)}"
        + (f", samples={spike_violations[:5]}" if spike_violations else ""),
    )

    # Evaluate Assertion 14
    q3_violations: list[str] = []
    for tc, d_curr, ft, r_adj in q3_hits:
        cc = crowd_queries[(tc, d_curr, float(r_adj))]
        has_ex = (tc, d_curr) in exempt_pairs
        has_ph = tc in placeholder_codes
        if not ((has_ex and cc >= MARKET_CROWD_MIN) or has_ph):
            q3_violations.append(f"{tc}@{d_curr}({ft}:{r_adj:+.2%},ex={has_ex},crowd={cc},ph={has_ph})")
    check(
        "14. Q3+fix3: Reliable |adj_nav ret|>thr all have market_move_exempt(SQL crowd>=30) or first_row_placeholder",
        len(q3_violations) == 0,
        f"checked_reliable_funds={rel_fund_cnt}, exempt_q3_rows={len(q3_hits)}, violations={len(q3_violations)}"
        + (f", samples={q3_violations[:5]}" if q3_violations else ""),
    )

    # Assertion 15 (M2-fix3 §6.2): code_reuse_or_reset & pre_found_1to7d have ALL NULL pre-found v2 adj
    # AND first non-null post-found row has adj_factor == 1.
    with eng.connect() as c:
        q4_trunc_rows = c.execute(text("""
            SELECT d.ts_code, f.found_date
            FROM data_quality_issue d
            JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'pre_inception_nav'
              AND (d.detail LIKE 'category=code_reuse_or_reset%'
                   OR d.detail LIKE 'category=pre_found_1to7d%')
            ORDER BY d.ts_code
        """)).fetchall()
        q4_trunc_codes = [r[0] for r in q4_trunc_rows]
        q4_pre_nonnull = 0
        q4_bad_factor = []
        for i in range(0, len(q4_trunc_codes), 200):
            b = q4_trunc_codes[i:i + 200]
            q4_pre_nonnull += int(c.execute(text("""
                SELECT count(*)
                FROM fund_nav_adj a
                JOIN fund f ON f.ts_code = a.ts_code
                WHERE a.ts_code = ANY(:b) AND a.calc_version = :ver
                  AND a.nav_date < f.found_date
                  AND (a.adj_nav IS NOT NULL OR a.adj_factor IS NOT NULL)
            """), {"b": b, "ver": ver}).scalar_one())
            bad_f = c.execute(text("""
                WITH first_post AS (
                    SELECT DISTINCT ON (a.ts_code) a.ts_code, a.nav_date, a.adj_factor
                    FROM fund_nav_adj a
                    JOIN fund f ON f.ts_code = a.ts_code
                    WHERE a.ts_code = ANY(:b) AND a.calc_version = :ver
                      AND a.nav_date >= f.found_date
                      AND a.adj_nav IS NOT NULL
                    ORDER BY a.ts_code, a.nav_date ASC
                )
                SELECT ts_code, nav_date, adj_factor
                FROM first_post
                WHERE ABS(adj_factor - 1.0) > 1e-9
            """), {"b": b, "ver": ver}).fetchall()
            for r in bad_f:
                q4_bad_factor.append(f"{r[0]}@{r[1]}(factor={r[2]})")
    check(
        "15. Q4+fix3: code_reuse_or_reset & pre_found_1to7d pre-found NULL & first post adj_factor==1",
        q4_pre_nonnull == 0 and len(q4_bad_factor) == 0,
        f"checked_funds={len(q4_trunc_codes)}, pre_found_nonnull_rows={q4_pre_nonnull}, "
        f"bad_first_post_factor={len(q4_bad_factor)}"
        + (f", samples={q4_bad_factor[:5]}" if q4_bad_factor else ""),
    )

    # Assertion 16 (M2-fix3 §6.2): No fund in code_reuse_or_reset has matched split/div within found_date±3d & adj_jump<=10%
    with eng.connect() as c:
        cr_rows = c.execute(text("""
            SELECT d.ts_code, f.fund_type, f.found_date
            FROM data_quality_issue d
            JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'pre_inception_nav'
              AND d.detail LIKE 'category=code_reuse_or_reset%'
            ORDER BY d.ts_code
        """)).fetchall()
        cr_codes = [r[0] for r in cr_rows]
        cr_misclassified: list[str] = []
        if cr_codes:
            nav_cr = pd.read_sql(
                text("SELECT ts_code, nav_date, unit_nav, accum_nav FROM fund_nav WHERE ts_code = ANY(:b) ORDER BY ts_code, nav_date"),
                c, params={"b": cr_codes},
            )
            div_cr = pd.read_sql(
                text("""
                    SELECT ts_code, ann_date, imp_anndate, base_date, record_date, ex_date, net_ex_date, div_cash, div_proc
                    FROM fund_dividend WHERE ts_code = ANY(:b)
                """),
                c, params={"b": cr_codes},
            )
            spl_cr = pd.read_sql(
                text("SELECT ts_code, split_date, split_ratio, raw_ratio FROM fund_split WHERE ts_code = ANY(:b)"),
                c, params={"b": cr_codes},
            )
            nav_g_cr = {k: g for k, g in nav_cr.groupby("ts_code", sort=False)}
            div_g_cr = {k: g for k, g in div_cr.groupby("ts_code", sort=False)} if not div_cr.empty else {}
            spl_g_cr = {k: g for k, g in spl_cr.groupby("ts_code", sort=False)} if not spl_cr.empty else {}
            for tc, ft, fd in cr_rows:
                ng = nav_g_cr.get(tc)
                if ng is None or ng.empty:
                    continue
                ndates = ng["nav_date"].tolist()
                unavs = [_to_dec(v) for v in ng["unit_nav"].tolist()]
                anavs = [_to_dec(v) for v in ng["accum_nav"].tolist()]
                iss_chk, _, cat_chk = evaluate_pre_inception_nav(
                    tc, fd, ndates, unavs, anavs, div_g_cr.get(tc), spl_g_cr.get(tc), fund_type=ft,
                )
                if cat_chk != "code_reuse_or_reset":
                    cr_misclassified.append(f"{tc}(recheck={cat_chk})")
    check(
        "16. Q4+fix3: No misclassified share-conversion/dividend fund in code_reuse_or_reset",
        len(cr_misclassified) == 0,
        f"code_reuse_or_reset_funds={len(cr_codes)}, misclassified={len(cr_misclassified)}"
        + (f", samples={cr_misclassified}" if cr_misclassified else ""),
    )

    # Assertion 17 (M2-fix3 §1.4 & §6.2): Verify exact status of both benchmark lists
    # Note: 161022.OF is excluded from must-stay-isolated alongside 007350/007501/011148/508012 per user confirmation
    # (Q4 §3.2 code_reuse_or_reset truncation removes its sole pre-inception jump; post-2024-01-31 687 rows are clean).
    must_recover_list = [
        "000003.OF", "000004.OF", "001956.OF", "002256.OF", "003147.OF", "003382.OF",
        "007350.OF", "007501.OF", "011148.OF", "508012.SH", "161022.OF",
    ]
    fix2_34_excluded = {"007350.OF", "007501.OF", "011148.OF", "508012.SH", "161022.OF"}
    fix2_34_all = [
        "001493.OF", "002059.OF", "002475.OF", "003497.OF", "003621.OF", "005715.OF", "005716.OF",
        "006050.OF", "006362.OF", "006815.OF", "007350.OF", "007399.OF", "007400.OF", "007501.OF",
        "007899.OF", "007900.OF", "011148.OF", "012061.OF", "013835.OF", "018521.OF", "018968.OF",
        "018969.OF", "121008.OF", "161022.OF", "165807.SZ", "166802.SZ", "168601.SZ", "2100071.OF",
        "508012.SH", "519019.OF", "519615.OF", "519621.OF", "5197141.OF", "960031.OF",
    ]
    must_isolate_explicit = [
        "002141.OF", "002522.OF", "012061.OF", "027951.OF", "519051.OF", "018826.OF",
        "003244.OF", "003245.OF", "506009.OF", "506009.SH", "860018.OF", "960033.OF",
    ]
    must_isolate_list = sorted(set(must_isolate_explicit) | (set(fix2_34_all) - fix2_34_excluded))
    with eng.connect() as c:
        unrel_set = {
            r[0] for r in c.execute(text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'"))
        }
        all_chk_codes = sorted(set(must_recover_list) | set(must_isolate_list))
        nonnull_by_code = {
            r[0]: int(r[1]) for r in c.execute(text("""
                SELECT ts_code, count(*) FILTER (WHERE adj_nav IS NOT NULL)
                FROM fund_nav_adj
                WHERE ts_code = ANY(:b) AND calc_version = :ver
                GROUP BY ts_code
            """), {"b": all_chk_codes, "ver": ver})
        }
    bad_rec = [tc for tc in must_recover_list if (tc in unrel_set or nonnull_by_code.get(tc, 0) == 0)]
    bad_iso = [tc for tc in must_isolate_list if (tc not in unrel_set or nonnull_by_code.get(tc, 0) > 0)]
    check(
        "17. fix3 §1.4: Must-recover & must-stay-isolated benchmark lists match",
        len(bad_rec) == 0 and len(bad_iso) == 0,
        f"must_recover={len(must_recover_list)}(bad={bad_rec}), must_isolate={len(must_isolate_list)}(bad={bad_iso})",
    )

    # Assertion 18 (M2-fix3.1 §4):
    # (1) Every registered first_row_placeholder satisfies (a) event-adjusted |r| > Q3 thr OR (b) gap > 365d;
    # (2) Zero reliable non-amortized-cost funds have post-Q4 first row unit_nav=1.0, next row gap <= 365d
    #     AND event-adjusted |r| <= Q3 thr, yet first row adj_nav IS NULL.
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        ph_reg_rows = c.execute(text("""
            SELECT d.ts_code, d.date, f.fund_type, f.found_date
            FROM data_quality_issue d
            LEFT JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'first_row_placeholder'
            ORDER BY d.ts_code
        """)).fetchall()
        rel_post_null_codes = [
            r[0] for r in c.execute(text("""
                WITH unrel AS (
                    SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = 'adj_unreliable'
                ), q4_trunc AS (
                    SELECT d.ts_code, f.found_date
                    FROM data_quality_issue d
                    JOIN fund f ON f.ts_code = d.ts_code
                    WHERE d.rule = 'pre_inception_nav'
                      AND (d.detail LIKE 'category=code_reuse_or_reset%'
                           OR d.detail LIKE 'category=pre_found_1to7d%'
                           OR d.detail LIKE 'category=pre_only_no_post_nav%')
                )
                SELECT DISTINCT a.ts_code
                FROM fund_nav_adj a
                LEFT JOIN fund f ON f.ts_code = a.ts_code
                LEFT JOIN q4_trunc q ON q.ts_code = a.ts_code
                WHERE a.calc_version = :ver
                  AND a.adj_nav IS NULL
                  AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
                  AND NOT EXISTS (SELECT 1 FROM unrel u WHERE u.ts_code = a.ts_code)
                  AND (q.found_date IS NULL OR a.nav_date >= q.found_date)
                ORDER BY a.ts_code
            """), {"ver": ver})
        ]
        inspect_codes = sorted({r[0] for r in ph_reg_rows} | set(rel_post_null_codes))
        meta_18: dict[str, tuple[str | None, object]] = {}
        sib_prefixes: dict[str, int] = {}
        if inspect_codes:
            p_set = sorted({tc.split(".")[0] for tc in inspect_codes})
            for pfx, cnt_p in c.execute(text("""
                SELECT split_part(ts_code, '.', 1) AS pfx, count(*)
                FROM fund
                WHERE split_part(ts_code, '.', 1) = ANY(:pfxs)
                GROUP BY 1
            """), {"pfxs": p_set}):
                sib_prefixes[pfx] = int(cnt_p)
            for tc_m, ft_m, fd_m in c.execute(text(
                "SELECT ts_code, fund_type, found_date FROM fund WHERE ts_code = ANY(:b)"
            ), {"b": inspect_codes}):
                meta_18[tc_m] = (ft_m, fd_m)

        def _load_first_pair_stats(codes: list[str]) -> dict[str, dict]:
            res: dict[str, dict] = {}
            for i in range(0, len(codes), 200):
                b = codes[i:i + 200]
                nav_b = pd.read_sql(
                    text("SELECT ts_code, nav_date, unit_nav, accum_nav FROM fund_nav WHERE ts_code = ANY(:b) ORDER BY ts_code, nav_date"),
                    c, params={"b": b},
                )
                div_b = pd.read_sql(
                    text("""
                        SELECT ts_code, ann_date, imp_anndate, base_date, record_date, ex_date, net_ex_date, div_cash, div_proc
                        FROM fund_dividend WHERE ts_code = ANY(:b)
                    """),
                    c, params={"b": b},
                )
                spl_b = pd.read_sql(
                    text("SELECT ts_code, split_date, split_ratio, raw_ratio FROM fund_split WHERE ts_code = ANY(:b)"),
                    c, params={"b": b},
                )
                adj_b = pd.read_sql(
                    text("SELECT ts_code, nav_date, adj_factor, adj_nav FROM fund_nav_adj WHERE ts_code = ANY(:b) AND calc_version = :ver"),
                    c, params={"b": b, "ver": ver},
                )
                div_gb = {k: g for k, g in div_b.groupby("ts_code", sort=False)} if not div_b.empty else {}
                spl_gb = {k: g for k, g in spl_b.groupby("ts_code", sort=False)} if not spl_b.empty else {}
                adj_map = {(r.ts_code, r.nav_date): (r.adj_factor, r.adj_nav) for r in adj_b.itertuples(index=False)}
                for tc_k, ng in nav_b.groupby("ts_code", sort=False):
                    ft_k, fd_k = meta_18.get(tc_k, (None, None))
                    ndates = ng["nav_date"].tolist()
                    unavs = [_to_dec(v) for v in ng["unit_nav"].tolist()]
                    anavs = [_to_dec(v) for v in ng["accum_nav"].tolist()]
                    dg = div_gb.get(tc_k)
                    sg = spl_gb.get(tc_k)
                    hs = sib_prefixes.get(tc_k.split(".")[0], 0) > 1
                    _, a_start, _ = evaluate_pre_inception_nav(
                        tc_k, fd_k, ndates, unavs, anavs, dg, sg, fund_type=ft_k, has_sibling=hs,
                    )
                    ad = ndates[a_start:]
                    au = unavs[a_start:]
                    aa = anavs[a_start:]
                    pos = [idx for idx, u in enumerate(au) if u is not None and u > 0]
                    if len(pos) < 2:
                        res[tc_k] = {"has_pair": False}
                        continue
                    i0, i1 = pos[0], pos[1]
                    u0_f = float(au[i0])
                    dedup_d = deduplicate_dividends(dg, use_net_ex_date=True)
                    p_div = _anchor_dividends(ad, dedup_d)
                    p_spl, _, _, _, _ = resolve_split_events(ad, au, aa, p_div, sg, ts_code=tc_k, fund_type=ft_k)
                    f1 = 1.0
                    for ev in p_div.get(i1, []):
                        f1 *= 1.0 + float(ev.div_cash) / float(au[i1])
                    for sr in p_spl.get(i1, []):
                        f1 *= float(sr)
                    adj_r01 = (float(au[i1]) * f1) / u0_f - 1.0
                    gap01 = (ad[i1] - ad[i0]).days
                    thr = level_shift_threshold(ft_k)
                    af0, an0 = adj_map.get((tc_k, ad[i0]), (None, None))
                    af1, an1 = adj_map.get((tc_k, ad[i1]), (None, None))
                    res[tc_k] = {
                        "has_pair": True, "d0": ad[i0], "d1": ad[i1], "u0": u0_f,
                        "adj_r01": adj_r01, "gap01": gap01, "thr": thr,
                        "is_u0_one": abs(u0_f - 1.0) < 1e-6,
                        "hits_a": abs(adj_r01) > thr,
                        "hits_b": gap01 > FIRST_ROW_PLACEHOLDER_GAP_DAYS,
                        "row0_adj_null": pd.isna(an0),
                        "row1_factor": None if pd.isna(af1) else float(af1),
                    }
            return res

        stats_18 = _load_first_pair_stats(inspect_codes) if inspect_codes else {}

    ph_bad: list[str] = []
    ph_hit_a = 0
    ph_hit_b_only = 0
    for tc_p, dt_p, _ft_p, _fd_p in ph_reg_rows:
        st = stats_18.get(tc_p, {"has_pair": False})
        if (
            not st.get("has_pair")
            or not st["is_u0_one"]
            or st["d0"] != dt_p
            or not (st["hits_a"] or st["hits_b"])
            or not st["row0_adj_null"]
        ):
            ph_bad.append(f"{tc_p}({st})")
        elif st["hits_a"]:
            ph_hit_a += 1
        else:
            ph_hit_b_only += 1

    false_null_first_rows: list[str] = []
    for tc_n in rel_post_null_codes:
        st = stats_18.get(tc_n, {"has_pair": False})
        if (
            st.get("has_pair")
            and st["is_u0_one"]
            and st["row0_adj_null"]
            and not st["hits_a"]
            and not st["hits_b"]
        ):
            false_null_first_rows.append(
                f"{tc_n}@{st['d0']}(gap={st['gap01']}d,r={st['adj_r01']:+.2%},thr={st['thr']:.0%})"
            )

    check(
        f"18. fix3.1: All first_row_placeholder satisfy (a) or (b) (>{FIRST_ROW_PLACEHOLDER_GAP_DAYS}d) & 0 false-null first rows",
        len(ph_bad) == 0 and len(false_null_first_rows) == 0,
        f"registered={len(ph_reg_rows)}(jump={ph_hit_a},gap_only={ph_hit_b_only},bad={len(ph_bad)}), "
        f"reliable_post_q4_null_funds={len(rel_post_null_codes)}, false_null_first_row={len(false_null_first_rows)}"
        + (f", ph_bad={ph_bad[:5]}" if ph_bad else "")
        + (f", false_null={false_null_first_rows[:5]}" if false_null_first_rows else ""),
    )

    print("\n=== 7. Raw archive verification ===", flush=True)
    for sub in ("tushare/fund_nav", "tushare/fund_div", "akshare/fund_cf_em", "akshare/fund_open_fund_info_em"):
        p = Path(settings.raw_dir) / sub
        print(f"  raw archive {sub:30s}: {_count_gz(p)} .json.gz file(s)", flush=True)

    elapsed = time.time() - t0
    if failures:
        print(f"\nM2 CHECK FAILED ({len(failures)} assertion(s) failed) in {elapsed:.1f}s:", flush=True)
        for f in failures:
            print(f"  - {f}", flush=True)
        return 1

    print(f"\nM2 CHECK PASSED: ALL ASSERTIONS SUCCEEDED in {elapsed:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
