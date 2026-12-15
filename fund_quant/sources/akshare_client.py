"""AkShare scraper client: rate limit, retry, raw archive, fetch_log."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import akshare as ak
import pandas as pd
from curl_cffi import requests
from akshare.utils.cons import headers
from sqlalchemy import insert
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from ..config import settings
from ..db import get_engine
from ..models import FetchLog

_rate_lock = threading.Lock()
_last_call_ts = 0.0
_archive_lock = threading.Lock()
_archive_seq = 0


def _fund_holder_structure_individual_em(symbol: str) -> pd.DataFrame:
    """Read the holder series exposed by Eastmoney's public fund data."""
    if re.fullmatch(r"[0-9]{6}", symbol) is None:
        raise ValueError(f"Invalid Eastmoney fund code: {symbol!r}")
    response = requests.get(
        f"https://fund.eastmoney.com/pingzhongdata/{symbol}.js",
        headers=headers,
        timeout=20,
    )
    response.raise_for_status()
    code = re.search(r"""\bvar\s+fS_code\s*=\s*["']([0-9]{6})["']""", response.text)
    if code is None or code[1] != symbol:
        raise ValueError(f"Eastmoney response did not identify fund {symbol}")
    field = re.search(r"\bvar\s+Data_holderStructure\s*=\s*([^;]*);", response.text)
    if field is None:
        return pd.DataFrame()
    return pd.DataFrame({"symbol": [symbol], "holders": [json.loads(field[1])]})


def _throttle() -> None:
    """Enforce minimum interval between AkShare requests across all threads."""
    global _last_call_ts
    min_interval = settings.akshare_min_interval
    if min_interval <= 0:
        return
    with _rate_lock:
        now = time.monotonic()
        wait = _last_call_ts + min_interval - now
        if wait > 0:
            time.sleep(wait)
        _last_call_ts = time.monotonic()


def _raw_path(api: str, params: dict[str, Any]) -> Path:
    """Generate a unique timestamp+sequence archive path so repeated calls never overwrite."""
    global _archive_seq
    key = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    h = hashlib.sha1(key.encode()).hexdigest()[:12]
    now = datetime.now()
    day = now.strftime("%Y%m%d")
    ts_part = now.strftime("%H%M%S_%f")
    parent = settings.raw_dir / "akshare" / api / day
    with _archive_lock:
        _archive_seq += 1
        seq = _archive_seq
        candidate = parent / f"{h}_{ts_part}_{seq:04d}.json.gz"
        while candidate.exists():
            _archive_seq += 1
            seq = _archive_seq
            candidate = parent / f"{h}_{ts_part}_{seq:04d}.json.gz"
    return candidate


def _archive(api: str, params: dict[str, Any], df: pd.DataFrame) -> Path:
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
    raise RuntimeError(f"Failed to allocate unique archive file for akshare/{api}")


def _log(api: str, params: dict[str, Any], rows: int | None, ok: bool,
         error: str | None, raw_path: Path | None, elapsed_ms: int) -> None:
    with get_engine().begin() as c:
        c.execute(insert(FetchLog).values(
            source="akshare",
            api=api,
            params=params,
            rows=rows,
            ok=ok,
            error=error,
            raw_path=str(raw_path) if raw_path else None,
            elapsed_ms=elapsed_ms,
        ))


def _is_retryable_ak_error(exc: BaseException) -> bool:
    if isinstance(exc, (IndexError, ValueError, KeyError, AttributeError)):
        return False
    ename = type(exc).__name__
    # py_mini_racer JSParseException / JSEvalException when Eastmoney returns a 404 HTML page
    if ename.startswith("JS") or ename == "InvalidParameterError":
        return False
    # Deterministic Eastmoney "indicator absent for this fund" message
    if "没有“" in str(exc):
        return False
    return True


@retry(
    stop=stop_after_attempt(5),
    wait=wait_exponential(multiplier=2, min=2, max=60),
    retry=retry_if_exception(_is_retryable_ak_error),
    reraise=True,
)
def _invoke(api: str, **params: Any) -> pd.DataFrame:
    fn = _fund_holder_structure_individual_em if api == "fund_holder_structure_individual_em" else getattr(ak, api, None)
    if fn is None:
        raise AttributeError(f"akshare has no function '{api}'")
    _throttle()
    res = fn(**params)
    if res is None:
        return pd.DataFrame()
    if not isinstance(res, pd.DataFrame):
        return pd.DataFrame(res)
    return res


def call(api: str, **params: Any) -> pd.DataFrame:
    """Invoke an AkShare endpoint with rate limiting, retry, raw archiving, and fetch_log."""
    t0 = time.time()
    try:
        df = _invoke(api, **params)
        raw = _archive(api, params, df)
        _log(api, params, len(df), True, None, raw, int((time.time() - t0) * 1000))
        return df
    except Exception as e:
        _log(api, params, None, False, f"{type(e).__name__}: {e}"[:2000], None, int((time.time() - t0) * 1000))
        raise
