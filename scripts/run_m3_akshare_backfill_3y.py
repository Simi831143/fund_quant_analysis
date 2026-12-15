"""Background 3-year (2024-2026) AkShare periodic report & operating-fee backfill.

Designed for polite concurrent execution (`workers=3..4`) sharing `akshare_client._throttle()`
(`AKSHARE_MIN_INTERVAL=0.7` -> global dispatch rate <= ~1.4 req/s across all threads, overlapping
network RTT without ever touching Tushare's 8-thread pool).

Key features:
- Scope: active (`status='L'`), non-amortized-cost (`fund_type NOT IN ('货币型', '短期理财债券型')`)
  main share classes (`main_code = ts_code`), ordered by latest `fund_share_scale.net_asset DESC`
  so the largest funds land first.
  * Stage 1 (`fee_op`) also covers active non-money sub-shares (C/E/I/Y, sorted by parent fund
    `net_asset DESC`) plus unresolved `main_code IS NULL` funds so `销售服务费` is populated
    for M5 composite annual fees (disable with `--no-subshares-fees`).
- Period filtering: only 2024-2026; automatically skips years / quarters strictly before `found_date`.
- Zero re-fetching: skips keys already marked `status='ok'` in prior Top-200 / gap-fill tasks
  (`m3_ak_fee_null_op`, `m3_ak_fee_top200_full`, `m3_ak_null_status_em`, `m3_ak_bond_top200`,
  `m3_ak_industry_top200`, `m3_ak_asset_top200`) as well as its own `collect_task` checkpoints.
- Anti-scrape circuit breaker: halts immediately via `AkShareCircuitBreakerError(FatalTaskError)`
  if `max_consecutive_failures` (default 10) consecutive network / HTTP 403 / 429 / 5xx failures occur.
- Stage priority (high -> low value):
  1. `fee_op`:   `fund_fee_em` 运作费用 (管理费/托管费/销售服务费)
  2. `bond`:     `fund_portfolio_bond_hold_em` (2024, 2025, 2026)
  3. `industry`: `fund_portfolio_industry_allocation_em` (2024, 2025, 2026)
  4. `asset`:    `fund_individual_detail_hold_xq` (20241231, 20250630, 20251231, 20260930)
  5. `fee_tier`: `fund_fee_em` 认购/申购前端/申购后端/赎回 (opt-in via `--include-tiered-fees`)
- Runs `detect_fee_conflicts()` automatically at completion.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Sequence

import pandas as pd
from sqlalchemy import text

from fund_quant.calc.m3_meta import estimate_ann_date, load_sse_open_dates, parse_quarter_label, to_decimal
from fund_quant.collect.checkpoint import get_done_keys, run_resumable
from fund_quant.collect.reports import (
    _parse_operating_fee_df,
    _parse_tiered_fee_df,
    detect_fee_conflicts,
)
from fund_quant.collect.upsert import upsert
from fund_quant.config import ROOT, settings
from fund_quant.db import get_engine
from fund_quant.exceptions import AkShareCircuitBreakerError
from fund_quant.models import (
    FundAssetAllocation,
    FundBondHolding,
    FundFeeSchedule,
    FundIndustryAllocation,
)
from fund_quant.sources import akshare_client as akc

REPORT_YEARS = ("2024", "2025", "2026")
ASSET_QUARTERS = ("20241231", "20250630", "20251231", "20260930")

EXPECTED_MISSING_EXC_NAMES = frozenset({"InvalidParameterError", "ValueError", "KeyError", "IndexError"})
_BREAKER_PATTERNS = (
    "403",
    "429",
    "502",
    "503",
    "504",
    "forbidden",
    "too many requests",
    "rate limit",
    "timed out",
    "timeout",
    "connection",
    "remotedisconnected",
    "max retries exceeded",
    "ssl",
    "proxy",
    "chunkedencoding",
    "jsondecode",
    "频繁",
    "封禁",
    "拒绝",
)


def is_expected_empty_error(exc: BaseException) -> bool:
    """Return True when Eastmoney/Xueqiu deterministically reports 'no table/indicator for this fund'."""
    ename = type(exc).__name__
    msg = str(exc)
    if ename in EXPECTED_MISSING_EXC_NAMES:
        # Careful: JSONDecodeError inherits from ValueError! Do NOT swallow HTML 403/429 JSONDecodeError.
        if "JSONDecode" in ename or "Expecting value" in msg:
            return False
        return True
    if "没有“" in msg:
        return True
    return False


def is_network_or_ban_error(exc: BaseException) -> bool:
    """Return True for network/HTTP/403/429/rate-limit exceptions that should count toward the breaker."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    ename = type(exc).__name__.lower()
    msg = str(exc).lower()
    if any(t in ename for t in ("request", "http", "url", "ssl", "proxy", "timeout", "connection", "jsondecode")):
        return True
    return any(p in msg for p in _BREAKER_PATTERNS)


class ConsecutiveFailureBreaker:
    """Thread-safe consecutive network/HTTP/403/429 failure breaker."""

    def __init__(self, threshold: int = 10) -> None:
        if threshold < 1:
            raise ValueError("threshold must be >= 1")
        self.threshold = threshold
        self._lock = threading.Lock()
        self._streak = 0
        self._total_counted = 0

    @property
    def streak(self) -> int:
        with self._lock:
            return self._streak

    def record_success(self) -> None:
        with self._lock:
            self._streak = 0

    def record_failure(self, exc: BaseException, *, stage: str, key: str) -> None:
        if not is_network_or_ban_error(exc):
            return
        with self._lock:
            self._streak += 1
            self._total_counted += 1
            cur = self._streak
        if cur >= self.threshold:
            raise AkShareCircuitBreakerError(
                f"AkShare 连续失败熔断触发 (stage={stage}, consecutive={cur}/{self.threshold}, "
                f"last_key={key}): {type(exc).__name__}: {str(exc)[:300]}"
            ) from exc


def filter_years_by_found_date(found_date: date | None, years: Sequence[str] = REPORT_YEARS) -> list[str]:
    """Keep years where the fund existed on or before Dec 31 of that year."""
    if found_date is None:
        return list(years)
    return [y for y in years if found_date <= date(int(y), 12, 31)]


def filter_quarters_by_found_date(found_date: date | None, quarters: Sequence[str] = ASSET_QUARTERS) -> list[str]:
    """Keep quarter-end YYYYMMDD dates on or after the fund's `found_date`."""
    if found_date is None:
        return list(quarters)
    out = []
    for qs in quarters:
        qd = date(int(qs[:4]), int(qs[4:6]), int(qs[6:8]))
        if found_date <= qd:
            out.append(qs)
    return out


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
    return logging.getLogger("run_m3_akshare_backfill_3y")


def _load_target_universe(eng) -> tuple[list[tuple[str, date | None]], list[str]]:
    """Return `(main_codes_with_found, subshare_and_unlinked_codes)` ordered by latest `net_asset DESC`."""
    with eng.connect() as c:
        main_rows = c.execute(text("""
            WITH latest_nav AS (
                SELECT DISTINCT ON (s.ts_code) s.ts_code, s.net_asset
                FROM fund_share_scale s
                WHERE s.source = 'tushare' AND s.net_asset IS NOT NULL AND s.net_asset > 0
                ORDER BY s.ts_code, s.end_date DESC
            )
            SELECT f.ts_code, f.found_date
            FROM fund f
            LEFT JOIN latest_nav ln ON ln.ts_code = f.ts_code
            WHERE f.status = 'L'
              AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
              AND f.main_code = f.ts_code
            ORDER BY ln.net_asset DESC NULLS LAST, f.ts_code ASC
        """)).fetchall()

        sub_rows = c.execute(text("""
            WITH latest_nav AS (
                SELECT DISTINCT ON (s.ts_code) s.ts_code, s.net_asset
                FROM fund_share_scale s
                WHERE s.source = 'tushare' AND s.net_asset IS NOT NULL AND s.net_asset > 0
                ORDER BY s.ts_code, s.end_date DESC
            )
            SELECT f.ts_code
            FROM fund f
            LEFT JOIN latest_nav ln_self ON ln_self.ts_code = f.ts_code
            LEFT JOIN latest_nav ln_main ON ln_main.ts_code = f.main_code
            WHERE f.status = 'L'
              AND COALESCE(f.fund_type, '') NOT IN ('货币型', '短期理财债券型')
              AND (f.main_code IS NULL OR f.main_code <> f.ts_code)
            ORDER BY COALESCE(ln_self.net_asset, ln_main.net_asset) DESC NULLS LAST, f.ts_code ASC
        """)).fetchall()

    return [(r[0], r[1]) for r in main_rows], [r[0] for r in sub_rows]


def _compact(res: dict) -> dict:
    if isinstance(res, dict) and "failed" in res:
        return {**{k: v for k, v in res.items() if k != "failed"}, "failed_sample": res["failed"][:20]}
    return res


def _is_valid_6digit(tc: str) -> str | None:
    sym = tc.split(".")[0]
    return sym if (len(sym) == 6 and sym.isdigit()) else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Polite concurrent 3-year AkShare M3 backfill")
    ap.add_argument("--workers", type=int, default=4, help="Worker threads sharing global throttle (default: 4, max: 4)")
    ap.add_argument("--max-consecutive-failures", type=int, default=10,
                    help="Abort immediately after N consecutive network/403/429 errors (default: 10)")
    ap.add_argument("--pilot", type=int, default=0,
                    help="Limit each enabled stage to the first N pending keys (0 = full backfill)")
    ap.add_argument("--stages", default="",
                    help="Comma-separated stages to run (subset of: fee_op,bond,industry,asset,fee_tier)")
    ap.add_argument("--include-tiered-fees", action="store_true",
                    help="Also run Stage 5 (tiered sub/purchase/redemption fees; skipped by default)")
    ap.add_argument("--no-subshares-fees", action="store_true",
                    help="In Stage 1 (fee_op), only query main_code=ts_code (skip C/E/I/Y sub-shares)")
    ap.add_argument("--retry-failed", action="store_true", help="Retry only failed keys in collect_task")
    ap.add_argument("--log-every", type=int, default=500, help="Progress log interval (default: 500)")
    args = ap.parse_args(argv)

    workers = max(1, min(args.workers, 4))
    if args.stages.strip():
        stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    else:
        stages = ["fee_op", "bond", "industry", "asset"]
        if args.include_tiered_fees:
            stages.append("fee_tier")

    day = datetime.now().strftime("%Y%m%d")
    tag = f"_pilot{args.pilot}" if args.pilot > 0 else ""
    log_path = ROOT / "logs" / f"m3_akshare_backfill_3y{tag}_{day}.log"
    summary_path = ROOT / "logs" / f"m3_akshare_backfill_3y_summary{tag}_{day}.json"
    log = _setup_logging(log_path)
    if args.workers != workers:
        log.warning("Clamped --workers from %d to %d to stay polite", args.workers, workers)

    log.info(
        "=== M3 AkShare 3y backfill start | workers=%d throttle=%.2fs (~%.2f req/s) breaker=%d pilot=%d stages=%s ===",
        workers, settings.akshare_min_interval,
        (1.0 / settings.akshare_min_interval) if settings.akshare_min_interval > 0 else 0.0,
        args.max_consecutive_failures, args.pilot, stages,
    )

    eng = get_engine()
    sse_dates = load_sse_open_dates(eng)
    main_rows, sub_codes = _load_target_universe(eng)
    log.info("Universe loaded: active non-money main_codes=%d, subshares+null=%d", len(main_rows), len(sub_codes))

    # Load existing ok keys from prior M3 tasks so we NEVER re-fetch already collected funds
    prior_fee_op_ok = (
        get_done_keys("m3_ak_fee_null_op", engine=eng)
        | get_done_keys("m3_ak_fee_top200_full", engine=eng)
        | get_done_keys("m3_ak_null_status_em", engine=eng)
    )
    prior_fee_tier_ok = get_done_keys("m3_ak_fee_top200_full", engine=eng)
    prior_bond_ok = get_done_keys("m3_ak_bond_top200", engine=eng)
    prior_ind_ok = get_done_keys("m3_ak_industry_top200", engine=eng)
    prior_asset_ok = get_done_keys("m3_ak_asset_top200", engine=eng)

    t0_all = time.time()
    summary: dict = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "config": {
            "workers": workers,
            "akshare_min_interval": settings.akshare_min_interval,
            "max_consecutive_failures": args.max_consecutive_failures,
            "pilot": args.pilot,
            "stages": stages,
            "include_subshares_fees": not args.no_subshares_fees,
        },
        "universe": {
            "active_non_money_main_codes": len(main_rows),
            "active_non_money_subshares_and_null": len(sub_codes),
        },
        "stages": {},
    }

    def _slice_pending(task: str, candidates: list[str]) -> list[str]:
        if args.pilot <= 0:
            return candidates
        done_self = get_done_keys(task, engine=eng)
        pend = [k for k in candidates if k not in done_self]
        return pend[:args.pilot]

    def _save_summary() -> None:
        summary["elapsed_s"] = round(time.time() - t0_all, 1)
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    try:
        # Stage 1: fund_fee_em 运作费用 (管理费 / 托管费 / 销售服务费 — main_codes first, then C/E sub-shares)
        if "fee_op" in stages:
            t0 = time.time()
            breaker = ConsecutiveFailureBreaker(args.max_consecutive_failures)
            all_fee_targets = [tc for tc, _ in main_rows] + ([] if args.no_subshares_fees else sub_codes)
            keys_op = [tc for tc in all_fee_targets if tc not in prior_fee_op_ok]
            keys_op_run = _slice_pending("m3_ak_bf3y_fee_op", keys_op)
            log.info("=== Stage 1 [fee_op]: candidates=%d (skipped_prior=%d) run_keys=%d ===",
                     len(keys_op), len(all_fee_targets) - len(keys_op), len(keys_op_run))

            def _do_fee_op(tc: str) -> int:
                sym = _is_valid_6digit(tc)
                if not sym:
                    return 0
                try:
                    df = akc.call("fund_fee_em", symbol=sym, indicator="运作费用")
                except Exception as exc:
                    if is_expected_empty_error(exc):
                        breaker.record_success()
                        return 0
                    breaker.record_failure(exc, stage="fee_op", key=tc)
                    raise
                breaker.record_success()
                recs = _parse_operating_fee_df(tc, df)
                if not recs:
                    return 0
                out = pd.DataFrame(recs).drop_duplicates(["ts_code", "fee_type", "cond_raw", "source"], keep="last")
                return upsert(FundFeeSchedule.__table__, out, ["ts_code", "fee_type", "cond_raw", "source"])

            res = run_resumable(
                "m3_ak_bf3y_fee_op", keys_op_run, _do_fee_op,
                workers=workers, retry_failed_only=args.retry_failed, log_every=args.log_every,
            )
            summary["stages"]["fee_op"] = {
                "elapsed_s": round(time.time() - t0, 1),
                "skipped_prior_tasks": len(all_fee_targets) - len(keys_op),
                **_compact(res),
            }
            _save_summary()

        # Stage 2: fund_portfolio_bond_hold_em (2024, 2025, 2026)
        if "bond" in stages:
            t0 = time.time()
            breaker = ConsecutiveFailureBreaker(args.max_consecutive_failures)
            raw_keys = [
                f"{tc}|{y}"
                for tc, fd in main_rows
                for y in filter_years_by_found_date(fd, REPORT_YEARS)
            ]
            skipped_found = len(main_rows) * len(REPORT_YEARS) - len(raw_keys)
            keys_bond = [k for k in raw_keys if k not in prior_bond_ok]
            keys_bond_run = _slice_pending("m3_ak_bf3y_bond", keys_bond)
            log.info("=== Stage 2 [bond]: candidates=%d (skipped_pre_found=%d, skipped_prior=%d) run_keys=%d ===",
                     len(keys_bond), skipped_found, len(raw_keys) - len(keys_bond), len(keys_bond_run))

            def _do_bond(key: str) -> int:
                tc, y = key.split("|", 1)
                sym = _is_valid_6digit(tc)
                if not sym:
                    return 0
                try:
                    df = akc.call("fund_portfolio_bond_hold_em", symbol=sym, date=y)
                except Exception as exc:
                    if is_expected_empty_error(exc):
                        breaker.record_success()
                        return 0
                    breaker.record_failure(exc, stage="bond", key=key)
                    raise
                breaker.record_success()
                if df.empty or "债券代码" not in df.columns:
                    return 0
                recs = []
                for _, r in df.iterrows():
                    q_lbl = str(r.get("季度") or "").strip()
                    ed, _ = parse_quarter_label(q_lbl)
                    bc = str(r.get("债券代码") or "").strip()
                    if ed is None or not bc:
                        continue
                    est = estimate_ann_date(ed, sse_dates, report_type="auto")
                    recs.append({
                        "ts_code": tc, "end_date": ed, "ann_date": None,
                        "ann_date_est": est, "ann_date_is_est": est is not None,
                        "bond_code": bc[:32],
                        "bond_name": (str(r.get("债券名称")).strip()[:128] if pd.notna(r.get("债券名称")) else None),
                        "nav_ratio": to_decimal(r.get("占净值比例")),
                        "mkv": to_decimal(r.get("持仓市值")),
                        "mkv_unit": "万元",
                        "rank": int(r["序号"]) if pd.notna(r.get("序号")) and str(r["序号"]).isdigit() else None,
                        "quarter_label": q_lbl[:64] if q_lbl else None,
                        "source": "akshare",
                    })
                if not recs:
                    return 0
                out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "bond_code", "source"], keep="last")
                return upsert(FundBondHolding.__table__, out, ["ts_code", "end_date", "ann_date", "bond_code", "source"])

            res = run_resumable(
                "m3_ak_bf3y_bond", keys_bond_run, _do_bond,
                workers=workers, retry_failed_only=args.retry_failed, log_every=args.log_every,
            )
            summary["stages"]["bond"] = {
                "elapsed_s": round(time.time() - t0, 1),
                "skipped_pre_found": skipped_found,
                "skipped_prior_tasks": len(raw_keys) - len(keys_bond),
                **_compact(res),
            }
            _save_summary()

        # Stage 3: fund_portfolio_industry_allocation_em (2024, 2025, 2026)
        if "industry" in stages:
            t0 = time.time()
            breaker = ConsecutiveFailureBreaker(args.max_consecutive_failures)
            raw_keys = [
                f"{tc}|{y}"
                for tc, fd in main_rows
                for y in filter_years_by_found_date(fd, REPORT_YEARS)
            ]
            skipped_found = len(main_rows) * len(REPORT_YEARS) - len(raw_keys)
            keys_ind = [k for k in raw_keys if k not in prior_ind_ok]
            keys_ind_run = _slice_pending("m3_ak_bf3y_industry", keys_ind)
            log.info("=== Stage 3 [industry]: candidates=%d (skipped_pre_found=%d, skipped_prior=%d) run_keys=%d ===",
                     len(keys_ind), skipped_found, len(raw_keys) - len(keys_ind), len(keys_ind_run))

            def _do_ind(key: str) -> int:
                tc, y = key.split("|", 1)
                sym = _is_valid_6digit(tc)
                if not sym:
                    return 0
                try:
                    df = akc.call("fund_portfolio_industry_allocation_em", symbol=sym, date=y)
                except Exception as exc:
                    if is_expected_empty_error(exc):
                        breaker.record_success()
                        return 0
                    breaker.record_failure(exc, stage="industry", key=key)
                    raise
                breaker.record_success()
                if df.empty or "行业类别" not in df.columns:
                    return 0
                recs = []
                for _, r in df.iterrows():
                    raw_dt = str(r.get("截止时间") or "").strip()
                    ind = str(r.get("行业类别") or "").strip()
                    if not (len(raw_dt) == 10 and raw_dt[4] == "-" and raw_dt[7] == "-") or not ind:
                        continue
                    if len(ind) == 10 and ind[4] == "-" and ind[7] == "-" and ind[:4].isdigit():
                        continue
                    ts = pd.to_datetime(raw_dt, format="%Y-%m-%d", errors="coerce")
                    if pd.isna(ts):
                        continue
                    nav_rat = to_decimal(r.get("占净值比例"))
                    mkv_val = to_decimal(r.get("市值"))
                    if nav_rat is None and mkv_val is None:
                        continue
                    ed = ts.date()
                    est = estimate_ann_date(ed, sse_dates, report_type="auto", non_quarter_workdays=15)
                    recs.append({
                        "ts_code": tc, "end_date": ed, "ann_date": None,
                        "ann_date_est": est, "ann_date_is_est": est is not None,
                        "industry": ind[:128],
                        "nav_ratio": nav_rat,
                        "mkv": mkv_val,
                        "mkv_unit": "万元",
                        "rank": int(r["序号"]) if pd.notna(r.get("序号")) and str(r["序号"]).isdigit() else None,
                        "source": "akshare",
                    })
                if not recs:
                    return 0
                out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "industry", "source"], keep="last")
                return upsert(FundIndustryAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "industry", "source"])

            res = run_resumable(
                "m3_ak_bf3y_industry", keys_ind_run, _do_ind,
                workers=workers, retry_failed_only=args.retry_failed, log_every=args.log_every,
            )
            summary["stages"]["industry"] = {
                "elapsed_s": round(time.time() - t0, 1),
                "skipped_pre_found": skipped_found,
                "skipped_prior_tasks": len(raw_keys) - len(keys_ind),
                **_compact(res),
            }
            _save_summary()

        # Stage 4: fund_individual_detail_hold_xq (20241231, 20250630, 20251231, 20260930)
        if "asset" in stages:
            t0 = time.time()
            breaker = ConsecutiveFailureBreaker(args.max_consecutive_failures)
            raw_keys = [
                f"{tc}|{q}"
                for tc, fd in main_rows
                for q in filter_quarters_by_found_date(fd, ASSET_QUARTERS)
            ]
            skipped_found = len(main_rows) * len(ASSET_QUARTERS) - len(raw_keys)
            keys_as = [k for k in raw_keys if k not in prior_asset_ok]
            keys_as_run = _slice_pending("m3_ak_bf3y_asset", keys_as)
            log.info("=== Stage 4 [asset]: candidates=%d (skipped_pre_found=%d, skipped_prior=%d) run_keys=%d ===",
                     len(keys_as), skipped_found, len(raw_keys) - len(keys_as), len(keys_as_run))

            def _do_asset(key: str) -> int:
                tc, ds = key.split("|", 1)
                sym = _is_valid_6digit(tc)
                if not sym:
                    return 0
                try:
                    df = akc.call("fund_individual_detail_hold_xq", symbol=sym, date=ds)
                except Exception as exc:
                    if is_expected_empty_error(exc):
                        breaker.record_success()
                        return 0
                    breaker.record_failure(exc, stage="asset", key=key)
                    raise
                breaker.record_success()
                if df.empty or "资产类型" not in df.columns:
                    return 0
                ed = date(int(ds[:4]), int(ds[4:6]), int(ds[6:8]))
                est = estimate_ann_date(ed, sse_dates, report_type="auto")
                recs = []
                for _, r in df.iterrows():
                    at = str(r.get("资产类型") or "").strip()
                    if not at:
                        continue
                    recs.append({
                        "ts_code": tc, "end_date": ed, "ann_date": None,
                        "ann_date_est": est, "ann_date_is_est": est is not None,
                        "asset_type": at[:64],
                        "ratio": to_decimal(r.get("仓位占比")),
                        "mkv": None, "mkv_unit": None,
                        "source": "akshare_xq",
                    })
                if not recs:
                    return 0
                out = pd.DataFrame(recs).drop_duplicates(["ts_code", "end_date", "ann_date", "asset_type", "source"], keep="last")
                return upsert(FundAssetAllocation.__table__, out, ["ts_code", "end_date", "ann_date", "asset_type", "source"])

            res = run_resumable(
                "m3_ak_bf3y_asset", keys_as_run, _do_asset,
                workers=workers, retry_failed_only=args.retry_failed, log_every=args.log_every,
            )
            summary["stages"]["asset"] = {
                "elapsed_s": round(time.time() - t0, 1),
                "skipped_pre_found": skipped_found,
                "skipped_prior_tasks": len(raw_keys) - len(keys_as),
                **_compact(res),
            }
            _save_summary()

        # Stage 5 (opt-in): remaining tiered fees (认购/申购前端/申购后端/赎回)
        if "fee_tier" in stages:
            t0 = time.time()
            breaker = ConsecutiveFailureBreaker(args.max_consecutive_failures)
            tier_indicators = (
                ("申购费率（前端）", "申购费_前端"),
                ("申购费率（后端）", "申购费_后端"),
                ("赎回费率", "赎回费"),
                ("认购费率", "认购费"),
            )
            keys_ft = [tc for tc, _ in main_rows if tc not in prior_fee_tier_ok]
            keys_ft_run = _slice_pending("m3_ak_bf3y_fee_tier", keys_ft)
            log.info("=== Stage 5 [fee_tier]: candidates=%d (skipped_prior=%d) run_keys=%d ===",
                     len(keys_ft), len(main_rows) - len(keys_ft), len(keys_ft_run))

            def _do_fee_tier(tc: str) -> int:
                sym = _is_valid_6digit(tc)
                if not sym:
                    return 0
                recs: list[dict] = []
                avail_inds: set[str] | None = None
                for ind, ftype in tier_indicators:
                    if avail_inds is not None and ind not in avail_inds:
                        if ind == "申购费率（前端）" and "申购费率" in avail_inds:
                            ind = "申购费率"
                        else:
                            continue
                    try:
                        df = akc.call("fund_fee_em", symbol=sym, indicator=ind)
                    except Exception as exc:
                        if is_expected_empty_error(exc):
                            breaker.record_success()
                            msg = str(exc)
                            if "可选的 indicator 有：" in msg:
                                raw_opts = msg.split("可选的 indicator 有：", 1)[1].strip()
                                avail_inds = {o.strip() for o in raw_opts.split("、") if o.strip() and o.strip() != "无"}
                                if ind == "申购费率（前端）" and "申购费率" in avail_inds:
                                    try:
                                        df_fb = akc.call("fund_fee_em", symbol=sym, indicator="申购费率")
                                        breaker.record_success()
                                        recs.extend(_parse_tiered_fee_df(tc, "申购费_前端", df_fb))
                                    except Exception as exc2:
                                        if is_expected_empty_error(exc2):
                                            breaker.record_success()
                                        else:
                                            breaker.record_failure(exc2, stage="fee_tier", key=f"{tc}:申购费率")
                                            raise
                            continue
                        breaker.record_failure(exc, stage="fee_tier", key=f"{tc}:{ind}")
                        raise
                    breaker.record_success()
                    recs.extend(_parse_tiered_fee_df(tc, ftype, df))
                if not recs:
                    return 0
                out = pd.DataFrame(recs).drop_duplicates(["ts_code", "fee_type", "cond_raw", "source"], keep="last")
                return upsert(FundFeeSchedule.__table__, out, ["ts_code", "fee_type", "cond_raw", "source"])

            res = run_resumable(
                "m3_ak_bf3y_fee_tier", keys_ft_run, _do_fee_tier,
                workers=workers, retry_failed_only=args.retry_failed, log_every=args.log_every,
            )
            summary["stages"]["fee_tier"] = {
                "elapsed_s": round(time.time() - t0, 1),
                "skipped_prior_tasks": len(main_rows) - len(keys_ft),
                **_compact(res),
            }
            _save_summary()

        # Refresh fee conflicts after operating-fee updates
        if "fee_op" in stages or args.pilot == 0:
            n_conf = detect_fee_conflicts(eng)
            summary["fee_conflict_funds"] = n_conf
            log.info("detect_fee_conflicts refreshed: fee_conflict_funds=%d", n_conf)

    except AkShareCircuitBreakerError as exc:
        log.error("ABORTED BY CIRCUIT BREAKER — 稍后重跑同一命令即可断点续传: %s", exc)
        summary["aborted"] = str(exc)
        _save_summary()
        return 20

    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    _save_summary()
    log.info("=== M3 AkShare 3y backfill DONE in %.1fs (%.2fh) -> %s ===",
             summary["elapsed_s"], summary["elapsed_s"] / 3600.0, summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
