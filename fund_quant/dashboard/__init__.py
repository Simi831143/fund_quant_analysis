"""Milestone 6 read-only Streamlit + Plotly visualization dashboard (`HANDOFF.md` §7 M6).

Strict compliance with Stage 1 constraints (§0.1):
- Read-only PostgreSQL access (`default_transaction_read_only=on`).
- Zero data-collection imports or external network requests.
- Zero composite scoring, ranking models, fund-picking, prediction, or trading logic.
"""
from __future__ import annotations

__all__ = ["charts", "queries", "style", "transforms"]
