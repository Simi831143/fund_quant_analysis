"""Shared Stage 1 financial domain constants & deterministic predicates.

Zero database, network, or UI dependencies — safely importable by `collect`, `calc`,
`dashboard`, `web`, and future Stage 2 quant strategy modules as a single source of truth.
"""
from __future__ import annotations

from datetime import date

DEFAULT_CALC_VERSION = "v1"
DEFAULT_NAV_ADJ_VERSION = "v2"

WINDOWS: tuple[str, ...] = (
    "1w", "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y", "inception",
)
SUB_YEAR_WINDOWS: frozenset[str] = frozenset({"1w", "1m", "3m", "6m"})
YEAR_PLUS_WINDOWS: frozenset[str] = frozenset({"1y", "2y", "3y", "5y"})

QUARTER_END_MMDD: frozenset[tuple[int, int]] = frozenset({
    (3, 31), (6, 30), (9, 30), (12, 31),
})

# Amortized-cost money-market & short-term wealth bond fund categories (HANDOFF §0.9 / M2 / M5)
MONEY_FUND_TYPES: frozenset[str] = frozenset({"货币型", "短期理财债券型"})
# Documented M2/M3 mislabeled short-term wealth bond operating on amortized cost
KNOWN_AMORTIZED_CODES: frozenset[str] = frozenset({"001041.OF"})


def is_money_like_fund(ts_code: str | None, fund_type: str | None) -> bool:
    """Deterministic classification for money-market / amortized-cost short-term wealth funds."""
    return (fund_type in MONEY_FUND_TYPES) or (ts_code in KNOWN_AMORTIZED_CODES)


def is_etf_feeder_name(name: str | None) -> bool:
    """True for ETF feeder funds (联接基金), whose Tushare stock holdings copy the master ETF."""
    return "联接" in (name or "")


def is_quarter_end(d: date | None) -> bool:
    """True when `d` is one of the four statutory quarterly report end dates."""
    return d is not None and (d.month, d.day) in QUARTER_END_MMDD
