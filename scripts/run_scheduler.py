"""Convenience entry script for Milestone 7 APScheduler daemon & one-shot triggers.

Usage:
    python -X utf8 scripts/run_scheduler.py                    # start cron daemon
    python -X utf8 scripts/run_scheduler.py --list-jobs        # list configured cron triggers
    python -X utf8 scripts/run_scheduler.py --run-now daily    # run daily incremental job once
"""
from __future__ import annotations

from fund_quant.scheduler import main

if __name__ == "__main__":
    raise SystemExit(main())
