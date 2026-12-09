"""Fund Screener entry (`HANDOFF.md` §7 M6).

Delegates directly to the unified 3-in-1 Research Workbench so screening, instant detail
inspection, and side-by-side comparison flow seamlessly on one screen without page hopping.
"""
from __future__ import annotations

from . import workbench


def render() -> None:
    """Render the unified Research Workbench (screening + live detail + comparison dock)."""
    workbench.render()
