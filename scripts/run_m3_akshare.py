"""Milestone 3 AkShare runner (runs AFTER Tushare M3 completes per HANDOFF §0.7).

User-approved Option A scope (2026-12-08):
1. Market-wide aggregates (`ts_code='MARKET'`):
   - CNINFO asset allocation (77 quarters, from cached raw archive)
   - CNINFO CSRC industry allocation (2016Q1..2026Q3, 43 quarters)
   (EM `fund_scale_change_em` 114q & `fund_hold_structure_em` 45s already complete.)
2. HANDOFF §6.4 gap fills:
   - 54 `status IS NULL` funds with NAV via Eastmoney `fund_overview_em` + `fund_purchase_em`
   - 1,385 live/null-status funds with `m_fee IS NULL` via `fund_fee_em(indicator='运作费用')`
     (delisted 5,091 have no `fund_fee_em` purchase page; 2 samples also probed on `fund_overview_em`)
3. Cross-check & upstream gap fill (`fund_portfolio_hold_em`, `source='akshare'`):
   - `110011.OF` (2012..2026 — fills Tushare post-2011 upstream gap)
   - 5 benchmark old funds (`000001.OF`, `161725.SZ`, `510300.SH`, `510050.SH`, `040001.OF`, 2025..2026)
4. Per-fund periodic reports & full tiered fees for **Top 200 active non-money `main_code`s
   by latest `net_asset` + 6 benchmark old funds** (2024–2026):
   - `fund_bond_holding` (2024, 2025, 2026)
   - `fund_industry_allocation` (2024, 2025, 2026)
   - `fund_asset_allocation` (20241231, 20250630, 20251231, 20260930)
   - `fund_fee_schedule` (full tiered indicators: 运作费用/申购前端/申购后端/赎回/认购)
5. `detect_fee_conflicts()` comparing Tushare vs AkShare operating fees side-by-side.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from fund_quant.collect.reports import (
    collect_ak_asset_alloc,
    collect_ak_bond_holdings,
    collect_ak_cninfo_asset_alloc_market,
    collect_ak_cninfo_industry_alloc_market,
    collect_ak_fees,
    collect_ak_hold_structure_market,
    collect_ak_industry_alloc,
    collect_ak_null_status_overview_em,
    collect_ak_scale_change_market,
    collect_ak_stock_holdings_supplement,
    detect_fee_conflicts,
)
from fund_quant.config import ROOT
from fund_quant.db import get_engine
from fund_quant.sources import akshare_client as akc

BENCHMARK_FUNDS = [
    "110011.OF",
    "000001.OF",
    "161725.SZ",
    "510300.SH",
    "510050.SH",
    "040001.OF",
]
REPORT_YEARS = ["2024", "2025", "2026"]
ASSET_QUARTERS = ["20241231", "20250630", "20251231", "20260930"]


def _setup_logging(log_path: Path) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(fh)
    root.addHandler(sh)
    return logging.getLogger("run_m3_akshare")


def _select_top_main_codes(eng, limit: int = 200) -> list[str]:
    """Select Top N active non-money `main_code`s deterministically by latest `fund_share_scale.net_asset`."""
    with eng.connect() as c:
        rows = c.execute(text("""
            WITH latest_nav AS (
                SELECT DISTINCT ON (s.ts_code) s.ts_code, s.net_asset, s.end_date
                FROM fund_share_scale s
                WHERE s.source = 'tushare' AND s.net_asset IS NOT NULL AND s.net_asset > 0
                ORDER BY s.ts_code, s.end_date DESC
            )
            SELECT f.ts_code
            FROM fund f
            JOIN latest_nav ln ON ln.ts_code = f.ts_code
            WHERE f.status = 'L'
              AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
              AND (f.main_code = f.ts_code)
            ORDER BY ln.net_asset DESC, f.ts_code ASC
            LIMIT :lim
        """), {"lim": limit}).fetchall()
    return [r[0] for r in rows]


def _select_null_mfee_live_codes(eng) -> list[str]:
    with eng.connect() as c:
        rows = c.execute(text("""
            SELECT ts_code FROM fund
            WHERE m_fee IS NULL AND (status = 'L' OR status IS NULL)
            ORDER BY ts_code
        """)).fetchall()
    return [r[0] for r in rows]


def _compact(res: dict) -> dict:
    if isinstance(res, dict) and "failed" in res:
        return {**{k: v for k, v in res.items() if k != "failed"}, "failed_sample": res["failed"][:20]}
    return res


def main() -> int:
    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m3_akshare_{day}.log"
    summary_path = ROOT / "logs" / f"m3_akshare_summary_{day}.json"
    log = _setup_logging(log_path)
    eng = get_engine()
    t0_all = time.time()
    summary: dict = {"started_at": datetime.now().isoformat(timespec="seconds"), "steps": {}}

    def step(name: str, fn):
        t0 = time.time()
        log.info("=== START %s ===", name)
        res = fn()
        dt = round(time.time() - t0, 1)
        c_res = _compact(res) if isinstance(res, dict) else res
        summary["steps"][name] = {"elapsed_s": dt, "result": c_res}
        log.info("=== DONE %s in %.1fs: %s ===", name, dt, json.dumps(c_res, ensure_ascii=False, default=str))
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # Quick 1-call factual probe: does fund_overview_em return m_fee for delisted funds?
    def _probe_delisted_overview():
        out = {}
        for sym in ("000316", "000291"):
            try:
                df = akc.call("fund_overview_em", symbol=sym)
                if not df.empty:
                    d = df.iloc[0].to_dict()
                    out[sym] = {k: str(d.get(k)) for k in ("基金简称", "管理费率", "托管费率", "成立日期/规模") if k in d}
                else:
                    out[sym] = "empty"
            except Exception as exc:
                out[sym] = f"{type(exc).__name__}: {exc}"
        return out

    step("probe_delisted_overview_em", _probe_delisted_overview)

    # 1. Market-wide aggregates (idempotent — skips already ok)
    step("ak_scale_change_market", lambda: collect_ak_scale_change_market())
    step("ak_hold_structure_market", lambda: collect_ak_hold_structure_market())
    step("ak_cninfo_asset_market", lambda: collect_ak_cninfo_asset_alloc_market(use_cached_raw=True))
    step("ak_cninfo_industry_market", lambda: collect_ak_cninfo_industry_alloc_market())

    # 2. Enrich 54 status-NULL funds with NAV via fund_overview_em + fund_purchase_em
    step("ak_null_status_overview_em", lambda: collect_ak_null_status_overview_em(use_cached_purchase=True))

    # 3. Stock holdings gap fill (110011.OF 2012..2026) & benchmark cross-check (2025..2026)
    step("ak_stock_supp_110011", lambda: collect_ak_stock_holdings_supplement(
        ["110011.OF"], [str(y) for y in range(2012, 2027)], task_name="m3_ak_stock_110011",
    ))
    step("ak_stock_supp_bench5", lambda: collect_ak_stock_holdings_supplement(
        [c for c in BENCHMARK_FUNDS if c != "110011.OF"], ["2025", "2026"], task_name="m3_ak_stock_bench5",
    ))

    # 4. Null m_fee operating-fee backfill for ALL live & null-status funds (1,385 codes)
    null_mfee_codes = _select_null_mfee_live_codes(eng)
    summary["null_mfee_live_target_count"] = len(null_mfee_codes)
    step("ak_fee_null_mfee_operating", lambda: collect_ak_fees(
        null_mfee_codes, operating_only=True, task_name="m3_ak_fee_null_op",
    ))

    # 5. Top 200 active non-money main_codes by latest net_asset + 6 benchmark old funds
    top200 = _select_top_main_codes(eng, limit=200)
    target_codes = sorted(set(top200) | set(BENCHMARK_FUNDS))
    summary["top_main_codes_count"] = len(target_codes)
    summary["top_main_codes_sample"] = target_codes[:20]
    (ROOT / "logs" / f"m3_ak_top200_codes_{day}.txt").write_text("\n".join(target_codes) + "\n", encoding="utf-8")
    log.info("Selected %d target main_codes (top200=%d union bench6=6)", len(target_codes), len(top200))

    step("ak_fee_top200_full", lambda: collect_ak_fees(
        target_codes, operating_only=False, task_name="m3_ak_fee_top200_full",
    ))
    step("ak_bond_hold_top200", lambda: collect_ak_bond_holdings(
        target_codes, REPORT_YEARS, task_name="m3_ak_bond_top200",
    ))
    step("ak_industry_alloc_top200", lambda: collect_ak_industry_alloc(
        target_codes, REPORT_YEARS, task_name="m3_ak_industry_top200",
    ))
    step("ak_asset_alloc_top200", lambda: collect_ak_asset_alloc(
        target_codes, ASSET_QUARTERS, task_name="m3_ak_asset_top200",
    ))

    # 6. Retry transient failures once (if any) on main tasks
    for label, fn in (
        ("retry_null_op", lambda: collect_ak_fees(null_mfee_codes, operating_only=True, task_name="m3_ak_fee_null_op", retry_failed_only=True)),
        ("retry_fee_top", lambda: collect_ak_fees(target_codes, operating_only=False, task_name="m3_ak_fee_top200_full", retry_failed_only=True)),
        ("retry_bond", lambda: collect_ak_bond_holdings(target_codes, REPORT_YEARS, task_name="m3_ak_bond_top200", retry_failed_only=True)),
        ("retry_ind", lambda: collect_ak_industry_alloc(target_codes, REPORT_YEARS, task_name="m3_ak_industry_top200", retry_failed_only=True)),
        ("retry_asset", lambda: collect_ak_asset_alloc(target_codes, ASSET_QUARTERS, task_name="m3_ak_asset_top200", retry_failed_only=True)),
    ):
        r = fn()
        if r["attempted"] > 0:
            summary["steps"][label] = _compact(r)
            log.info("Retry %s: attempted=%d ok=%d failed=%d", label, r["attempted"], r["ok"], r["failed_count"])

    # 7. Detect Tushare vs AkShare operating fee conflicts (both retained in fund_fee_schedule!)
    step("detect_fee_conflicts", lambda: {"fee_conflict_funds": detect_fee_conflicts(eng)})

    summary["elapsed_s"] = round(time.time() - t0_all, 1)
    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log.info("=== M3 AKSHARE PIPELINE DONE in %.1fs (%.2fh) -> %s ===",
             summary["elapsed_s"], summary["elapsed_s"] / 3600.0, summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
