"""Milestone 2 Round-3.1 (`M2-fix3.1`) targeted recalculation script.

Updates ONLY funds currently registered with `rule = 'first_row_placeholder'` (76 funds)
after raising `FIRST_ROW_PLACEHOLDER_GAP_DAYS` from 30 to 365.

Hard constraints (M2-fix3.1 §0 & §1):
- NEVER modifies `fund_nav` or `fund_nav_adj (calc_version='v1')`.
- NEVER calls Tushare / AkShare or modifies global DQ rules.
- Does NOT accept `--resume` or any resume-like flags (if interrupted, simply re-run in full;
  each fund commits atomically and is idempotent).
- One atomic transaction per fund: DELETE old non-global issues + upsert v2 `fund_nav_adj`
  + upsert new non-global issues.
- Strict pre/post invariant checks on `fund_nav` and `fund_nav_adj(v1)`; exits code 2 on mismatch.
- Strict item-by-item comparison against M2-fix3.1 §2 expected results; exits code 3 on mismatch.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
from sqlalchemy import select, text

from fund_quant.calc.nav_adj import (
    CALC_VERSION_V2,
    FIRST_ROW_PLACEHOLDER_GAP_DAYS,
    _anchor_dividends,
    _to_dec,
    build_market_crowd_index,
    compute_fund_nav_adj_v2,
    deduplicate_dividends,
    evaluate_pre_inception_nav,
    level_shift_threshold,
    resolve_split_events,
)
from fund_quant.calc.validate_m2 import _get_market_ref_date, validate_single_fund
from fund_quant.collect.upsert import upsert
from fund_quant.db import get_engine
from fund_quant.models import (
    DataQualityIssue,
    Fund,
    FundDividend,
    FundNav,
    FundNavAdj,
    FundSplit,
    TradeCalendar,
)

RUN_TAG = datetime.now().strftime("%Y%m%d")
LOG_PATH = Path(f"logs/m2_fix31_recalc_{RUN_TAG}.log")
DIFF_PATH = Path(f"logs/m2_fix31_diff_{RUN_TAG}.json")

# Global rules preserved strictly untouched inside per-fund transactions (M2-fix3.1 §1)
PRESERVED_GLOBAL_RULES = frozenset({
    "nav_code_not_in_fund",
    "live_fund_no_nav",
    "null_status_no_nav",
    "pre_inception_nav",
    "split_ratio_missing",
})

# M2-fix3.1 §2 exact expected hit/non-hit lists
EXPECTED_HIT_JUMP_PREFIXES = frozenset({
    "003810", "004049", "005214", "007350", "007501", "011148", "027951",
})
EXPECTED_HIT_GAP_PREFIXES = frozenset({
    "002839", "003441", "003449", "003570", "003864", "004051", "004922", "004924", "004980",
    "005408", "005466", "005792", "006326", "006831", "007909", "008627", "024028",
})
EXPECTED_NOT_HIT_SAMPLE = (
    "200002", "050002", "121002", "020001", "217001", "217002", "217003",
    "162201", "162202", "162203", "002105", "014485", "026539",
    "150357.SZ", "000353.OF", "37001B.OF", "511520.SH",
)


def _setup_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger("run_m2_fix31_recalc")


def _capture_invariants_and_v2(eng, log: logging.Logger, label: str) -> tuple[dict, dict]:
    """Capture strict raw/v1 invariants plus v2 total & non-null adj_nav row counts."""
    t0 = time.time()
    with eng.begin() as c:
        c.execute(text("SET LOCAL work_mem = '128MB'"))
        nav_row = c.execute(text("""
            SELECT count(*),
                   sum(unit_nav)::text,
                   sum(accum_nav)::text,
                   max(fetched_at)::text
            FROM fund_nav
        """)).fetchone()
        adj_rows = c.execute(text("""
            SELECT calc_version,
                   count(*) AS total_rows,
                   count(*) FILTER (WHERE adj_nav IS NOT NULL) AS nonnull_rows,
                   sum(adj_nav)::text AS sum_adj_nav
            FROM fund_nav_adj
            GROUP BY calc_version
        """)).fetchall()
    by_ver = {r[0]: r for r in adj_rows}
    v1_r = by_ver["v1"]
    v2_r = by_ver["v2"]
    inv = {
        "fund_nav_count": int(nav_row[0]),
        "fund_nav_sum_unit_nav": nav_row[1],
        "fund_nav_sum_accum_nav": nav_row[2],
        "fund_nav_max_fetched_at": nav_row[3],
        "v1_count": int(v1_r[1]),
        "v1_sum_adj_nav": v1_r[3],
    }
    v2_stats = {
        "v2_total_rows": int(v2_r[1]),
        "v2_nonnull_adj_nav": int(v2_r[2]),
        "v2_sum_adj_nav": v2_r[3],
    }
    log.info("Invariants [%s] captured in %.1fs: inv=%s v2=%s", label, time.time() - t0, inv, v2_stats)
    return inv, v2_stats


def _dq_snapshot(eng) -> dict[str, dict[str, int]]:
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT rule, count(*) AS issues, count(DISTINCT ts_code) AS funds
            FROM data_quality_issue
            GROUP BY rule
            ORDER BY rule
        """)).fetchall()
    return {r[0]: {"issues": int(r[1]), "funds": int(r[2])} for r in rows}


def _code_set_for_rule(eng, rule: str) -> set[str]:
    with eng.connect() as c:
        return {
            r[0] for r in c.execute(
                text("SELECT DISTINCT ts_code FROM data_quality_issue WHERE rule = :r"),
                {"r": rule},
            )
        }


def main() -> int:
    if len(sys.argv) > 1:
        print(
            f"ERROR: run_m2_fix31_recalc.py takes no CLI arguments (no --resume supported); got {sys.argv[1:]}",
            file=sys.stderr,
        )
        return 1

    t0 = time.time()
    log = _setup_logging()
    eng = get_engine()
    log.info(
        "=== Starting M2-fix3.1 targeted recalculation (FIRST_ROW_PLACEHOLDER_GAP_DAYS=%d) ===",
        FIRST_ROW_PLACEHOLDER_GAP_DAYS,
    )
    if FIRST_ROW_PLACEHOLDER_GAP_DAYS != 365:
        log.error("Expected FIRST_ROW_PLACEHOLDER_GAP_DAYS == 365, got %d", FIRST_ROW_PLACEHOLDER_GAP_DAYS)
        return 1

    # 1. BEFORE invariants & snapshots
    inv_before, v2_before = _capture_invariants_and_v2(eng, log, "BEFORE")
    dq_before = _dq_snapshot(eng)
    unrel_before = _code_set_for_rule(eng, "adj_unreliable")
    ph_before_codes = sorted(_code_set_for_rule(eng, "first_row_placeholder"))
    log.info(
        "BEFORE: first_row_placeholder=%d, adj_unreliable=%d, dividend_conflict=%s, nav_spike=%s, nav_level_shift=%s",
        len(ph_before_codes),
        len(unrel_before),
        dq_before.get("dividend_conflict"),
        dq_before.get("nav_spike"),
        dq_before.get("nav_level_shift"),
    )

    # 2. Build production MarketCrowdIndex ONCE (identical to full recalc logic)
    crowd_index = build_market_crowd_index(eng, min_abs_r=0.03)

    # 3. Load calendar & metadata
    with eng.connect() as c:
        sse_open_dates = [
            r[0] for r in c.execute(
                select(TradeCalendar.cal_date)
                .where(TradeCalendar.exchange == "SSE", TradeCalendar.is_open.is_(True))
                .order_by(TradeCalendar.cal_date)
            )
        ]
        all_fund_rows = c.execute(
            select(
                Fund.ts_code, Fund.name, Fund.fund_type, Fund.invest_type,
                Fund.sub_type, Fund.market, Fund.status, Fund.found_date,
                Fund.delist_date, Fund.purc_startdate, Fund.benchmark,
            )
        ).mappings().all()

    sse_index = {d: i for i, d in enumerate(sse_open_dates)}
    market_ref_date = _get_market_ref_date(eng)
    prefix_cnt: dict[str, int] = Counter(r["ts_code"].split(".")[0] for r in all_fund_rows)
    fund_meta_map: dict[str, dict] = {}
    for r in all_fund_rows:
        d_m = dict(r)
        d_m["has_sibling"] = prefix_cnt[r["ts_code"].split(".")[0]] > 1
        fund_meta_map[r["ts_code"]] = d_m

    # 4. Load raw NAV / dividend / split for ONLY the target first_row_placeholder funds
    with eng.connect() as c:
        nav_all = pd.read_sql(
            select(FundNav.ts_code, FundNav.nav_date, FundNav.unit_nav, FundNav.accum_nav, FundNav.adj_nav_src)
            .where(FundNav.ts_code.in_(ph_before_codes))
            .order_by(FundNav.ts_code, FundNav.nav_date),
            c,
        )
        div_all = pd.read_sql(
            select(
                FundDividend.ts_code, FundDividend.ann_date, FundDividend.imp_anndate,
                FundDividend.base_date, FundDividend.record_date, FundDividend.ex_date,
                FundDividend.net_ex_date, FundDividend.div_cash, FundDividend.div_proc,
            )
            .where(FundDividend.ts_code.in_(ph_before_codes)),
            c,
        )
        split_all = pd.read_sql(
            select(FundSplit.ts_code, FundSplit.split_date, FundSplit.split_ratio, FundSplit.raw_ratio)
            .where(FundSplit.ts_code.in_(ph_before_codes)),
            c,
        )

    nav_by_code = {k: g for k, g in nav_all.groupby("ts_code", sort=False)} if not nav_all.empty else {}
    div_by_code = {k: g for k, g in div_all.groupby("ts_code", sort=False)} if not div_all.empty else {}
    spl_by_code = {k: g for k, g in split_all.groupby("ts_code", sort=False)} if not split_all.empty else {}

    # 5. Per-fund ATOMIC transaction (DELETE old non-global issues + upsert v2 + upsert new non-global issues)
    total_adj_rows = 0
    total_dq_rows = 0
    per_fund_details: list[dict] = []
    preserved_list = sorted(PRESERVED_GLOBAL_RULES)

    for tc in ph_before_codes:
        nav_g = nav_by_code.get(tc)
        if nav_g is None or nav_g.empty:
            continue
        meta = fund_meta_map.get(tc)
        ft = meta["fund_type"] if meta else None
        fd = meta["found_date"] if meta else None
        hs = bool(meta["has_sibling"]) if meta else False
        div_g = div_by_code.get(tc, pd.DataFrame())
        spl_g = spl_by_code.get(tc, pd.DataFrame())

        # Compute diagnostic first-step metrics on post-Q4 series
        ndates = nav_g["nav_date"].tolist()
        unavs = [_to_dec(v) for v in nav_g["unit_nav"].tolist()]
        anavs = [_to_dec(v) for v in nav_g["accum_nav"].tolist()]
        _, a_start, _ = evaluate_pre_inception_nav(
            tc, fd, ndates, unavs, anavs, div_g, spl_g, fund_type=ft, has_sibling=hs,
        )
        ad, au, aa = ndates[a_start:], unavs[a_start:], anavs[a_start:]
        pos = [idx for idx, u in enumerate(au) if u is not None and u > 0]
        i0, i1 = pos[0], pos[1]
        dedup_d = deduplicate_dividends(div_g, use_net_ex_date=True)
        p_div = _anchor_dividends(ad, dedup_d)
        p_spl, _, _, _, _ = resolve_split_events(ad, au, aa, p_div, spl_g, ts_code=tc, fund_type=ft)
        has_ev_01 = bool(p_div.get(i1) or p_spl.get(i1))
        f1 = 1.0
        for ev in p_div.get(i1, []):
            f1 *= 1.0 + float(ev.div_cash) / float(au[i1])
        for sr in p_spl.get(i1, []):
            f1 *= float(sr)
        adj_r01 = (float(au[i1]) * f1) / float(au[i0]) - 1.0
        gap01 = (ad[i1] - ad[i0]).days
        thr = level_shift_threshold(ft)

        adj_df, adj_issues, is_unrel = compute_fund_nav_adj_v2(
            nav_g,
            div_g,
            spl_g,
            ts_code=tc,
            fund_type=ft,
            fund_name=meta["name"] if meta else None,
            found_date=fd,
            has_sibling=hs,
            crowd_index=crowd_index,
            calc_version=CALC_VERSION_V2,
            use_net_ex_date=True,
        )
        val_issues: list[dict] = []
        if meta is not None:
            val_issues = validate_single_fund(
                tc,
                meta,
                nav_g,
                adj_df[["nav_date", "adj_nav"]] if not adj_df.empty else pd.DataFrame(),
                div_g,
                spl_g,
                sse_open_dates,
                sse_index,
                market_ref_date=market_ref_date,
                crowd_index=crowd_index,
            )

        merged_issues = [
            iss for iss in (adj_issues + val_issues)
            if iss["rule"] not in PRESERVED_GLOBAL_RULES
        ]
        df_iss = (
            pd.DataFrame(merged_issues).drop_duplicates(["table_name", "ts_code", "date", "rule"], keep="last")
            if merged_issues
            else pd.DataFrame()
        )

        # ONE atomic transaction per fund (M2-fix3.1 §0)
        with eng.begin() as conn:
            conn.execute(
                text("""
                    DELETE FROM data_quality_issue
                    WHERE ts_code = :tc AND NOT (rule = ANY(:keep_rules))
                """),
                {"tc": tc, "keep_rules": preserved_list},
            )
            if not adj_df.empty:
                total_adj_rows += upsert(
                    FundNavAdj.__table__, adj_df, ["ts_code", "nav_date", "calc_version"], conn=conn
                )
            if not df_iss.empty:
                total_dq_rows += upsert(
                    DataQualityIssue.__table__, df_iss, ["table_name", "ts_code", "date", "rule"], conn=conn
                )

        hit_ph = any(i["rule"] == "first_row_placeholder" for i in adj_issues)
        row0 = adj_df.iloc[a_start + i0]
        row1 = adj_df.iloc[a_start + i1]
        per_fund_details.append({
            "ts_code": tc,
            "name": meta["name"] if meta else None,
            "fund_type": ft if meta else "ORPHAN",
            "d0": str(ad[i0]),
            "d1": str(ad[i1]),
            "u0": float(au[i0]),
            "u1": float(au[i1]),
            "gap_days": gap01,
            "adj_r01": round(adj_r01, 6),
            "thr": thr,
            "has_event_between_0_1": has_ev_01,
            "hit_first_row_placeholder": hit_ph,
            "hit_reason": ("jump" if abs(adj_r01) > thr else "gap_gt_365") if hit_ph else "recovered",
            "is_unreliable": bool(is_unrel),
            "row0_adj_factor": None if pd.isna(row0["adj_factor"]) else str(row0["adj_factor"]),
            "row0_adj_nav": None if pd.isna(row0["adj_nav"]) else str(row0["adj_nav"]),
            "row1_adj_factor": None if pd.isna(row1["adj_factor"]) else str(row1["adj_factor"]),
            "row1_adj_nav": None if pd.isna(row1["adj_nav"]) else str(row1["adj_nav"]),
        })

    log.info(
        "Completed %d per-fund atomic transactions: adj_rows_upserted=%d, dq_rows_upserted=%d",
        len(per_fund_details), total_adj_rows, total_dq_rows,
    )

    # 6. HARD POST-RECALC INVARIANT VERIFICATION (§0)
    inv_after, v2_after = _capture_invariants_and_v2(eng, log, "AFTER")
    inv_mismatches = {
        k: {"before": inv_before[k], "after": inv_after[k]}
        for k in inv_before
        if inv_before[k] != inv_after[k]
    }
    if inv_mismatches:
        log.error("FATAL INVARIANT MISMATCH: %s", inv_mismatches)
        return 2

    # 7. Compare against M2-fix3.1 §2 expected results item-by-item
    dq_after = _dq_snapshot(eng)
    unrel_after = _code_set_for_rule(eng, "adj_unreliable")
    ph_after_codes = sorted(_code_set_for_rule(eng, "first_row_placeholder"))

    hit_jump = [d for d in per_fund_details if d["hit_reason"] == "jump"]
    hit_gap = [d for d in per_fund_details if d["hit_reason"] == "gap_gt_365"]
    recovered_52 = [d for d in per_fund_details if d["hit_reason"] == "recovered"]

    # Check 52 recovered funds first-row restoration in DB (read back from PostgreSQL)
    rec_codes = [d["ts_code"] for d in recovered_52]
    bad_row0_restored: list[str] = []
    f200002_first2: list[dict] = []
    with eng.connect() as c:
        for d in recovered_52:
            r0 = c.execute(
                text("""
                    SELECT adj_factor, adj_nav FROM fund_nav_adj
                    WHERE ts_code = :tc AND nav_date = CAST(:nd AS date) AND calc_version = :ver
                """),
                {"tc": d["ts_code"], "nd": d["d0"], "ver": CALC_VERSION_V2},
            ).fetchone()
            if d["ts_code"] == "150357.SZ":
                if r0 is None or r0[0] is not None or r0[1] is not None:
                    bad_row0_restored.append(f"150357.SZ expected NULL, got {r0}")
            else:
                if r0 is None or r0[0] != Decimal("1.0000000000") or r0[1] != Decimal("1.000000"):
                    bad_row0_restored.append(f"{d['ts_code']}@{d['d0']} got {r0}")
        for nd_2, un_2, af_2, an_2 in c.execute(text("""
            SELECT a.nav_date, n.unit_nav, a.adj_factor, a.adj_nav
            FROM fund_nav_adj a
            JOIN fund_nav n ON n.ts_code = a.ts_code AND n.nav_date = a.nav_date
            WHERE a.ts_code = '200002.OF' AND a.calc_version = :ver
            ORDER BY a.nav_date ASC LIMIT 2
        """), {"ver": CALC_VERSION_V2}):
            f200002_first2.append({
                "nav_date": str(nd_2), "unit_nav": str(un_2),
                "adj_factor": str(af_2), "adj_nav": str(an_2),
            })

    # Verify sample non-hit funds (including 511520.SH) are NOT in first_row_placeholder
    ph_after_set = set(ph_after_codes)
    ph_after_prefixes = {tc.split(".")[0] for tc in ph_after_codes}
    bad_sample_hit = [
        s for s in EXPECTED_NOT_HIT_SAMPLE
        if (s in ph_after_set if "." in s else s in ph_after_prefixes)
    ]

    # Max first-step return among 52 recovered funds
    eq_rets = [d["adj_r01"] for d in recovered_52 if d["fund_type"] in ("股票型", "混合型")]
    bd_rets = [d["adj_r01"] for d in recovered_52 if d["fund_type"] == "债券型"]
    rec_with_ev = [d["ts_code"] for d in recovered_52 if d["has_event_between_0_1"]]

    # Check global rules untouched
    global_diffs = {
        r: {"before": dq_before.get(r), "after": dq_after.get(r)}
        for r in sorted(PRESERVED_GLOBAL_RULES)
        if dq_before.get(r) != dq_after.get(r)
    }

    expected_checks = {
        "ph_before_eq_76": len(ph_before_codes) == 76,
        "ph_after_eq_24": len(ph_after_codes) == 24,
        "hit_jump_exact_7": {d["ts_code"].split(".")[0] for d in hit_jump} == EXPECTED_HIT_JUMP_PREFIXES and len(hit_jump) == 7,
        "hit_gap_exact_17": {d["ts_code"].split(".")[0] for d in hit_gap} == EXPECTED_HIT_GAP_PREFIXES and len(hit_gap) == 17,
        "recovered_eq_52": len(recovered_52) == 52,
        "sample_not_hit_all_clean": len(bad_sample_hit) == 0,
        "recovered_row0_db_verified": len(bad_row0_restored) == 0,
        "recovered_zero_events_0_1": len(rec_with_ev) == 0,
        "200002_first2_match": (
            len(f200002_first2) == 2
            and Decimal(f200002_first2[0]["adj_nav"]) == Decimal("1.000000")
            and Decimal(f200002_first2[1]["adj_nav"]) == Decimal("0.940700")
        ),
        "adj_unreliable_exact_1063_same_set": len(unrel_after) == 1063 and unrel_after == unrel_before,
        "dividend_conflict_161_funds": dq_after.get("dividend_conflict", {}).get("funds") == 161,
        "nav_spike_unchanged": dq_after.get("nav_spike") == dq_before.get("nav_spike"),
        "nav_level_shift_unchanged": dq_after.get("nav_level_shift") == dq_before.get("nav_level_shift"),
        "global_rules_untouched": len(global_diffs) == 0,
        "v2_total_rows_38961474": v2_after["v2_total_rows"] == 38961474 and v2_after["v2_total_rows"] == v2_before["v2_total_rows"],
        "v2_nonnull_34624257_to_34624308": (
            v2_before["v2_nonnull_adj_nav"] == 34624257
            and v2_after["v2_nonnull_adj_nav"] == 34624308
            and (v2_after["v2_nonnull_adj_nav"] - v2_before["v2_nonnull_adj_nav"]) == 51
        ),
    }
    all_expected_ok = all(expected_checks.values())

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t0, 1),
        "rule_change": {"FIRST_ROW_PLACEHOLDER_GAP_DAYS": {"before": 30, "after": FIRST_ROW_PLACEHOLDER_GAP_DAYS}},
        "safety_invariants": {"passed": True, "before": inv_before, "after": inv_after},
        "v2_row_counts": {
            "before": v2_before,
            "after": v2_after,
            "delta_nonnull_adj_nav": v2_after["v2_nonnull_adj_nav"] - v2_before["v2_nonnull_adj_nav"],
        },
        "recalc_scope": {
            "target_funds": len(ph_before_codes),
            "adj_rows_upserted": total_adj_rows,
            "dq_rows_upserted": total_dq_rows,
        },
        "first_row_placeholder_diff": {
            "before_count": len(ph_before_codes),
            "after_count": len(ph_after_codes),
            "hit_jump_7": sorted(d["ts_code"] for d in hit_jump),
            "hit_gap_17": sorted(d["ts_code"] for d in hit_gap),
            "recovered_52": sorted(rec_codes),
            "recovered_with_event_0_1": rec_with_ev,
            "recovered_max_first_step_ret": {
                "equity_mixed_max": max(eq_rets) if eq_rets else None,
                "equity_mixed_min": min(eq_rets) if eq_rets else None,
                "bond_max": max(bd_rets) if bd_rets else None,
                "bond_min": min(bd_rets) if bd_rets else None,
            },
            "bad_sample_hit": bad_sample_hit,
            "bad_row0_restored": bad_row0_restored,
            "sample_200002_first2": f200002_first2,
        },
        "unreliable_diff": {
            "before_count": len(unrel_before),
            "after_count": len(unrel_after),
            "recovered": sorted(unrel_before - unrel_after),
            "newly_isolated": sorted(unrel_after - unrel_before),
        },
        "global_rules_diffs": global_diffs,
        "dq_before": dq_before,
        "dq_after": dq_after,
        "expected_checks": expected_checks,
        "all_expected_ok": all_expected_ok,
        "per_fund_details": per_fund_details,
    }
    DIFF_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    failed_checks = [k for k, v in expected_checks.items() if not v]
    if failed_checks:
        log.error("EXPECTED CHECK MISMATCHES (%d): %s — report saved to %s", len(failed_checks), failed_checks, DIFF_PATH)
        return 3

    log.info(
        "=== M2-fix3.1 DONE in %.1fs | ALL %d EXPECTED CHECKS PASSED | ph %d -> %d | v2_nonnull %d -> %d (+%d) | diff -> %s ===",
        report["elapsed_sec"],
        len(expected_checks),
        len(ph_before_codes),
        len(ph_after_codes),
        v2_before["v2_nonnull_adj_nav"],
        v2_after["v2_nonnull_adj_nav"],
        v2_after["v2_nonnull_adj_nav"] - v2_before["v2_nonnull_adj_nav"],
        DIFF_PATH,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
