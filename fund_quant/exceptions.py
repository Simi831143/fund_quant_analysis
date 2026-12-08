"""Shared exception hierarchy for fatal / non-retryable collection errors."""
from __future__ import annotations


class FatalTaskError(RuntimeError):
    """Base error that must immediately abort a resumable collection task without retrying."""


class TushareFatalError(FatalTaskError):
    """Non-retryable Tushare API error (authentication or permission failure)."""


class TushareAuthError(TushareFatalError):
    """Raised when the Tushare token is invalid or expired."""


class TusharePermissionError(TushareFatalError):
    """Raised when the current Tushare token lacks permission for the requested endpoint."""


class AkShareCircuitBreakerError(FatalTaskError):
    """Raised when consecutive network / HTTP 403 / 429 failures trip the AkShare anti-ban breaker."""
