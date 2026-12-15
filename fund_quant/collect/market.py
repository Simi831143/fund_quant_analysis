"""Milestone 4 collectors & raw-archive ingestors: indices, risk-free rates & exchange fund OHLCV.

Adheres strictly to HANDOFF §0:
- Same milestone: Tushare calls run FIRST (single active Tushare task, immediate halt on
  TushareFatalError), followed by AkShare fallbacks/supplements.
- Every API call flows through `tushare_client.query` or `akshare_client.call` so raw
  `.json.gz` files and `fetch_log` entries are always retained.
- Source tables store raw upstream values verbatim (zero fabricated columns or adjustments);
  derived premium/discount & adjusted close live in `etf_premium_discount` (`calc/etf_premium.py`).
- All writes use idempotent `upsert` (`ON CONFLICT`); bulk archive ingest uses PostgreSQL `COPY`.
"""
from __future__ import annotations

import gzip
import json
import logging
import time
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..config import settings
from ..db import get_engine
from ..models import EtfDaily, IndexBasic, IndexDaily, RiskFreeRate
from ..sources import akshare_client as akc
from ..sources import tushare_client as tsc
from .checkpoint import run_resumable
from .upsert import parse_dates, upsert

log = logging.getLogger(__name__)

# Fixed M5 reference benchmarks (deterministic lookup — NO heuristic benchmark text parsing, HANDOFF §7 M5).
DEFAULT_BENCHMARKS: dict[str, tuple[str, str]] = {
    "股票型": ("000300.SH", "沪深300"),
    "混合型": ("000300.SH", "沪深300"),
    "债券型": ("CBA00101.CS", "中债-新综合财富(总值)指数"),
    "债券型_备选": ("H11009.CSI", "中证综合债"),
    "QDII_美股大盘": ("SPX", "标普500"),
    "QDII_美股科技": ("NDX", "纳斯达克100"),
    "QDII_港股": ("HSI", "恒生指数"),
    "QDII_港股科技": ("HKTECH", "恒生科技指数"),
}

# Minimum required indices from HANDOFF §7 M4
REQUIRED_DOMESTIC_INDICES: tuple[str, ...] = (
    "000300.SH",  # 沪深300
    "000905.SH",  # 中证500
    "000852.SH",  # 中证1000
    "000906.SH",  # 中证800
    "000001.SH",  # 上证指数
    "399001.SZ",  # 深证成指
    "399006.SZ",  # 创业板指
    "000016.SH",  # 上证50
)
REQUIRED_BOND_INDICES: tuple[str, ...] = (
    "CBA00101.CS",  # 中债-新综合财富(总值)指数 (ChinaBond via AkShare)
    "H11009.CSI",   # 中证综合债 (Tushare native)
    "H11001.CSI",   # 中证全债 (Tushare native)
)
REQUIRED_GLOBAL_INDICES: tuple[str, ...] = (
    "HSI",   # 恒生指数
    "SPX",   # 标普500
    "NDX",   # 纳斯达克100 (Sina via AkShare; Tushare index_global lacks NDX)
)

# Supplemental Tushare codes fetched in M4 beyond pre-archived raw_m4_* baseline
EXTRA_TUSHARE_INDEX_MARKETS: tuple[str, ...] = ("CNI",)
EXTRA_TUSHARE_INDEX_DAILY: tuple[str, ...] = ("H00300.CSI",)  # 沪深300全收益
EXTRA_TUSHARE_INDEX_GLOBAL: tuple[str, ...] = ("HKTECH", "XIN9")  # 恒生科技、富时中国A50

# Reference metadata for global / ChinaBond indices absent from Tushare `index_basic`
GLOBAL_AND_EXT_INDEX_META: list[dict] = [
    {"ts_code": "SPX", "name": "标普500", "fullname": "S&P 500 Index", "market": "GLOBAL",
     "publisher": "S&P Dow Jones Indices", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "IXIC", "name": "纳斯达克综合指数", "fullname": "NASDAQ Composite Index", "market": "GLOBAL",
     "publisher": "Nasdaq", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "DJI", "name": "道琼斯工业平均指数", "fullname": "Dow Jones Industrial Average", "market": "GLOBAL",
     "publisher": "S&P Dow Jones Indices", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "HSI", "name": "恒生指数", "fullname": "Hang Seng Index", "market": "GLOBAL",
     "publisher": "恒生指数有限公司", "category": "港股宽基", "source": "tushare"},
    {"ts_code": "HKTECH", "name": "恒生科技指数", "fullname": "Hang Seng TECH Index", "market": "GLOBAL",
     "publisher": "恒生指数有限公司", "category": "港股主题", "source": "tushare"},
    {"ts_code": "XIN9", "name": "富时中国A50指数", "fullname": "FTSE China A50 Index", "market": "GLOBAL",
     "publisher": "FTSE Russell", "category": "跨境宽基", "source": "tushare"},
    {"ts_code": "FTSE", "name": "富时100指数", "fullname": "FTSE 100 Index", "market": "GLOBAL",
     "publisher": "FTSE Russell", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "GDAXI", "name": "德国DAX指数", "fullname": "DAX Performance Index", "market": "GLOBAL",
     "publisher": "Deutsche Börse", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "FCHI", "name": "法国CAC40指数", "fullname": "CAC 40 Index", "market": "GLOBAL",
     "publisher": "Euronext", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "N225", "name": "日经225指数", "fullname": "Nikkei 225 Index", "market": "GLOBAL",
     "publisher": "日本经济新闻社", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "CSX5P", "name": "欧洲斯托克50指数", "fullname": "EURO STOXX 50 Index", "market": "GLOBAL",
     "publisher": "STOXX", "category": "海外宽基", "source": "tushare"},
    {"ts_code": "NDX", "name": "纳斯达克100指数", "fullname": "NASDAQ-100 Index", "market": "GLOBAL",
     "publisher": "Nasdaq", "category": "海外宽基", "source": "akshare"},
    {"ts_code": "CBA00101.CS", "name": "中债-新综合财富(总值)指数",
     "fullname": "ChinaBond New Aggregate Wealth (Total) Index", "market": "CBOND",
     "publisher": "中债金融估值中心有限公司", "category": "债券指数",
     "base_date": date(2001, 12, 31), "base_point": 100.0, "source": "akshare"},
]

SHIBOR_TENORS: tuple[str, ...] = ("on", "1w", "2w", "1m", "3m", "6m", "9m", "1y")
LPR_TENORS: tuple[str, ...] = ("1y", "5y")

BOND_YIELD_COL_MAP: dict[str, tuple[str, str]] = {
    "中国国债收益率2年": ("cn_gov_yield", "2y"),
    "中国国债收益率5年": ("cn_gov_yield", "5y"),
    "中国国债收益率10年": ("cn_gov_yield", "10y"),
    "中国国债收益率30年": ("cn_gov_yield", "30y"),
    "中国国债收益率10年-2年": ("cn_gov_yield", "10y_2y"),
    "美国国债收益率2年": ("us_gov_yield", "2y"),
    "美国国债收益率5年": ("us_gov_yield", "5y"),
    "美国国债收益率10年": ("us_gov_yield", "10y"),
    "美国国债收益率30年": ("us_gov_yield", "30y"),
    "美国国债收益率10年-2年": ("us_gov_yield", "10y_2y"),
}

_INDEX_BASIC_COLS = [
    "ts_code", "name", "fullname", "market", "publisher", "index_type",
    "category", "base_date", "base_point", "list_date", "weight_rule",
    "description", "exp_date", "source",
]
_INDEX_DAILY_COLS = [
    "ts_code", "trade_date", "open", "high", "low", "close", "pre_close",
    "change", "pct_chg", "swing", "vol", "amount", "vol_unit", "amount_unit",
    "api", "source",
]
_ETF_QUOTE_COLS = [
    "pre_close", "open", "high", "low", "close", "change", "pct_chg", "vol", "amount",
]
_ETF_DAILY_COLS = ["ts_code", "trade_date", *_ETF_QUOTE_COLS, "adj_factor", "has_quote", "source"]


def read_raw_archive(path: Path) -> tuple[dict, pd.DataFrame]:
    """Read a split-JSON `.json.gz` archive saved by `tushare_client` or `akshare_client`."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        obj = json.load(fh)
    cols = obj.get("columns") or []
    data = obj.get("data") or []
    meta = {
        "api": obj.get("api"),
        "params": obj.get("params") or {},
        "fetched_at": str(obj.get("fetched_at") or ""),
        "path": str(path),
    }
    if not data or not cols:
        return meta, pd.DataFrame(columns=cols)
    return meta, pd.DataFrame(data, columns=cols)


def _find_latest_ak_archive(
    api: str,
    match_params: dict,
    *,
    raw_dir: Path | None = None,
) -> Path | None:
    root = (raw_dir or settings.raw_dir) / "akshare" / api
    if not root.exists():
        return None
    best: tuple[str, Path] | None = None
    for p in sorted(root.rglob("*.json.gz")):
        try:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                obj = json.load(fh)
        except Exception:
            continue
        if (obj.get("params") or {}) == match_params and (obj.get("data") or []):
            fa = str(obj.get("fetched_at") or p.name)
            if best is None or fa > best[0]:
                best = (fa, p)
    return best[1] if best else None


def _coerce_numeric_cols(df: pd.DataFrame, cols: Iterable[str]) -> pd.DataFrame:
    df = df.copy()
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


# ---------------------------------------------------------------------
# Pure DataFrame normalizers (offline unit-testable)
# ---------------------------------------------------------------------


def _filter_valid_ts_code(df: pd.DataFrame) -> pd.DataFrame:
    """Drop NULL/NaN/blank `ts_code` rows safely under pandas 3.x `str` dtype."""
    out = df[df["ts_code"].notna()].copy()
    if out.empty:
        return out
    out["ts_code"] = out["ts_code"].astype(str).str.strip()
    return out[
        out["ts_code"].notna()
        & out["ts_code"].ne("")
        & out["ts_code"].ne("None")
        & out["ts_code"].ne("nan")
    ]


def normalize_index_basic_df(df: pd.DataFrame, *, source: str = "tushare") -> pd.DataFrame:
    """Normalize Tushare `index_basic` response into `IndexBasic` column layout."""
    if df.empty or "ts_code" not in df.columns:
        return pd.DataFrame(columns=_INDEX_BASIC_COLS)
    out = _filter_valid_ts_code(df)
    if "desc" in out.columns and "description" not in out.columns:
        out = out.rename(columns={"desc": "description"})
    out = parse_dates(out, ["base_date", "list_date", "exp_date"], fmt="%Y%m%d")
    out = _coerce_numeric_cols(out, ["base_point"])
    out["source"] = source
    for c in _INDEX_BASIC_COLS:
        if c not in out.columns:
            out[c] = None
    out = out[_INDEX_BASIC_COLS].drop_duplicates(["ts_code"], keep="last").reset_index(drop=True)
    return out


def normalize_index_daily_df(
    df: pd.DataFrame,
    *,
    api: str = "index_daily",
    source: str = "tushare",
    vol_unit: str | None = "手",
    amount_unit: str | None = "千元",
) -> pd.DataFrame:
    """Normalize Tushare `index_daily` or `index_global` response into `IndexDaily` columns."""
    if df.empty or "ts_code" not in df.columns or "trade_date" not in df.columns:
        return pd.DataFrame(columns=_INDEX_DAILY_COLS)
    out = _filter_valid_ts_code(df)
    out = parse_dates(out, ["trade_date"], fmt="%Y%m%d")
    out = out[out["trade_date"].notna()]
    num_cols = ["open", "high", "low", "close", "pre_close", "change", "pct_chg", "swing", "vol", "amount"]
    out = _coerce_numeric_cols(out, num_cols)
    out["vol_unit"] = vol_unit
    out["amount_unit"] = amount_unit
    out["api"] = api
    out["source"] = source
    for c in _INDEX_DAILY_COLS:
        if c not in out.columns:
            out[c] = None
    out = out[_INDEX_DAILY_COLS].drop_duplicates(["ts_code", "trade_date"], keep="last").reset_index(drop=True)
    return out


def normalize_index_global_df(df: pd.DataFrame, *, source: str = "tushare") -> pd.DataFrame:
    """Normalize Tushare `index_global` response (no `amount`, carries `swing`)."""
    return normalize_index_daily_df(
        df, api="index_global", source=source, vol_unit=None, amount_unit=None,
    )


def normalize_sina_us_index_df(df: pd.DataFrame, *, ts_code: str = "NDX") -> pd.DataFrame:
    """Normalize AkShare `index_us_daily_sina` response into `IndexDaily` columns (raw only)."""
    if df.empty or "date" not in df.columns or "close" not in df.columns:
        return pd.DataFrame(columns=_INDEX_DAILY_COLS)
    out = df.copy().rename(columns={"date": "trade_date", "volume": "vol"})
    out["ts_code"] = ts_code
    out = parse_dates(out, ["trade_date"], fmt=None)
    out = out[out["trade_date"].notna()]
    out = _coerce_numeric_cols(out, ["open", "high", "low", "close", "vol", "amount"])
    out["vol_unit"] = "股"
    out["amount_unit"] = "美元"
    out["api"] = "index_us_daily_sina"
    out["source"] = "akshare"
    for c in _INDEX_DAILY_COLS:
        if c not in out.columns:
            out[c] = None
    out = out[_INDEX_DAILY_COLS].drop_duplicates(["ts_code", "trade_date"], keep="last").reset_index(drop=True)
    return out


def normalize_cbond_index_df(df: pd.DataFrame, *, ts_code: str = "CBA00101.CS") -> pd.DataFrame:
    """Normalize AkShare `bond_new_composite_index_cbond` (`date`, `value`) into `IndexDaily`."""
    if df.empty or "date" not in df.columns or "value" not in df.columns:
        return pd.DataFrame(columns=_INDEX_DAILY_COLS)
    out = df.copy().rename(columns={"date": "trade_date", "value": "close"})
    out["ts_code"] = ts_code
    out = parse_dates(out, ["trade_date"], fmt=None)
    out = _coerce_numeric_cols(out, ["close"])
    out = out[out["trade_date"].notna() & out["close"].notna()]
    out["vol_unit"] = None
    out["amount_unit"] = None
    out["api"] = "bond_new_composite_index_cbond"
    out["source"] = "akshare"
    for c in _INDEX_DAILY_COLS:
        if c not in out.columns:
            out[c] = None
    out = out[_INDEX_DAILY_COLS].drop_duplicates(["ts_code", "trade_date"], keep="last").reset_index(drop=True)
    return out


def _melt_rate_table(
    df: pd.DataFrame,
    *,
    date_col: str,
    date_fmt: str | None,
    col_map: dict[str, tuple[str, str]],
    source: str,
) -> pd.DataFrame:
    cols_out = ["rate_date", "rate_type", "tenor", "source", "rate"]
    if df.empty or date_col not in df.columns:
        return pd.DataFrame(columns=cols_out)
    present = [c for c in col_map if c in df.columns]
    if not present:
        return pd.DataFrame(columns=cols_out)
    work = df[[date_col, *present]].copy()
    work = parse_dates(work, [date_col], fmt=date_fmt)
    work = work[work[date_col].notna()]
    for c in present:
        work[c] = pd.to_numeric(work[c], errors="coerce")
    melted = work.melt(id_vars=[date_col], value_vars=present, var_name="_col", value_name="rate")
    melted = melted[melted["rate"].notna()].copy()
    if melted.empty:
        return pd.DataFrame(columns=cols_out)
    melted["rate_date"] = melted[date_col]
    melted["rate_type"] = melted["_col"].map(lambda k: col_map[k][0])
    melted["tenor"] = melted["_col"].map(lambda k: col_map[k][1])
    melted["source"] = source
    out = melted[cols_out].drop_duplicates(
        ["rate_date", "rate_type", "tenor", "source"], keep="last"
    ).reset_index(drop=True)
    return out


def normalize_shibor_df(df: pd.DataFrame, *, source: str = "tushare") -> pd.DataFrame:
    """Melt wide Tushare `shibor` (`date, on..1y`) into long `RiskFreeRate` rows."""
    cmap = {t: ("shibor", t) for t in SHIBOR_TENORS}
    return _melt_rate_table(df, date_col="date", date_fmt="%Y%m%d", col_map=cmap, source=source)


def normalize_shibor_lpr_df(df: pd.DataFrame, *, source: str = "tushare") -> pd.DataFrame:
    """Melt wide Tushare `shibor_lpr` (`date, 1y, 5y`) into long `RiskFreeRate` rows."""
    cmap = {t: ("lpr", t) for t in LPR_TENORS}
    return _melt_rate_table(df, date_col="date", date_fmt="%Y%m%d", col_map=cmap, source=source)


def normalize_bond_zh_us_yield_df(df: pd.DataFrame, *, source: str = "akshare") -> pd.DataFrame:
    """Melt AkShare `bond_zh_us_yield_em` wide curve into long `cn_gov_yield` / `us_gov_yield` rows."""
    return _melt_rate_table(
        df, date_col="日期", date_fmt=None, col_map=BOND_YIELD_COL_MAP, source=source,
    )


def merge_fund_daily_and_adj(
    daily_df: pd.DataFrame | None,
    adj_df: pd.DataFrame | None,
    *,
    source: str = "tushare",
) -> pd.DataFrame:
    """Outer-join `fund_daily` OHLCV and `fund_adj` `adj_factor` on `(ts_code, trade_date)`.

    Preserves suspended / zero-trade days where `fund_adj` exists without a quote bar
    (`has_quote=False`), as well as any quote days missing `adj_factor` (`adj_factor=None`).
    """
    has_d = daily_df is not None and not daily_df.empty and {"ts_code", "trade_date"}.issubset(daily_df.columns)
    has_a = adj_df is not None and not adj_df.empty and {"ts_code", "trade_date"}.issubset(adj_df.columns)
    if not has_d and not has_a:
        return pd.DataFrame(columns=_ETF_DAILY_COLS)

    d_clean = None
    if has_d:
        d_clean = _filter_valid_ts_code(daily_df)
        d_clean = parse_dates(d_clean, ["trade_date"], fmt="%Y%m%d")
        d_clean = d_clean[d_clean["trade_date"].notna()]
        for c in _ETF_QUOTE_COLS:
            if c not in d_clean.columns:
                d_clean[c] = None
        d_clean = _coerce_numeric_cols(d_clean, _ETF_QUOTE_COLS)
        d_clean = d_clean[["ts_code", "trade_date", *_ETF_QUOTE_COLS]].drop_duplicates(
            ["ts_code", "trade_date"], keep="last"
        )
        if d_clean.empty:
            d_clean = None

    a_clean = None
    if has_a:
        a_clean = _filter_valid_ts_code(adj_df)
        a_clean = parse_dates(a_clean, ["trade_date"], fmt="%Y%m%d")
        a_clean = a_clean[a_clean["trade_date"].notna()]
        if "adj_factor" not in a_clean.columns:
            a_clean["adj_factor"] = None
        a_clean = _coerce_numeric_cols(a_clean, ["adj_factor"])
        a_clean = a_clean[["ts_code", "trade_date", "adj_factor"]].drop_duplicates(
            ["ts_code", "trade_date"], keep="last"
        )
        if a_clean.empty:
            a_clean = None

    if d_clean is None and a_clean is None:
        return pd.DataFrame(columns=_ETF_DAILY_COLS)
    if d_clean is not None and a_clean is not None:
        merged = d_clean.merge(a_clean, on=["ts_code", "trade_date"], how="outer")
    elif d_clean is not None:
        merged = d_clean.copy()
        merged["adj_factor"] = None
    else:
        merged = a_clean.copy()
        for c in _ETF_QUOTE_COLS:
            merged[c] = None

    merged["has_quote"] = merged["close"].notna()
    merged["source"] = source
    merged = merged[_ETF_DAILY_COLS].sort_values(["ts_code", "trade_date"]).reset_index(drop=True)
    return merged


# ---------------------------------------------------------------------
# Local raw-archive bulk ingestors (zero network calls, idempotent)
# ---------------------------------------------------------------------


def seed_global_ext_index_basic(*, engine: Engine | None = None) -> int:
    """Upsert deterministic metadata rows for global / ChinaBond indices absent from Tushare `index_basic`."""
    df = pd.DataFrame(GLOBAL_AND_EXT_INDEX_META)
    for c in _INDEX_BASIC_COLS:
        if c not in df.columns:
            df[c] = None
    df = df[_INDEX_BASIC_COLS]
    eng = engine or get_engine()
    with eng.begin() as conn:
        n = upsert(IndexBasic.__table__, df, ["ts_code"], conn=conn)
    log.info("seed_global_ext_index_basic: upserted %d reference rows", n)
    return n


def ingest_index_basic_from_raw(
    *,
    raw_dir: Path | None = None,
    engine: Engine | None = None,
) -> dict:
    """Ingest all archived `tushare/index_basic/*.json.gz` files + global/cbond metadata."""
    root = (raw_dir or settings.raw_dir) / "tushare" / "index_basic"
    files = sorted(root.rglob("*.json.gz")) if root.exists() else []
    frames: list[tuple[str, pd.DataFrame]] = []
    skipped_limited = 0
    for p in files:
        meta, df = read_raw_archive(p)
        if df.empty:
            continue
        # Skip tiny probe calls with explicit small limit (e.g. limit=20) when full market exists
        lim = meta["params"].get("limit")
        if lim is not None and int(lim) < 500 and len(df) == int(lim):
            skipped_limited += 1
            continue
        frames.append((meta["fetched_at"], normalize_index_basic_df(df, source="tushare")))

    frames.sort(key=lambda x: x[0])
    eng = engine or get_engine()
    ts_rows = 0
    if frames:
        combined = pd.concat([f for _, f in frames], ignore_index=True)
        combined = combined.drop_duplicates(["ts_code"], keep="last").reset_index(drop=True)
        with eng.begin() as conn:
            ts_rows = upsert(IndexBasic.__table__, combined, ["ts_code"], conn=conn)
    ext_rows = seed_global_ext_index_basic(engine=eng)
    res = {
        "files_seen": len(files),
        "files_skipped_probe_limit": skipped_limited,
        "tushare_rows": ts_rows,
        "global_ext_rows": ext_rows,
    }
    log.info("ingest_index_basic_from_raw done: %s", res)
    return res


def ingest_index_daily_from_raw(
    *,
    raw_dir: Path | None = None,
    engine: Engine | None = None,
) -> dict:
    """Ingest all archived `tushare/index_daily` and `tushare/index_global` `.json.gz` files."""
    base = (raw_dir or settings.raw_dir) / "tushare"
    eng = engine or get_engine()
    counts: dict[str, int] = {}

    for api, normalizer in (
        ("index_daily", lambda d: normalize_index_daily_df(d, api="index_daily", source="tushare", vol_unit="手", amount_unit="千元")),
        ("index_global", lambda d: normalize_index_global_df(d, source="tushare")),
    ):
        d = base / api
        files = sorted(d.rglob("*.json.gz")) if d.exists() else []
        loaded: list[tuple[str, pd.DataFrame]] = []
        for p in files:
            meta, df = read_raw_archive(p)
            if df.empty:
                continue
            norm = normalizer(df)
            if not norm.empty:
                loaded.append((meta["fetched_at"], norm))
        loaded.sort(key=lambda x: x[0])
        if loaded:
            combined = pd.concat([f for _, f in loaded], ignore_index=True)
            combined = combined.drop_duplicates(["ts_code", "trade_date"], keep="last").reset_index(drop=True)
            with eng.begin() as conn:
                n = upsert(IndexDaily.__table__, combined, ["ts_code", "trade_date"], conn=conn)
            counts[f"{api}_files"] = len(files)
            counts[f"{api}_codes"] = int(combined["ts_code"].nunique())
            counts[f"{api}_rows"] = n
        else:
            counts[f"{api}_files"] = len(files)
            counts[f"{api}_codes"] = 0
            counts[f"{api}_rows"] = 0

    log.info("ingest_index_daily_from_raw done: %s", counts)
    return counts


def ingest_shibor_from_raw(
    *,
    raw_dir: Path | None = None,
    engine: Engine | None = None,
) -> dict:
    """Ingest archived `tushare/shibor` and `tushare/shibor_lpr` `.json.gz` files into `risk_free_rate`."""
    base = (raw_dir or settings.raw_dir) / "tushare"
    eng = engine or get_engine()
    out: dict[str, int] = {}
    for api, normalizer in (
        ("shibor", normalize_shibor_df),
        ("shibor_lpr", normalize_shibor_lpr_df),
    ):
        d = base / api
        files = sorted(d.rglob("*.json.gz")) if d.exists() else []
        loaded: list[tuple[str, pd.DataFrame]] = []
        for p in files:
            meta, df = read_raw_archive(p)
            if df.empty:
                continue
            norm = normalizer(df, source="tushare")
            if not norm.empty:
                loaded.append((meta["fetched_at"], norm))
        loaded.sort(key=lambda x: x[0])
        if loaded:
            combined = pd.concat([f for _, f in loaded], ignore_index=True)
            combined = combined.drop_duplicates(
                ["rate_date", "rate_type", "tenor", "source"], keep="last"
            ).reset_index(drop=True)
            with eng.begin() as conn:
                n = upsert(
                    RiskFreeRate.__table__, combined,
                    ["rate_date", "rate_type", "tenor", "source"], conn=conn,
                )
            out[f"{api}_files"] = len(files)
            out[f"{api}_rows"] = n
        else:
            out[f"{api}_files"] = len(files)
            out[f"{api}_rows"] = 0
    log.info("ingest_shibor_from_raw done: %s", out)
    return out


def ingest_etf_daily_from_raw(
    *,
    raw_dir: Path | None = None,
    batch_funds: int = 200,
    engine: Engine | None = None,
) -> dict:
    """Bulk-ingest all per-fund `tushare/fund_daily` + `tushare/fund_adj` raw archives into `etf_daily`.

    Per-`ts_code` files are paired and outer-joined in memory in batches of `batch_funds`, then
    sent via PostgreSQL `COPY` upsert (`ON CONFLICT (ts_code, trade_date)`). Single-date probe
    files (with `trade_date` param rather than `ts_code`) are skipped during full archive load so
    truncated `limit=` probe responses never overwrite full per-fund histories.
    """
    t0 = time.time()
    base = (raw_dir or settings.raw_dir) / "tushare"
    fd_files = sorted((base / "fund_daily").rglob("*.json.gz")) if (base / "fund_daily").exists() else []
    fa_files = sorted((base / "fund_adj").rglob("*.json.gz")) if (base / "fund_adj").exists() else []

    daily_by_code: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    adj_by_code: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    skipped_daily_non_code = 0
    skipped_adj_non_code = 0

    for p in fd_files:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        params = obj.get("params") or {}
        tc = params.get("ts_code")
        if tc and "trade_date" not in params:
            daily_by_code[str(tc).strip()].append((str(obj.get("fetched_at") or ""), p))
        else:
            skipped_daily_non_code += 1

    for p in fa_files:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            obj = json.load(fh)
        params = obj.get("params") or {}
        tc = params.get("ts_code")
        if tc and "trade_date" not in params:
            adj_by_code[str(tc).strip()].append((str(obj.get("fetched_at") or ""), p))
        else:
            skipped_adj_non_code += 1

    all_codes = sorted(set(daily_by_code) | set(adj_by_code))
    eng = engine or get_engine()
    total_sent = 0
    total_with_quote = 0
    total_adj_only = 0
    total_quote_missing_adj = 0
    non_empty_funds = 0

    buf: list[pd.DataFrame] = []

    def _flush() -> None:
        nonlocal total_sent, buf
        if not buf:
            return
        chunk_df = pd.concat(buf, ignore_index=True)
        chunk_df = chunk_df.drop_duplicates(["ts_code", "trade_date"], keep="last").reset_index(drop=True)
        with eng.begin() as conn:
            total_sent += upsert(EtfDaily.__table__, chunk_df, ["ts_code", "trade_date"], conn=conn)
        buf = []

    for idx, tc in enumerate(all_codes, 1):
        d_parts: list[pd.DataFrame] = []
        for _, p in sorted(daily_by_code.get(tc, []), key=lambda x: x[0]):
            _, df = read_raw_archive(p)
            if not df.empty:
                d_parts.append(df)
        a_parts: list[pd.DataFrame] = []
        for _, p in sorted(adj_by_code.get(tc, []), key=lambda x: x[0]):
            _, df = read_raw_archive(p)
            if not df.empty:
                a_parts.append(df)

        d_df = pd.concat(d_parts, ignore_index=True) if d_parts else None
        a_df = pd.concat(a_parts, ignore_index=True) if a_parts else None
        merged = merge_fund_daily_and_adj(d_df, a_df, source="tushare")
        if not merged.empty:
            non_empty_funds += 1
            q_cnt = int(merged["has_quote"].sum())
            total_with_quote += q_cnt
            total_adj_only += int((~merged["has_quote"]).sum())
            total_quote_missing_adj += int((merged["has_quote"] & merged["adj_factor"].isna()).sum())
            buf.append(merged)

        if len(buf) >= batch_funds:
            _flush()
        if idx % 500 == 0 or idx == len(all_codes):
            _flush()
            log.info(
                "ingest_etf_daily_from_raw progress %d/%d funds | non_empty=%d sent=%d quote=%d adj_only=%d (%.1fs)",
                idx, len(all_codes), non_empty_funds, total_sent, total_with_quote,
                total_adj_only, time.time() - t0,
            )

    _flush()
    res = {
        "codes_indexed": len(all_codes),
        "non_empty_funds": non_empty_funds,
        "daily_files_total": len(fd_files),
        "adj_files_total": len(fa_files),
        "skipped_daily_non_code_files": skipped_daily_non_code,
        "skipped_adj_non_code_files": skipped_adj_non_code,
        "rows_sent": total_sent,
        "rows_with_quote": total_with_quote,
        "rows_adj_only": total_adj_only,
        "rows_quote_missing_adj": total_quote_missing_adj,
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("ingest_etf_daily_from_raw done: %s", res)
    return res


# ---------------------------------------------------------------------
# Live Tushare collectors (supplemental + reusable M7 incremental)
# ---------------------------------------------------------------------


def collect_index_basic_markets(
    markets: Iterable[str] = EXTRA_TUSHARE_INDEX_MARKETS,
    *,
    task_name: str = "m4_index_basic_supp",
    retry_failed_only: bool = False,
    force: bool = False,
    workers: int = 1,
) -> dict:
    """Fetch additional Tushare `index_basic` markets (e.g. `CNI`) and upsert."""
    keys = [m.strip() for m in markets if m.strip()]

    def _one(mkt: str) -> int:
        df = tsc.query("index_basic", paged=True, market=mkt)
        norm = normalize_index_basic_df(df, source="tushare")
        if norm.empty:
            return 0
        return upsert(IndexBasic.__table__, norm, ["ts_code"])

    return run_resumable(
        task_name, keys, _one,
        workers=min(workers, settings.tushare_workers),
        retry_failed_only=retry_failed_only, force=force, log_every=5,
    )


def collect_index_daily_codes(
    codes: Iterable[str] = EXTRA_TUSHARE_INDEX_DAILY,
    *,
    start_date: str = "19900101",
    end_date: str | None = None,
    task_name: str = "m4_index_daily_supp",
    retry_failed_only: bool = False,
    force: bool = False,
    workers: int = 1,
) -> dict:
    """Fetch Tushare `index_daily` series and upsert into `index_daily`."""
    keys = [c.strip() for c in codes if c.strip()]

    def _one(tc: str) -> int:
        kw: dict = {"ts_code": tc, "start_date": start_date}
        if end_date:
            kw["end_date"] = end_date
        df = tsc.query("index_daily", paged=True, **kw)
        norm = normalize_index_daily_df(df, api="index_daily", source="tushare", vol_unit="手", amount_unit="千元")
        if norm.empty:
            return 0
        return upsert(IndexDaily.__table__, norm, ["ts_code", "trade_date"])

    return run_resumable(
        task_name, keys, _one,
        workers=min(workers, settings.tushare_workers),
        retry_failed_only=retry_failed_only, force=force, log_every=10,
    )


def collect_index_global_codes(
    codes: Iterable[str] = EXTRA_TUSHARE_INDEX_GLOBAL,
    *,
    start_date: str = "19900101",
    end_date: str | None = None,
    task_name: str = "m4_index_global_supp",
    retry_failed_only: bool = False,
    force: bool = False,
    workers: int = 1,
) -> dict:
    """Fetch Tushare `index_global` series (e.g. `HKTECH`, `XIN9`) and upsert into `index_daily`."""
    keys = [c.strip() for c in codes if c.strip()]

    def _one(tc: str) -> int:
        kw: dict = {"ts_code": tc, "start_date": start_date}
        if end_date:
            kw["end_date"] = end_date
        df = tsc.query("index_global", paged=True, **kw)
        norm = normalize_index_global_df(df, source="tushare")
        if norm.empty:
            return 0
        return upsert(IndexDaily.__table__, norm, ["ts_code", "trade_date"])

    return run_resumable(
        task_name, keys, _one,
        workers=min(workers, settings.tushare_workers),
        retry_failed_only=retry_failed_only, force=force, log_every=10,
    )


def collect_shibor(
    *,
    start_date: str = "20060101",
    end_date: str | None = None,
    task_name: str = "m4_shibor_inc",
    force: bool = False,
) -> dict:
    """Fetch Tushare `shibor` and upsert long-format rows into `risk_free_rate`."""
    key = f"{start_date}_{end_date or 'latest'}"

    def _one(_k: str) -> int:
        kw: dict = {"start_date": start_date}
        if end_date:
            kw["end_date"] = end_date
        df = tsc.query("shibor", paged=True, **kw)
        norm = normalize_shibor_df(df, source="tushare")
        if norm.empty:
            return 0
        return upsert(RiskFreeRate.__table__, norm, ["rate_date", "rate_type", "tenor", "source"])

    return run_resumable(task_name, [key], _one, workers=1, force=force, log_every=1)


def collect_shibor_lpr(
    *,
    start_date: str = "20130101",
    end_date: str | None = None,
    task_name: str = "m4_shibor_lpr",
    force: bool = False,
) -> dict:
    """Fetch Tushare `shibor_lpr` (1Y/5Y) full history and upsert into `risk_free_rate`."""
    key = f"{start_date}_{end_date or 'latest'}"

    def _one(_k: str) -> int:
        kw: dict = {"start_date": start_date}
        if end_date:
            kw["end_date"] = end_date
        df = tsc.query("shibor_lpr", paged=True, **kw)
        norm = normalize_shibor_lpr_df(df, source="tushare")
        if norm.empty:
            return 0
        return upsert(RiskFreeRate.__table__, norm, ["rate_date", "rate_type", "tenor", "source"])

    return run_resumable(task_name, [key], _one, workers=1, force=force, log_every=1)


def collect_etf_daily_by_date(
    dates: Iterable[str],
    *,
    task_name: str = "m4_etf_daily_by_date",
    retry_failed_only: bool = False,
    force: bool = False,
    workers: int = 1,
) -> dict:
    """Reusable daily incremental collector (M7): fetch `fund_daily` + `fund_adj` (`paged=True`) by `trade_date`.

    Note: `fund_adj` hits the 2,000-row relay single-page cap on active days (~2,300 rows), so
    `paged=True` is mandatory to prevent silent truncation (HANDOFF §6.1).
    """
    keys = [d.strip() for d in dates if d.strip()]

    def _one(ds: str) -> int:
        df_daily = tsc.query("fund_daily", paged=True, trade_date=ds)
        df_adj = tsc.query("fund_adj", paged=True, trade_date=ds)
        d_norm = merge_fund_daily_and_adj(df_daily, None, source="tushare")
        a_norm = merge_fund_daily_and_adj(None, df_adj, source="tushare")
        if d_norm.empty and a_norm.empty:
            return 0
        # Upsert quote columns and adj_factor separately in one transaction so a partial-day
        # publish on either endpoint can NEVER overwrite an individual fund's existing column with NULL.
        seen_keys: set[tuple] = set()
        with get_engine().begin() as conn:
            if not d_norm.empty:
                d_part = d_norm.drop(columns=["adj_factor"])
                upsert(EtfDaily.__table__, d_part, ["ts_code", "trade_date"], conn=conn)
                seen_keys.update(zip(d_part["ts_code"], d_part["trade_date"]))
            if not a_norm.empty:
                a_part = a_norm[["ts_code", "trade_date", "adj_factor", "source"]]
                upsert(EtfDaily.__table__, a_part, ["ts_code", "trade_date"], conn=conn)
                seen_keys.update(zip(a_part["ts_code"], a_part["trade_date"]))
        return len(seen_keys)

    return run_resumable(
        task_name, keys, _one,
        workers=min(workers, settings.tushare_workers),
        retry_failed_only=retry_failed_only, force=force, log_every=20,
    )


def backfill_missing_etf_adj_factors(
    *,
    min_date: str | None = None,
    workers: int = 4,
    task_name: str = "m7_repair_etf_adj_codes",
    force: bool = False,
    engine: Engine | None = None,
) -> dict:
    """Backfill Tushare `fund_adj` (`paged=True`) by `ts_code` for ETFs with NULL `adj_factor`.

    Upserts only `(ts_code, trade_date, adj_factor, source)` so existing OHLCV / `has_quote`
    columns are never overwritten.
    """
    eng = engine or get_engine()
    where = "WHERE has_quote = true AND adj_factor IS NULL"
    params: dict = {}
    if min_date:
        where += " AND trade_date >= :min_d"
        params["min_d"] = min_date
    with eng.connect() as conn:
        codes = [
            str(r[0]) for r in conn.execute(
                text(f"SELECT DISTINCT ts_code FROM etf_daily {where} ORDER BY ts_code"),
                params,
            ).fetchall()
        ]
    if not codes:
        return {"task": task_name, "total": 0, "skipped": 0, "attempted": 0, "ok": 0, "failed_count": 0, "failed": [], "rows": 0}

    def _one(code: str) -> int:
        kw: dict = {"ts_code": code}
        if min_date:
            kw["start_date"] = min_date.replace("-", "")
        df_adj = tsc.query("fund_adj", paged=True, **kw)
        a_norm = merge_fund_daily_and_adj(None, df_adj, source="tushare")
        if a_norm.empty:
            return 0
        a_part = a_norm[["ts_code", "trade_date", "adj_factor", "source"]]
        with eng.begin() as conn:
            return upsert(EtfDaily.__table__, a_part, ["ts_code", "trade_date"], conn=conn)

    return run_resumable(
        task_name, codes, _one,
        workers=min(workers, settings.tushare_workers),
        force=force, log_every=20,
    )


# ---------------------------------------------------------------------
# AkShare supplemental collectors (run strictly AFTER Tushare, §0.7)
# ---------------------------------------------------------------------


def collect_ak_gov_yield_curve(
    *,
    start_date: str = "19901219",
    use_cached_raw: bool = True,
    force: bool = False,
    task_name: str = "m4_ak_gov_yield",
) -> dict:
    """Fetch China & US sovereign yield curves (2Y/5Y/10Y/30Y + 10Y-2Y) via `bond_zh_us_yield_em`."""
    key = f"start_{start_date}"

    def _one(_k: str) -> int:
        cached = _find_latest_ak_archive("bond_zh_us_yield_em", {"start_date": start_date}) if use_cached_raw and not force else None
        if cached is not None:
            log.info("Reusing cached AkShare archive: %s", cached)
            _, df = read_raw_archive(cached)
        else:
            df = akc.call("bond_zh_us_yield_em", start_date=start_date)
        norm = normalize_bond_zh_us_yield_df(df, source="akshare")
        if norm.empty:
            return 0
        return upsert(RiskFreeRate.__table__, norm, ["rate_date", "rate_type", "tenor", "source"])

    return run_resumable(task_name, [key], _one, workers=1, force=force, log_every=1)


def collect_ak_cbond_new_composite(
    *,
    use_cached_raw: bool = True,
    force: bool = False,
    task_name: str = "m4_ak_cbond_new_comp",
) -> dict:
    """Ingest ChinaBond New Aggregate Wealth (Total) Index `CBA00101.CS` via `bond_new_composite_index_cbond`."""
    params = {"indicator": "财富", "period": "总值"}

    def _one(_k: str) -> int:
        cached = _find_latest_ak_archive("bond_new_composite_index_cbond", params) if use_cached_raw and not force else None
        if cached is not None:
            log.info("Reusing cached AkShare archive: %s", cached)
            _, df = read_raw_archive(cached)
        else:
            df = akc.call("bond_new_composite_index_cbond", **params)
        norm = normalize_cbond_index_df(df, ts_code="CBA00101.CS")
        if norm.empty:
            return 0
        return upsert(IndexDaily.__table__, norm, ["ts_code", "trade_date"])

    return run_resumable(task_name, ["CBA00101.CS"], _one, workers=1, force=force, log_every=1)


def collect_ak_ndx_sina(
    *,
    use_cached_raw: bool = True,
    force: bool = False,
    task_name: str = "m4_ak_ndx_sina",
) -> dict:
    """Ingest NASDAQ-100 (`NDX`) daily OHLCV via AkShare `index_us_daily_sina(symbol='.NDX')`."""
    params = {"symbol": ".NDX"}

    def _one(_k: str) -> int:
        cached = _find_latest_ak_archive("index_us_daily_sina", params) if use_cached_raw and not force else None
        if cached is not None:
            log.info("Reusing cached AkShare archive: %s", cached)
            _, df = read_raw_archive(cached)
        else:
            df = akc.call("index_us_daily_sina", **params)
        norm = normalize_sina_us_index_df(df, ts_code="NDX")
        if norm.empty:
            return 0
        return upsert(IndexDaily.__table__, norm, ["ts_code", "trade_date"])

    return run_resumable(task_name, ["NDX"], _one, workers=1, force=force, log_every=1)
