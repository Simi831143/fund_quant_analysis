"""Milestone 5 end-to-end deterministic metrics runner.

Usage:
    python -X utf8 scripts/run_m5.py
    python -X utf8 scripts/run_m5.py --end-date 2026-12-02 --calc-version v1
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime
from pathlib import Path

from fund_quant.calc.metrics import DEFAULT_CALC_VERSION, calculate_m5_metrics_all

ROOT = Path(__file__).resolve().parent.parent


def _setup_logging(log_path: Path) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    fh = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)
    return logging.getLogger("run_m5")


def main() -> int:
    ap = argparse.ArgumentParser(description="Compute M5 deterministic fund_metrics & fund_yearly_return")
    ap.add_argument("--end-date", default=None, help="YYYY-MM-DD or YYYYMMDD snapshot date (default: max fund_nav date)")
    ap.add_argument("--calc-version", default=DEFAULT_CALC_VERSION, help="Version tag (default: v1)")
    ap.add_argument("--batch-size", type=int, default=500, help="Funds per DB batch (default: 500)")
    ap.add_argument("--skip-yearly", action="store_true", help="Skip fund_yearly_return calculation")
    ap.add_argument("--skip-peers", action="store_true", help="Skip peer rank update")
    args = ap.parse_args()

    ed: date | None = None
    if args.end_date:
        s = args.end_date.replace("-", "")
        ed = date(int(s[:4]), int(s[4:6]), int(s[6:8]))

    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m5_run_{day}.log"
    summary_path = ROOT / "logs" / f"m5_summary_{day}.json"
    log = _setup_logging(log_path)

    log.info("=== M5 metrics run start | end_date=%s calc_version=%s batch=%d ===",
             ed or "auto(max fund_nav)", args.calc_version, args.batch_size)
    summary = calculate_m5_metrics_all(
        end_date=ed,
        calc_version=args.calc_version,
        batch_size=args.batch_size,
        compute_yearly=not args.skip_yearly,
        compute_peers=not args.skip_peers,
    )
    summary["finished_at"] = datetime.now().isoformat(timespec="seconds")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log.info("M5 RUN SUCCEEDED in %.1fs | summary=%s", summary["elapsed_s"], summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
