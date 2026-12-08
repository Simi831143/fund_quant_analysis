"""Repeatable Milestone 3 acceptance verification script (strict PASS/FAIL assertions).

Exits with code 0 ONLY if all acceptance assertions pass; returns non-zero otherwise.
Strictly read-only against PostgreSQL (no API calls, no mutations).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from fund_quant.config import settings
from fund_quant.db import get_engine

M3_TUSHARE_TASKS = (
    "raw_m3_fund_share",
    "m3_fund_share_batch",
    "m3_fund_portfolio_batch",
    "m3_ingest_portfolio_raw",
)

M3_AK_TASKS = (
    "m3_ak_scale_change_market",
    "m3_ak_hold_structure_market",
    "m3_ak_cninfo_asset_market",
    "m3_ak_cninfo_industry_market",
    "m3_ak_null_status_em",
    "m3_ak_stock_110011",
    "m3_ak_stock_bench5",
    "m3_ak_fee_null_op",
    "m3_ak_fee_top200_full",
    "m3_ak_bond_top200",
    "m3_ak_industry_top200",
    "m3_ak_asset_top200",
)

BENCHMARK_STOCK_FUNDS = ["000001.OF", "161725.SZ", "510300.SH", "510050.SH", "040001.OF"]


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
    eng = get_engine()
    failures: list[str] = []

    def check(name: str, passed: bool, detail: str) -> None:
        tag = "PASS" if passed else "FAIL"
        print(f"  [{tag}] {name}: {detail}", flush=True)
        if not passed:
            failures.append(f"{name}: {detail}")

    print("=== 1. M3 table row counts ===", flush=True)
    m3_tables = [
        "fund_share_scale",
        "fund_stock_holding",
        "fund_bond_holding",
        "fund_industry_allocation",
        "fund_asset_allocation",
        "fund_holder_structure",
        "fund_fee_schedule",
        "fund_history",
        "fund_code_lineage",
        "fund_meta_supplement",
    ]
    counts: dict[str, int] = {}
    with eng.connect() as c:
        for tbl in m3_tables:
            n = int(c.execute(text(f"SELECT count(*) FROM {tbl}")).scalar_one())
            counts[tbl] = n
            print(f"  {tbl:28s}: {n:>12,}", flush=True)

        print("\n=== 2. M3 collect_task summary ===", flush=True)
        ct_rows = c.execute(text("""
            SELECT task, status, count(*) AS key_cnt, COALESCE(sum(rows), 0) AS total_rows
            FROM collect_task
            WHERE task LIKE 'm3_%' OR task LIKE 'raw_m3_%'
            GROUP BY task, status
            ORDER BY task, status
        """)).fetchall()
        ct_df = pd.DataFrame(ct_rows, columns=["task", "status", "key_cnt", "total_rows"])
        print(ct_df.to_string(index=False), flush=True)

        print("\n=== 3. Tushare vs AkShare top-5 stock holding cross-check (sample 2025/2026) ===", flush=True)
        xchk_ok = 0
        xchk_checked = 0
        for tc in BENCHMARK_STOCK_FUNDS:
            # Find latest overlapping end_date where both tushare and akshare exist
            ov = c.execute(text("""
                SELECT t.end_date
                FROM (SELECT DISTINCT end_date FROM fund_stock_holding WHERE ts_code=:tc AND source='tushare') t
                JOIN (SELECT DISTINCT end_date FROM fund_stock_holding WHERE ts_code=:tc AND source='akshare') a
                  ON a.end_date = t.end_date
                ORDER BY t.end_date DESC LIMIT 1
            """), {"tc": tc}).fetchone()
            if not ov:
                print(f"  {tc}: no overlapping end_date between tushare and akshare", flush=True)
                continue
            ed = ov[0]
            ts_top5 = [
                (str(r[0]).split(".")[0], float(r[1]) if r[1] is not None else None)
                for r in c.execute(text("""
                    SELECT symbol, stk_mkv_ratio
                    FROM fund_stock_holding
                    WHERE ts_code=:tc AND end_date=:ed AND source='tushare'
                      AND ann_date = (
                          SELECT min(ann_date) FROM fund_stock_holding
                          WHERE ts_code=:tc AND end_date=:ed AND source='tushare'
                      )
                    ORDER BY rank ASC LIMIT 5
                """), {"tc": tc, "ed": ed})
            ]
            ak_top5 = [
                (str(r[0]).split(".")[0], float(r[1]) if r[1] is not None else None)
                for r in c.execute(text("""
                    SELECT symbol, stk_mkv_ratio
                    FROM fund_stock_holding
                    WHERE ts_code=:tc AND end_date=:ed AND source='akshare'
                    ORDER BY rank ASC LIMIT 5
                """), {"tc": tc, "ed": ed})
            ]
            ts_syms = {x[0] for x in ts_top5}
            ak_syms = {x[0] for x in ak_top5}
            overlap = len(ts_syms & ak_syms)
            xchk_checked += 1
            if overlap >= 4:
                xchk_ok += 1
            print(f"  {tc} @ {ed}: top5 overlap={overlap}/5 | ts={ts_top5[:3]} | ak={ak_top5[:3]}", flush=True)

        print("\n=== 4. Strict M3 acceptance assertions ===", flush=True)

        # 1. Core M1/M2 immutability invariants
        m2_nav = c.execute(text(
            "SELECT count(*), sum(unit_nav)::text, sum(accum_nav)::text FROM fund_nav"
        )).fetchone()
        m2_adj = c.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE adj_nav IS NOT NULL), sum(adj_nav)::text
            FROM fund_nav_adj WHERE calc_version = 'v2'
        """)).fetchone()
        nav_ok = (
            int(m2_nav[0]) == 38961474
            and m2_nav[1] == "54895406.961828"
            and m2_nav[2] == "49710064.696508"
        )
        adj_ok = (
            int(m2_adj[0]) == 38961474
            and int(m2_adj[1]) == 34624308
            and m2_adj[2] == "49623666.465027"
        )
        check(
            "1. M2 raw fund_nav & fund_nav_adj(v2) invariants untouched",
            nav_ok and adj_ok,
            f"fund_nav={m2_nav[0]}, v2={m2_adj[0]}(nonnull={m2_adj[1]}, sum={m2_adj[2]})",
        )

        # 2. All 10 M3 tables non-empty
        empty_tbls = [t for t, n in counts.items() if n == 0]
        check(
            "2. All 10 M3 tables populated",
            len(empty_tbls) == 0,
            f"populated={len(m3_tables) - len(empty_tbls)}/{len(m3_tables)}, empty={empty_tbls}",
        )

        # 3. Tushare M3 collect_task zero failures (note: legacy raw_m3_fund_portfolio 34 oversized periods superseded by m3_fund_portfolio_batch)
        ts_failed = int(c.execute(text("""
            SELECT count(*) FROM collect_task
            WHERE task = ANY(:ts) AND status = 'failed'
        """), {"ts": list(M3_TUSHARE_TASKS)}).scalar_one())
        sh_raw_ok = int(c.execute(text(
            "SELECT count(*) FROM collect_task WHERE task='raw_m3_fund_share' AND status='ok'"
        )).scalar_one())
        sh_bat_ok = int(c.execute(text(
            "SELECT count(*) FROM collect_task WHERE task='m3_fund_share_batch' AND status='ok'"
        )).scalar_one())
        pf_bat_ok = int(c.execute(text(
            "SELECT count(*) FROM collect_task WHERE task='m3_fund_portfolio_batch' AND status='ok'"
        )).scalar_one())
        check(
            "3. M3 Tushare tasks 0 failures & complete coverage",
            ts_failed == 0 and sh_raw_ok == 30322 and sh_bat_ok == 164 and pf_bat_ok == 3263,
            f"failed={ts_failed}, raw_share_ok={sh_raw_ok}, share_batch_ok={sh_bat_ok}, pf_batch_ok={pf_bat_ok}",
        )

        # 4. Delisted funds preserved in fund_share_scale & fund_stock_holding (anti-survivorship bias §0.8)
        delist_sh = int(c.execute(text("""
            SELECT count(DISTINCT s.ts_code)
            FROM fund_share_scale s JOIN fund f ON f.ts_code = s.ts_code
            WHERE f.status = 'D' AND s.source = 'tushare'
        """)).scalar_one())
        delist_pf = int(c.execute(text("""
            SELECT count(DISTINCT h.ts_code)
            FROM fund_stock_holding h JOIN fund f ON f.ts_code = h.ts_code
            WHERE f.status = 'D' AND h.source = 'tushare'
        """)).scalar_one())
        check(
            "4. Delisted funds retained (survivorship-bias free, §0.8)",
            delist_sh > 4000 and delist_pf > 1500,
            f"delisted_with_share_scale={delist_sh}, delisted_with_stock_holding={delist_pf}",
        )

        # 5. PIT check: fund_stock_holding retains multi-ann_date rows for same (ts_code, end_date)
        multi_ann = int(c.execute(text("""
            SELECT count(*) FROM (
                SELECT ts_code, end_date
                FROM fund_stock_holding
                WHERE source = 'tushare' AND end_date IN ('2024-06-30', '2024-12-31', '2025-06-30')
                GROUP BY ts_code, end_date
                HAVING count(DISTINCT ann_date) > 1
            ) t
        """)).scalar_one())
        ts_null_ann = int(c.execute(text(
            "SELECT count(*) FROM fund_stock_holding WHERE source='tushare' AND ann_date IS NULL"
        )).scalar_one())
        check(
            "5. PIT: fund_stock_holding(tushare) has 0 null ann_date & retains quarterly+semi/annual multi-ann_date",
            ts_null_ann == 0 and multi_ann > 1000,
            f"tushare_null_ann_date={ts_null_ann}, multi_ann_date_fund_periods_sample={multi_ann}",
        )

        # 6. AkShare periodic tables: every null ann_date row has ann_date_est & ann_date_is_est=true
        ak_pit_bad = {}
        for tbl in (
            "fund_bond_holding",
            "fund_industry_allocation",
            "fund_asset_allocation",
            "fund_holder_structure",
        ):
            bad = int(c.execute(text(f"""
                SELECT count(*) FROM {tbl}
                WHERE ann_date IS NULL AND (ann_date_est IS NULL OR ann_date_is_est IS NOT TRUE)
            """)).scalar_one())
            ak_pit_bad[tbl] = bad
        check(
            "6. PIT: All AkShare periodic rows without ann_date have ann_date_est & ann_date_is_est=true",
            all(v == 0 for v in ak_pit_bad.values()),
            f"missing_est_by_table={ak_pit_bad}",
        )

        # 7. fund_stock_holding rank & is_top10 completeness + consistency (check NULLs & top10 flag + sample contiguity)
        null_rk = int(c.execute(text(
            "SELECT count(*) FROM fund_stock_holding WHERE rank IS NULL OR is_top10 IS NULL"
        )).scalar_one())
        bad_t10 = int(c.execute(text(
            "SELECT count(*) FROM fund_stock_holding WHERE is_top10 <> (rank <= 10)"
        )).scalar_one())
        bad_contig = int(c.execute(text("""
            SELECT count(*) FROM (
                SELECT ts_code, end_date, ann_date, source
                FROM fund_stock_holding
                WHERE end_date IN ('2025-09-30', '2026-06-30', '2026-09-30')
                GROUP BY ts_code, end_date, ann_date, source
                HAVING min(rank) <> 1 OR max(rank) <> count(*) OR count(DISTINCT rank) <> count(*)
            ) t
        """)).scalar_one())
        check(
            "7. fund_stock_holding rank & is_top10 complete & contiguous",
            null_rk == 0 and bad_t10 == 0 and bad_contig == 0,
            f"null_rank_or_top10={null_rk}, mismatched_is_top10={bad_t10}, non_contiguous_sample_groups={bad_contig}",
        )

        # 8. Unique key duplicate check across M3 tables (defense-in-depth with NULLS NOT DISTINCT)
        dups = {}
        dup_sqls = {
            "share_scale": "SELECT count(*) FROM (SELECT 1 FROM fund_share_scale GROUP BY ts_code, end_date, source HAVING count(*)>1) t",
            "bond_hold": "SELECT count(*) FROM (SELECT 1 FROM fund_bond_holding GROUP BY ts_code, end_date, ann_date, bond_code, source HAVING count(*)>1) t",
            "ind_alloc": "SELECT count(*) FROM (SELECT 1 FROM fund_industry_allocation GROUP BY ts_code, end_date, ann_date, industry, source HAVING count(*)>1) t",
            "asset_alloc": "SELECT count(*) FROM (SELECT 1 FROM fund_asset_allocation GROUP BY ts_code, end_date, ann_date, asset_type, source HAVING count(*)>1) t",
            "holder_struct": "SELECT count(*) FROM (SELECT 1 FROM fund_holder_structure GROUP BY ts_code, end_date, ann_date, source HAVING count(*)>1) t",
            "fee_sched": "SELECT count(*) FROM (SELECT 1 FROM fund_fee_schedule GROUP BY ts_code, fee_type, cond_raw, source HAVING count(*)>1) t",
            "history_cur": "SELECT count(*) FROM (SELECT 1 FROM fund_history WHERE is_current GROUP BY ts_code HAVING count(*)>1) t",
            "lineage": "SELECT count(*) FROM (SELECT 1 FROM fund_code_lineage GROUP BY old_code, new_code, relation_type HAVING count(*)>1) t",
        }
        for k, sql in dup_sqls.items():
            dups[k] = int(c.execute(text(sql)).scalar_one())
        check(
            "8. Unique key duplicates == 0 across M3 tables",
            all(v == 0 for v in dups.values()),
            f"dups={dups}",
        )

        # 9. fund_history SCD2: 1 active current row per fund in `fund` table
        f_cnt = int(c.execute(text("SELECT count(*) FROM fund")).scalar_one())
        fh_cur = int(c.execute(text("SELECT count(*) FROM fund_history WHERE is_current = true")).scalar_one())
        fh_bad_vt = int(c.execute(text(
            "SELECT count(*) FROM fund_history WHERE (is_current AND valid_to IS NOT NULL) OR (NOT is_current AND valid_to IS NULL)"
        )).scalar_one())
        check(
            "9. fund_history SCD2: 1:1 active version with fund table & valid_to invariant",
            f_cnt == fh_cur and fh_bad_vt == 0,
            f"fund={f_cnt}, fund_history_current={fh_cur}, bad_valid_to={fh_bad_vt}",
        )

        # 10. main_code (§6.5): every non-null main_code exists in fund & points to itself (idempotent canonical root)
        mc_assigned = int(c.execute(text("SELECT count(*) FROM fund WHERE main_code IS NOT NULL")).scalar_one())
        mc_null = int(c.execute(text("SELECT count(*) FROM fund WHERE main_code IS NULL")).scalar_one())
        mc_bad_ref = int(c.execute(text("""
            SELECT count(*) FROM fund f
            WHERE f.main_code IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM fund m WHERE m.ts_code = f.main_code AND m.main_code = m.ts_code)
        """)).scalar_one())
        check(
            "10. fund.main_code (§6.5) deterministic canonical roots valid",
            mc_assigned > 30000 and mc_bad_ref == 0,
            f"assigned={mc_assigned}, unresolved_null={mc_null}, bad_root_ref={mc_bad_ref}",
        )

        # 11. fund_manager.person_key (§6.4): populated & explicitly marked inferred
        pk_tot = int(c.execute(text("SELECT count(*) FROM fund_manager")).scalar_one())
        pk_ok = int(c.execute(text(
            "SELECT count(*) FROM fund_manager WHERE person_key IS NOT NULL AND person_key_inferred = true"
        )).scalar_one())
        pk_uniq = int(c.execute(text("SELECT count(DISTINCT person_key) FROM fund_manager")).scalar_one())
        check(
            "11. fund_manager.person_key (§6.4) populated & flagged inferred=true",
            pk_ok == pk_tot,
            f"assigned_inferred={pk_ok}/{pk_tot}, distinct_person_keys={pk_uniq}",
        )

        # 12. fund_code_lineage covers all 61 orphan NAV codes
        orph_tot = int(c.execute(text(
            "SELECT count(DISTINCT ts_code) FROM data_quality_issue WHERE rule='nav_code_not_in_fund'"
        )).scalar_one())
        orph_cov = int(c.execute(text("""
            SELECT count(DISTINCT d.ts_code) FROM data_quality_issue d
            WHERE d.rule='nav_code_not_in_fund'
              AND EXISTS (SELECT 1 FROM fund_code_lineage l WHERE l.old_code = d.ts_code)
        """)).scalar_one())
        check(
            "12. fund_code_lineage covers all 61 M2 orphan NAV codes",
            orph_tot == 61 and orph_cov == 61,
            f"covered={orph_cov}/{orph_tot}, total_lineage_rows={counts['fund_code_lineage']}",
        )

        # 13. HANDOFF §6.4 data gaps handled: 644 status-NULL no-NAV flagged; 54 with-NAV supplemented; 61 no-mgr checked
        susp_inv = int(c.execute(text(
            "SELECT count(DISTINCT ts_code) FROM data_quality_issue WHERE rule='suspected_invalid_code'"
        )).scalar_one())
        supp_em = int(c.execute(text(
            "SELECT count(*) FROM fund_meta_supplement WHERE source='akshare_em'"
        )).scalar_one())
        mgr_chk = int(c.execute(text("""
            SELECT count(DISTINCT ts_code) FROM data_quality_issue
            WHERE rule IN ('missing_manager_found_in_akshare', 'missing_manager_both_sources')
        """)).scalar_one())
        check(
            "13. HANDOFF §6.4/§4 gap checks (644 invalid flags, 54 null-status meta, 61 missing managers)",
            susp_inv == 644 and supp_em >= 50 and mgr_chk == 61,
            f"suspected_invalid={susp_inv}, akshare_em_supplemented={supp_em}/54, missing_mgr_checked={mgr_chk}/61",
        )

        # 14. Tushare vs AkShare stock-holding cross-check + 110011.OF gap supplement
        rows_110011_ak = int(c.execute(text(
            "SELECT count(*) FROM fund_stock_holding WHERE ts_code='110011.OF' AND source='akshare'"
        )).scalar_one())
        check(
            "14. Stock holding cross-check (Tushare vs AkShare top-5 >= 4/5) & 110011.OF gap filled",
            xchk_checked >= 4 and xchk_ok == xchk_checked and rows_110011_ak > 100,
            f"benchmark_match={xchk_ok}/{xchk_checked}, 110011.OF_akshare_rows={rows_110011_ak}",
        )

        # 15. Operating fee gap-fill & dual-source retention check
        ts_fee_cnt = int(c.execute(text("SELECT count(*) FROM fund_fee_schedule WHERE source='tushare'")).scalar_one())
        ak_fee_cnt = int(c.execute(text("SELECT count(*) FROM fund_fee_schedule WHERE source='akshare'")).scalar_one())
        filled_null_mfee = int(c.execute(text("""
            SELECT count(DISTINCT f.ts_code)
            FROM fund f
            JOIN fund_fee_schedule a ON a.ts_code = f.ts_code AND a.fee_type = '管理费' AND a.source = 'akshare'
            WHERE f.m_fee IS NULL AND a.rate IS NOT NULL
        """)).scalar_one())
        fee_conf = int(c.execute(text(
            "SELECT count(*) FROM data_quality_issue WHERE rule='fee_conflict'"
        )).scalar_one())
        check(
            "15. fund_fee_schedule dual-source (Tushare + AkShare) & null m_fee fill",
            ts_fee_cnt == 54675 and ak_fee_cnt > 1000 and filled_null_mfee > 500,
            f"tushare_rows={ts_fee_cnt}, akshare_rows={ak_fee_cnt}, filled_null_mfee_funds={filled_null_mfee}, fee_conflicts={fee_conf}",
        )

        # 16. Alembic schema sync check (`alembic check` returns 0)
        alembic_exe = Path(sys.executable).parent / ("alembic.exe" if os.name == "nt" else "alembic")
        proc = subprocess.run([str(alembic_exe), "check"], capture_output=True, text=True)
        check(
            "16. Alembic ORM <-> DB schema zero drift (`alembic check`)",
            proc.returncode == 0,
            f"returncode={proc.returncode}" + ("" if proc.returncode == 0 else f" err={proc.stderr.strip()[:120]}"),
        )

        # 17. M3 audit quality guards (prose fee rate, mixed cond_unit, cross-gender person_key, PIT inversion)
        bad_fee_rate = int(c.execute(text("""
            SELECT count(*) FROM fund_fee_schedule
            WHERE rate IS NOT NULL AND (rate < 0 OR rate > 5 OR length(COALESCE(raw_rate, '')) > 32)
        """)).scalar_one())
        bad_fee_cond = int(c.execute(text("""
            SELECT count(*) FROM fund_fee_schedule
            WHERE cond_unit LIKE '%/%'
               OR (cond_min IS NOT NULL AND cond_max IS NOT NULL AND cond_min >= cond_max)
        """)).scalar_one())
        mixed_gender_pk = int(c.execute(text("""
            SELECT count(*) FROM (
                SELECT person_key FROM fund_manager
                WHERE person_key IS NOT NULL AND gender IS NOT NULL
                GROUP BY person_key
                HAVING count(DISTINCT gender) > 1
            ) t
        """)).scalar_one())
        pit_inv = int(c.execute(text("""
            SELECT count(*) FROM fund_stock_holding
            WHERE ann_date IS NOT NULL AND ann_date < end_date
        """)).scalar_one())
        check(
            "17. Audit guards: 0 prose/outlier fee rates, 0 bad fee tiers, 0 cross-gender person_key, 0 PIT inversions",
            bad_fee_rate == 0 and bad_fee_cond == 0 and mixed_gender_pk == 0 and pit_inv == 0,
            f"bad_fee_rate={bad_fee_rate}, bad_fee_cond={bad_fee_cond}, "
            f"mixed_gender_pk={mixed_gender_pk}, pit_inversions={pit_inv}",
        )

    print("\n=== 5. M3 raw archive counts ===", flush=True)
    for sub in (
        "tushare/fund_share",
        "tushare/fund_portfolio",
        "akshare/fund_scale_change_em",
        "akshare/fund_hold_structure_em",
        "akshare/fund_report_asset_allocation_cninfo",
        "akshare/fund_report_industry_allocation_cninfo",
        "akshare/fund_purchase_em",
        "akshare/fund_overview_em",
        "akshare/fund_manager_em",
        "akshare/fund_fee_em",
        "akshare/fund_portfolio_bond_hold_em",
        "akshare/fund_portfolio_industry_allocation_em",
        "akshare/fund_individual_detail_hold_xq",
        "akshare/fund_portfolio_hold_em",
    ):
        p = Path(settings.raw_dir) / sub
        print(f"  {sub:48s}: {_count_gz(p):>6,} .json.gz", flush=True)

    elapsed = time.time() - t0
    if failures:
        print(f"\nM3 CHECK FAILED ({len(failures)} assertion(s) failed) in {elapsed:.1f}s:", flush=True)
        for f in failures:
            print(f"  - {f}", flush=True)
        return 1
    print(f"\nM3 CHECK PASSED: ALL 17 ASSERTIONS SUCCEEDED in {elapsed:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
