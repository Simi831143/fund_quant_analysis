"""Tushare relay client: per-API paging, truncation warnings, retry, raw archive, fetch_log."""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

import pandas as pd
import tushare as ts
from sqlalchemy import insert
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from ..config import settings
from ..db import get_engine
from ..exceptions import TushareAuthError, TushareFatalError, TusharePermissionError
from ..models import FetchLog

log = logging.getLogger(__name__)

# Empirically probed single-page limits on relay https://t.xiaodefa.top/ (2026-12-02).
# Each configured page size is <= the measured server cap so paged=True never silently truncates.
API_SERVER_CAPS: dict[str, int] = {
    "trade_cal": 15000,       # probed >= 13527 without hitting cap
    "fund_basic": 15000,      # probed exact cap = 15000
    "fund_company": 2000,     # total rows ~214
    "fund_manager": 5000,     # probed exact cap = 5000
    "fund_nav": 10500,        # probed exact cap = 10500 (by nav_date); single fund 6141 in 1 call
    "fund_div": 2000,         # conservative cap; single-day/single-fund queries << 2000
    "fund_share": 3000,       # probed exact cap = 3000
    "fund_portfolio": 8000,   # probed exact cap = 8000
    "fund_daily": 5000,       # probed exact cap = 5000
    "fund_adj": 2000,         # probed exact cap = 2000
    "index_basic": 2000,      # probed paginated cleanly at 2000 (CSI=10867)
    "index_daily": 6000,      # probed >= 6042 without hitting cap
    "index_global": 2000,     # probed >= 1739
    "shibor": 2000,           # probed exact cap = 2000
    "shibor_lpr": 2000,       # conservative cap (~250 monthly rows since 2013)
    "stock_basic": 5000,      # probed paged cleanly at 2000 (~5,929 A-shares L+D)
    "hk_basic": 2000,         # probed paged cleanly at 2000 (~3,570 HK stocks L+D)
}

API_PAGE_LIMITS: dict[str, int] = {
    "trade_cal": 10000,
    "fund_basic": 5000,
    "fund_company": 2000,
    "fund_manager": 5000,
    "fund_nav": 8000,         # < 10500 cap; verified 0 overlap across 26532 rows & 1-call per old fund
    "fund_div": 2000,
    "fund_share": 3000,
    "fund_portfolio": 8000,   # probed cap=8000; verified 0 mismatches across 10,853 paged rows (2026-12-07)
    "fund_daily": 5000,
    "fund_adj": 2000,
    "index_basic": 2000,
    "index_daily": 5000,
    "index_global": 2000,
    "shibor": 2000,
    "shibor_lpr": 2000,
    "stock_basic": 2000,
    "hk_basic": 2000,
}

DEFAULT_PAGE = 2000
SUSPICIOUS_ROUND_CAPS = frozenset({1000, 2000, 3000, 4000, 5000, 6000, 8000, 10000, 10500, 15000, 20000})
MAX_PAGES = 500

_local = threading.local()
_warned_unconfigured: set[str] = set()
_archive_lock = threading.Lock()
_archive_seq = 0

# Relay / Tushare error patterns empirically observed on https://t.xiaodefa.top/ (2026-12-03):
# - invalid token: "token不对，您传过来的是<token>请确认"
# - no permission: "请联系管理员添加此权限"
_AUTH_ERROR_PATTERNS = (
    "token不对",
    "token无效",
    "无效的token",
    "token失效",
    "token已失效",
    "token过期",
    "token已过期",
    "token错误",
    "请检查您的token",
    "抱歉，您输入的token",
    "invalid token",
    "token expired",
    "token is invalid",
    "tushare_token not set",
)
_PERM_ERROR_PATTERNS = (
    "请联系管理员添加此权限",
    "没有接口访问权限",
    "无此接口权限",
    "没有权限",
    "无权限",
    "权限不足",
    "积分不足",
)
_ECHOED_TOKEN_RE = re.compile(r"(您传过来的是)([^，。,\s]+?)(请确认)")


def redact_secret(msg: str) -> str:
    """Scrub Tushare token from error messages before logging or persisting."""
    out = msg
    tok = settings.tushare_token
    if tok:
        out = out.replace(tok, "***")
    out = _ECHOED_TOKEN_RE.sub(r"\1***\3", out)
    return out


def classify_tushare_error(exc: BaseException) -> Literal["auth", "permission"] | None:
    """Classify fatal non-retryable Tushare errors into 'auth' or 'permission'."""
    if isinstance(exc, TushareAuthError):
        return "auth"
    if isinstance(exc, TusharePermissionError):
        return "permission"
    low = str(exc).lower()
    if any(p in low for p in _AUTH_ERROR_PATTERNS):
        return "auth"
    if any(p in low for p in _PERM_ERROR_PATTERNS):
        return "permission"
    return None


def _is_retryable_tushare_error(exc: BaseException) -> bool:
    if isinstance(exc, TushareFatalError):
        return False
    if classify_tushare_error(exc) is not None:
        return False
    # Deterministic relay validation errors (e.g. offset > 100000) will never succeed on retry
    if "参数校验失败" in str(exc):
        return False
    return True


def get_page_limit(api: str) -> int:
    """Return the configured page size for `api`, warning once if unconfigured."""
    if api in API_PAGE_LIMITS:
        return API_PAGE_LIMITS[api]
    if api not in _warned_unconfigured:
        _warned_unconfigured.add(api)
        log.warning("tushare api '%s' has no configured page limit; falling back to default=%d",
                    api, DEFAULT_PAGE)
    return DEFAULT_PAGE


def _api():
    if not settings.tushare_token:
        raise RuntimeError("TUSHARE_TOKEN not set")
    p = getattr(_local, "pro", None)
    if p is None:
        p = ts.pro_api(settings.tushare_token)
        if settings.tushare_url:
            p._DataApi__http_url = settings.tushare_url
        _local.pro = p
    return p


def _raw_path(api: str, params: dict) -> Path:
    """Generate a unique timestamp+sequence archive path so repeated calls never overwrite."""
    global _archive_seq
    key = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    h = hashlib.sha1(key.encode()).hexdigest()[:12]
    now = datetime.now()
    day = now.strftime("%Y%m%d")
    ts_part = now.strftime("%H%M%S_%f")
    parent = settings.raw_dir / "tushare" / api / day
    with _archive_lock:
        _archive_seq += 1
        seq = _archive_seq
        candidate = parent / f"{h}_{ts_part}_{seq:04d}.json.gz"
        while candidate.exists():
            _archive_seq += 1
            seq = _archive_seq
            candidate = parent / f"{h}_{ts_part}_{seq:04d}.json.gz"
    return candidate


def _archive(api: str, params: dict, df: pd.DataFrame) -> Path:
    payload = {
        "api": api,
        "params": params,
        "fetched_at": datetime.now().isoformat(),
        "columns": list(df.columns),
        "data": df.astype(object).where(df.notna(), None).values.tolist(),
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    for _ in range(16):
        path = _raw_path(api, params)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "xb") as raw_f, gzip.GzipFile(fileobj=raw_f, mode="wb") as gz_f:
                gz_f.write(raw_bytes)
            return path
        except FileExistsError:
            continue
    raise RuntimeError(f"Failed to allocate unique archive file for tushare/{api}")


def _log(api, params, rows, ok, error, raw_path, elapsed_ms):
    with get_engine().begin() as c:
        c.execute(insert(FetchLog).values(
            source="tushare",
            api=api,
            params=params,
            rows=rows,
            ok=ok,
            error=error,
            raw_path=str(raw_path) if raw_path else None,
            elapsed_ms=elapsed_ms,
        ))


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2, min=2, max=60),
    retry=retry_if_exception(_is_retryable_tushare_error),
    reraise=True,
)
def _call(api: str, **params) -> pd.DataFrame:
    try:
        return _api().query(api, **params)
    except Exception as exc:
        kind = classify_tushare_error(exc)
        safe_msg = redact_secret(str(exc))
        if kind == "auth":
            raise TushareAuthError(f"Tushare token 失效 ({api}): {safe_msg}") from exc
        if kind == "permission":
            raise TusharePermissionError(f"Tushare 没有接口权限 ({api}): {safe_msg}") from exc
        raise


def query(api: str, *, paged: bool = False, page_size: int | None = None, **params) -> pd.DataFrame:
    """Call one Tushare API with per-API page sizing and truncation warnings.

    With paged=True, loops offset/limit using the API's configured page size until a short page.
    Warns if:
    - a returned page/result equals the page size (or known server cap)
    - a short page hits a suspicious round server cap below the requested limit (possible silent cap)
    """
    limit = page_size if page_size is not None else get_page_limit(api)
    server_cap = API_SERVER_CAPS.get(api)
    if paged and server_cap is not None and limit > server_cap:
        log.warning("tushare %s requested page_size=%d exceeds probed server cap=%d; capping to %d",
                    api, limit, server_cap, server_cap)
        limit = server_cap

    t0 = time.time()
    frames: list[pd.DataFrame] = []
    offset = 0
    try:
        for page_idx in range(MAX_PAGES):
            p = dict(params)
            if paged:
                p.update(offset=offset, limit=limit)
            df = _call(api, **p)
            n = len(df)
            if n:
                frames.append(df)

            if not paged:
                if n == limit or (server_cap is not None and n >= server_cap) or (
                    server_cap is None and n in SUSPICIOUS_ROUND_CAPS
                ):
                    log.warning(
                        "tushare %s (paged=False) returned %d rows (page_limit=%d, cap=%s, params=%s): "
                        "may be truncated; use paged=True",
                        api, n, limit, server_cap, params,
                    )
                break

            if n == limit:
                log.warning(
                    "tushare %s page=%d offset=%d returned exact page_size=%d rows (params=%s); "
                    "continuing to next page",
                    api, page_idx, offset, n, params,
                )
                offset += limit
                continue

            if n > limit:
                log.warning(
                    "tushare %s page=%d offset=%d returned %d > limit=%d rows (params=%s); "
                    "endpoint may ignore limit/offset",
                    api, page_idx, offset, n, limit, params,
                )
                break

            # n < limit -> short page, normally end of data.
            # Warn if n matches a round server cap (could mean server cap < configured limit).
            if n in SUSPICIOUS_ROUND_CAPS and (server_cap is None or n >= server_cap):
                log.warning(
                    "tushare %s short page=%d offset=%d returned suspicious round row count=%d "
                    "< limit=%d (params=%s); verify server single-page cap!",
                    api, page_idx, offset, n, limit, params,
                )
            break
        else:
            raise RuntimeError(f"tushare {api} exceeded MAX_PAGES={MAX_PAGES} (params={params})")

        out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if paged and len(out) == limit:
            log.warning(
                "tushare %s paged total rows=%d exactly equals page_size=%d (params=%s)",
                api, len(out), limit, params,
            )
        raw = _archive(api, params, out)
        _log(api, params, len(out), True, None, raw, int((time.time() - t0) * 1000))
        return out
    except Exception as e:
        safe_err = redact_secret(f"{type(e).__name__}: {e}")[:2000]
        _log(api, params, None, False, safe_err, None, int((time.time() - t0) * 1000))
        if isinstance(e, TushareAuthError):
            log.error("Tushare token 失效，请续期后重跑同一命令续传 (api=%s, detail=%s)", api, safe_err)
        elif isinstance(e, TusharePermissionError):
            log.error("Tushare 没有接口权限，任务中止 (api=%s, detail=%s)", api, safe_err)
        raise
