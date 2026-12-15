"""Read-only HTTP GET route handlers for `FinBase`."""
from __future__ import annotations

from .fund import (
    api_fund_fees_dq,
    api_fund_holdings,
    api_fund_nav_history,
    api_fund_nav_history_csv,
    api_fund_overview,
    api_fund_scale_managers,
    api_fund_series,
)
from .research import (
    api_compare,
    api_compare_overlap,
    api_manager_profile,
    api_stock_holders,
)
from .screener import (
    api_export_screener_csv,
    api_meta,
    api_screener,
    api_search,
    api_sparklines,
)
from .status import api_health, api_status, api_status_dq_samples

__all__ = [
    "api_compare",
    "api_compare_overlap",
    "api_export_screener_csv",
    "api_fund_fees_dq",
    "api_fund_holdings",
    "api_fund_nav_history",
    "api_fund_nav_history_csv",
    "api_fund_overview",
    "api_fund_scale_managers",
    "api_fund_series",
    "api_health",
    "api_manager_profile",
    "api_meta",
    "api_screener",
    "api_search",
    "api_sparklines",
    "api_status",
    "api_status_dq_samples",
    "api_stock_holders",
]
