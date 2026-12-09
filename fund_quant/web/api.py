"""Strictly read-only Starlette JSON API & offline SPA host for `FinBase` (M6).

Design guarantees (`HANDOFF.md` §0 & §7 M6):
- Stage 1 ONLY: deterministic queries & math; zero scoring, prediction, picking, or trading.
- Server-enforced PostgreSQL `default_transaction_read_only=on` via `get_readonly_engine()`.
- HTTP GET-only API routes; zero collector/network imports.
- Thread-safe TTL in-memory cache (`?refresh=1` on `/api/status` clears cache).
- Concurrent threadpool execution + GZip compression + strict `allow_nan=False` JSON.
- Offline-safe static SPA serving from `fund_quant/web/static/` (zero external CDN).
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

# Quiet Streamlit's harmless bare-mode cache warning when reusing `fetch_*` outside Streamlit.
logging.getLogger("streamlit.runtime.caching.cache_data_api").setLevel(logging.ERROR)

from ..calc.metrics import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION, is_etf_feeder_name, is_money_like_fund  # noqa: E402
from ..dashboard.queries import (  # noqa: E402
    fetch_asset_allocation,
    fetch_collect_task_summary,
    fetch_compare_bundle,
    fetch_coverage_summary,
    fetch_dq_samples,
    fetch_dq_summary,
    fetch_etf_premium_series,
    fetch_fund_dq_issues,
    fetch_fund_events,
    fetch_fund_fees,
    fetch_fund_managers,
    fetch_fund_metrics_all_windows,
    fetch_fund_nav_series,
    fetch_fund_profile,
    fetch_fund_yearly_returns,
    fetch_group_scale_series,
    fetch_index_catalog,
    fetch_index_series,
    fetch_industry_allocation,
    fetch_latest_bond_holdings,
    fetch_log_summary,
    fetch_screener_page,
    fetch_snapshot_meta,
    fetch_stock_holding_periods,
    fetch_table_status,
    fetch_top10_stock_holding,
    get_readonly_engine,
)
from ..dashboard.transforms import (  # noqa: E402
    MARKET_LABELS,
    MAX_COMPARE_FUNDS,
    QUICK_LENSES,
    SCREENER_SORT_COLUMNS,
    SORT_FIELD_LABELS,
    STATUS_LABELS,
    WINDOW_LABELS,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_merged_scale_series,
    compute_money_7d_frame,
    compute_return_correlation_matrix,
    compute_rolling_1y_return,
    compute_top10_display_table,
    date_range_preset,
    deduplicate_allocation_sources,
    normalize_nav_series,
    prepare_industry_area_frame,
    prepare_manager_timeline,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

COMPARE_PRESETS: list[dict[str, Any]] = [
    {"id": "classic", "label": "经典代表 3 只", "desc": "混合 + QDII + 沪深300 ETF", "codes": ["000001.OF", "110011.OF", "510300.SH"]},
    {"id": "broad_etf", "label": "宽基 ETF 4 只", "desc": "沪深300 / 中证500 / 科创50 / 创业板", "codes": ["510300.SH", "510500.SH", "588000.SH", "159915.SZ"]},
    {"id": "equity_bond", "label": "股债平衡对照", "desc": "宽基权益 vs 长期国债 ETF", "codes": ["510300.SH", "511010.SH", "000001.OF"]},
    {"id": "money_top", "label": "头部货基对比", "desc": "7 日年化收益率同屏对照", "codes": ["000198.OF", "000686.OF", "000359.OF"]},
]

GLOSSARY_ITEMS: list[dict[str, str]] = [
    {"key": "adj_nav", "term": "复权净值 (v2)", "category": "净值口径", "short": "将历史分红再投资、份额拆分/折算全部还原后的真实净值曲线。衡量基金长期真实回报应看复权净值，而非单位净值。", "formula": "adj_t = unit_t × Π(分红再投资因子 × 拆分因子)"},
    {"key": "total_return", "term": "区间收益", "category": "收益", "short": "选定窗口起点到终点的累计涨跌幅（仅在基金成立满窗口期时计算，不满返回空值）。", "formula": "adj_end / adj_start − 1"},
    {"key": "ann_return", "term": "年化收益", "category": "收益", "short": "把 1 年以上的区间收益按复利折算为“平均每年赚多少”，便于跨时长横向对比；不足 1 年不年化。", "formula": "(1 + R)^(365.25 / 自然日数) − 1"},
    {"key": "max_drawdown", "term": "最大回撤", "category": "风险", "short": "选定窗口内，从历史最高点买进到随后最低点卖出可能承受的最大亏损幅度；绝对值越小波动痛感越低。", "formula": "min(adj_t / cummax(adj_t) − 1)"},
    {"key": "cur_drawdown", "term": "当前回撤", "category": "风险", "short": "最新净值距离窗口内最高点还差多少；0% 表示正处于窗口新高。", "formula": "adj_last / max(adj_window) − 1"},
    {"key": "volatility", "term": "年化波动率", "category": "风险", "short": "日涨跌幅剧烈程度的年化度量；数值越大说明净值上下起伏越明显。", "formula": "std(r_t, ddof=1) × √252"},
    {"key": "downside_vol", "term": "下行波动率", "category": "风险", "short": "只统计低于无风险日利率（Shibor 3M）的下跌波动，比总波动率更贴近亏损风险。", "formula": "√(mean(min(r_t − rf_d, 0)²)) × √252"},
    {"key": "sharpe", "term": "夏普比率", "category": "风险收益比", "short": "每承受 1 份总波动换来的超额年化收益（扣除 Shibor 3M 无风险利率）；同类型对比时越高性价比越高。", "formula": "(年化收益 − rf年化均值) / 年化波动率"},
    {"key": "sortino", "term": "索提诺比率", "category": "风险收益比", "short": "类似夏普比率，但分母只惩罚“下跌波动”，不惩罚向上大涨带来的波动。", "formula": "(年化收益 − rf年化均值) / 下行波动率"},
    {"key": "calmar", "term": "卡玛比率", "category": "风险收益比", "short": "年化收益除以最大回撤绝对值，直观衡量“赚的钱”与“最惨亏多少”的比例。", "formula": "年化收益 / |最大回撤|"},
    {"key": "peer_percentile", "term": "同类前 %", "category": "客观位置", "short": "在同一 fund_type + invest_type 且窗口完整的基金中按收益从高到低排序的客观百分位（如前 10% = 前十分之一，非主观评分）。", "formula": "peer_rank / peer_count × 100%"},
    {"key": "alpha_beta", "term": "Alpha / Beta", "category": "相对基准", "short": "对照固定参考指数（如沪深300/中债综合）：Beta 衡量随大盘起伏的弹性，Alpha 衡量剥离市场后的超额年化收益。", "formula": "Beta = Cov(r, r_b)/Var(r_b); Alpha = 年化截距"},
    {"key": "tracking_error", "term": "跟踪误差 / 信息比率", "category": "相对基准", "short": "跟踪误差衡量日收益偏离参考指数的程度；信息比率 = 超额年化收益 / 跟踪误差。", "formula": "TE = std(r − r_b) × √252; IR = (R_ann − R_b_ann) / TE"},
    {"key": "monthly_win_rate", "term": "月度胜率", "category": "相对基准", "short": "窗口内自然月收益率跑赢固定参考指数的月份占比。", "formula": "跑赢基准月数 / 有效自然月数"},
    {"key": "money_7d", "term": "7 日年化收益率", "category": "货币专属", "short": "货币基金与短期理财债专属指标：将过去 7 天实际复利收益折算成年化水平，不计算净值回撤与夏普。", "formula": "(adj_src_t / adj_src_{t-7})^(365/7) − 1"},
    {"key": "total_fee", "term": "综合年费率", "category": "费用与规模", "short": "管理费 + 托管费 + 销售服务费（%/年），每日从基金资产净值中计提。带 * 表示未采到销售费，暂按管理+托管展示。", "formula": "m_fee + c_fee + sales_service_fee"},
    {"key": "merged_scale", "term": "全基金合并规模", "category": "费用与规模", "short": "同主代码下全部份额（A/C/E/I/Y）合并后的资产净值（亿元），并已桥接 2026Q1→Q2 披露口径切换。", "formula": "resolve_merged_net_asset(同 main_code 各份额)"},
    {"key": "etf_premium", "term": "场内折溢价率", "category": "场内专属", "short": "场内收盘价相对同日基金单位净值的偏离：正值为溢价（买贵了），负值为折价（相对净值便宜）。", "formula": "close / unit_nav − 1"},
]

DEFAULT_SPARKLINE_POINTS = 32
MAX_SPARKLINE_CODES = 100
VALID_NAV_TYPES = frozenset({"adj_nav", "unit_nav", "accum_nav"})

PRESET_ALIAS: dict[str, str] = {
    "1m": "近1月", "3m": "近3月", "6m": "近6月", "ytd": "今年以来",
    "1y": "近1年", "2y": "近2年", "3y": "近3年", "5y": "近5年",
    "all": "全部", "inception": "全部", "max": "全部", "common": "共同区间", "custom": "自定义",
}


def _norm_preset(raw: str | None, default: str = "全部") -> str:
    s = (raw or "").strip()
    if not s:
        return default
    return PRESET_ALIAS.get(s.lower(), s)


class _TTLCache:
    """Thread-safe bounded LRU+TTL cache with zero third-party dependencies."""

    def __init__(self, maxsize: int = 256, ttl_seconds: float = 600.0) -> None:
        self._maxsize = maxsize
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._store: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    def get_or_set(self, key: Any, fn: Callable[[], Any], *, ttl: float | None = None, bypass: bool = False) -> Any:
        now = time.monotonic()
        if not bypass:
            with self._lock:
                hit = self._store.get(key)
                if hit is not None:
                    exp, val = hit
                    if exp > now:
                        self._store.move_to_end(key)
                        return val
                    del self._store[key]
        val = fn()
        exp = time.monotonic() + (self._ttl if ttl is None else ttl)
        with self._lock:
            self._store[key] = (exp, val)
            self._store.move_to_end(key)
            while len(self._store) > self._maxsize:
                self._store.popitem(last=False)
        return val

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


_CACHE = _TTLCache(maxsize=320, ttl_seconds=600.0)


def _clean_scalar(v: Any) -> Any:
    """Convert numpy/pandas/Decimal/date scalars into strict JSON-safe primitives."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, Decimal):
        fv = float(v)
        return fv if math.isfinite(fv) else None
    if isinstance(v, (float, np.floating)):
        fv = float(v)
        return fv if math.isfinite(fv) else None
    if isinstance(v, pd.Timestamp):
        if pd.isna(v):
            return None
        return v.strftime("%Y-%m-%d %H:%M") if (v.hour or v.minute or v.second) else v.strftime("%Y-%m-%d")
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_clean_scalar(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _clean_scalar(val) for k, val in v.items()}
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _df_records(df: pd.DataFrame | None) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    cols = list(df.columns)
    out: list[dict[str, Any]] = []
    for row in df.itertuples(index=False, name=None):
        out.append({c: _clean_scalar(v) for c, v in zip(cols, row)})
    return out


def _json_response(payload: Any, *, status_code: int = 200, cache_max_age: int = 0) -> Response:
    body = json.dumps(_clean_scalar(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if cache_max_age > 0:
        headers["Cache-Control"] = f"public, max-age={cache_max_age}"
    else:
        headers["Cache-Control"] = "no-store"
    return Response(content=body, status_code=status_code, headers=headers)


def _parse_date(raw: str | None) -> date | None:
    s = (raw or "").strip()
    if not s or s.lower() in ("null", "none"):
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _parse_float(raw: str | None) -> float | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _parse_int(raw: str | None, default: int, *, lo: int, hi: int) -> int:
    s = (raw or "").strip()
    if not s:
        return default
    try:
        return max(lo, min(hi, int(s)))
    except ValueError:
        return default


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    s = (raw or "").strip().lower()
    if not s:
        return default
    return s in ("1", "true", "yes", "on")


def _parse_csv_param(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _sanitize_code(raw: str) -> str:
    c = (raw or "").strip().upper()
    if not c or len(c) > 24:
        return ""
    if not all(ch.isalnum() or ch in "._!-" for ch in c):
        return ""
    return c


def _downsample_floats(vals: Sequence[float], target: int = DEFAULT_SPARKLINE_POINTS, digits: int = 4) -> list[float]:
    n = len(vals)
    if n == 0:
        return []
    if n <= target:
        return [round(float(x), digits) for x in vals]
    idxs = np.linspace(0, n - 1, target, dtype=int)
    return [round(float(vals[i]), digits) for i in idxs]


def fetch_fund_sparklines(
    codes: Sequence[str],
    *,
    days: int = 365,
    points: int = DEFAULT_SPARKLINE_POINTS,
    eng: Engine | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch downsampled 1Y sparklines for up to 100 funds in at most 2 PK-indexed queries."""
    clean = []
    seen: set[str] = set()
    for c in codes:
        sc = _sanitize_code(c)
        if sc and sc not in seen:
            seen.add(sc)
            clean.append(sc)
            if len(clean) >= MAX_SPARKLINE_CODES:
                break
    if not clean:
        return {}

    e = eng or get_readonly_engine()
    meta = _CACHE.get_or_set("snapshot_meta", lambda: fetch_snapshot_meta(e), ttl=300)
    anchor = meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today()
    cutoff = anchor - timedelta(days=max(30, min(1825, days)))

    out: dict[str, dict[str, Any]] = {}
    with e.connect() as c:
        rows = c.execute(
            text("""
                SELECT ts_code, adj_nav::float8 AS v
                FROM fund_nav_adj
                WHERE ts_code = ANY(:codes)
                  AND calc_version = :ver
                  AND nav_date >= :cut
                  AND adj_nav IS NOT NULL
                ORDER BY ts_code, nav_date
            """),
            {"codes": clean, "ver": DEFAULT_NAV_ADJ_VERSION, "cut": cutoff},
        ).fetchall()

        buckets: dict[str, list[float]] = {}
        for tc, v in rows:
            if v is not None and math.isfinite(v) and v > 0:
                buckets.setdefault(str(tc), []).append(float(v))

        for tc, vals in buckets.items():
            if len(vals) >= 2:
                chg = (vals[-1] / vals[0] - 1.0) if vals[0] > 0 else None
                out[tc] = {
                    "kind": "nav",
                    "pts": _downsample_floats(vals, points, 4),
                    "chg": round(chg, 5) if chg is not None and math.isfinite(chg) else None,
                }

        # Fallback for money-market / short-term bond funds (7d yield sparkline from raw fund_nav)
        missing = [tc for tc in clean if tc not in out]
        if missing:
            # Look back slightly further because Tushare amortized money fund NAV latest ends ~2026-06-12
            m_cut = cutoff - timedelta(days=200)
            mrows = c.execute(
                text("""
                    SELECT n.ts_code, n.nav_date, n.adj_nav_src::float8 AS v, f.fund_type
                    FROM fund_nav n
                    JOIN fund f ON f.ts_code = n.ts_code
                    WHERE n.ts_code = ANY(:codes)
                      AND n.nav_date >= :cut
                      AND n.adj_nav_src IS NOT NULL
                    ORDER BY n.ts_code, n.nav_date
                """),
                {"codes": missing, "cut": m_cut},
            ).fetchall()
            mbuckets: dict[str, tuple[str | None, list[date], list[float]]] = {}
            for tc, nd, v, ft in mrows:
                if v is not None and math.isfinite(v) and v > 0:
                    entry = mbuckets.get(str(tc))
                    if entry is None:
                        mbuckets[str(tc)] = (ft, [nd], [float(v)])
                    else:
                        entry[1].append(nd)
                        entry[2].append(float(v))
            for tc, (ft, dts, vals) in mbuckets.items():
                if is_money_like_fund(tc, ft):
                    ydf = compute_money_7d_frame(dts, vals)
                    if len(ydf) >= 2:
                        yv = (ydf["y7d"].astype(float) * 100.0).tolist()
                        # Keep trailing ~250 obs (~1Y)
                        yv = yv[-250:]
                        out[tc] = {
                            "kind": "money",
                            "pts": _downsample_floats(yv, points, 3),
                            "chg": round(yv[-1] - yv[0], 4),
                            "latest": round(yv[-1], 3),
                        }
    return out


def fetch_fund_lineage_and_history(ts_code: str, eng: Engine | None = None) -> tuple[list[dict], list[dict]]:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        lin = c.execute(
            text("""
                SELECT old_code, new_code, relation_type, effective_date, rule, detail
                FROM fund_code_lineage
                WHERE old_code = :tc OR new_code = :tc
                ORDER BY effective_date DESC NULLS LAST, id DESC
                LIMIT 50
            """),
            {"tc": ts_code},
        ).mappings().all()
        hist = c.execute(
            text("""
                SELECT name, management, fund_type, status,
                       m_fee::float8 AS m_fee, c_fee::float8 AS c_fee,
                       valid_from, valid_to, is_current, change_fields, source
                FROM fund_history
                WHERE ts_code = :tc
                ORDER BY valid_from DESC NULLS LAST, id DESC
                LIMIT 50
            """),
            {"tc": ts_code},
        ).mappings().all()
    return [dict(r) for r in lin], [dict(r) for r in hist]


def fetch_db_size_pretty(eng: Engine | None = None) -> str:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        return str(c.execute(text("SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar_one())


def _get_search_index(eng: Engine | None = None) -> list[tuple[str, str, str, str, str, str, str, str]]:
    """Cached tuple list for sub-5ms fuzzy lookup across all 33,594 funds."""
    def _load():
        e = eng or get_readonly_engine()
        with e.connect() as c:
            rows = c.execute(
                text("""
                    SELECT f.ts_code,
                           COALESCE(f.name, '') AS name,
                           COALESCE(f.management, '') AS management,
                           COALESCE(f.fund_type, '未知') AS fund_type,
                           COALESCE(f.market, '') AS market,
                           COALESCE(f.status, 'UNKNOWN') AS status
                    FROM fund f
                    ORDER BY (CASE WHEN f.status = 'L' THEN 0 WHEN f.status IS NULL THEN 1 ELSE 2 END), f.ts_code
                """)
            ).fetchall()
        return [
            (
                str(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]),
                str(r[0]).lower(), f"{r[1]} {r[2]}".lower(),
            )
            for r in rows
        ]
    return _CACHE.get_or_set("search_index", _load, ttl=900)


def search_funds_fast(q: str, *, limit: int = 20, include_delisted: bool = True, eng: Engine | None = None) -> list[dict[str, Any]]:
    idx = _get_search_index(eng)
    ql = (q or "").strip().lower()
    if not ql:
        # Return curated iconic benchmarks / mega-funds when palette opens empty
        featured = {"000001.OF", "110011.OF", "510300.SH", "510500.SH", "588000.SH", "159915.SZ", "000198.OF", "511010.SH", "110022.OF", "161725.SZ", "005827.OF", "000686.OF"}
        hits = [r for r in idx if r[0] in featured]
        order = ["000001.OF", "110011.OF", "510300.SH", "000198.OF", "510500.SH", "588000.SH", "159915.SZ", "511010.SH", "110022.OF", "005827.OF", "161725.SZ", "000686.OF"]
        rank_map = {c: i for i, c in enumerate(order)}
        hits.sort(key=lambda r: rank_map.get(r[0], 99))
        return [
            {"ts_code": r[0], "name": r[1], "management": r[2], "fund_type": r[3], "market": r[4], "status": r[5]}
            for r in hits[:limit]
        ]

    scored: list[tuple[int, str, tuple]] = []
    for r in idx:
        if not include_delisted and r[5] == "D":
            continue
        code_l, text_l = r[6], r[7]
        name_l = r[1].lower()
        status_pen = 0 if r[5] == "L" else (5 if r[5] == "UNKNOWN" else 10)
        if code_l == ql or code_l.split(".")[0] == ql:
            sc = 0 + status_pen
        elif code_l.startswith(ql):
            sc = 10 + status_pen
        elif name_l.startswith(ql):
            sc = 20 + status_pen
        elif ql in code_l:
            sc = 30 + status_pen
        elif ql in name_l:
            sc = 40 + status_pen
        elif ql in text_l:
            sc = 50 + status_pen
        else:
            continue
        scored.append((sc, r[0], r))

    scored.sort(key=lambda x: (x[0], x[1]))
    return [
        {"ts_code": r[0], "name": r[1], "management": r[2], "fund_type": r[3], "market": r[4], "status": r[5]}
        for _, _, r in scored[:limit]
    ]


# ---------------------------------------------------------------------------
# Route Handlers (strictly GET-only, read-only)
# ---------------------------------------------------------------------------

async def api_health(request: Request) -> Response:
    return _json_response({"ok": True, "readonly": True, "calc_version": DEFAULT_CALC_VERSION, "nav_adj_version": DEFAULT_NAV_ADJ_VERSION})


async def api_meta(request: Request) -> Response:
    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        idx_df = _CACHE.get_or_set("index_catalog", fetch_index_catalog, ttl=600)
        lenses = [{"name": k, "config": {ck: list(cv) if isinstance(cv, tuple) else cv for ck, cv in v.items()}} for k, v in QUICK_LENSES.items()]
        return {
            "snapshot_dates": [d.isoformat() for d in meta["snapshot_dates"]],
            "latest_snapshot": meta["snapshot_dates"][0].isoformat() if meta["snapshot_dates"] else None,
            "fund_types": meta["fund_types"],
            "calc_version": DEFAULT_CALC_VERSION,
            "nav_adj_version": DEFAULT_NAV_ADJ_VERSION,
            "max_compare_funds": MAX_COMPARE_FUNDS,
            "indices": _df_records(idx_df),
            "quick_lenses": lenses,
            "window_labels": WINDOW_LABELS,
            "sort_fields": [{"key": k, "label": v} for k, v in SORT_FIELD_LABELS.items()],
            "market_labels": MARKET_LABELS,
            "status_labels": STATUS_LABELS,
            "compare_presets": COMPARE_PRESETS,
            "glossary": GLOSSARY_ITEMS,
        }
    return _json_response(await run_in_threadpool(_work), cache_max_age=60)


async def api_search(request: Request) -> Response:
    qp = request.query_params
    q = qp.get("q", "")
    limit = _parse_int(qp.get("limit"), 20, lo=1, hi=50)
    include_delisted = _parse_bool(qp.get("include_delisted"), True)
    items = await run_in_threadpool(lambda: search_funds_fast(q, limit=limit, include_delisted=include_delisted))
    return _json_response({"query": q, "items": items})


def _extract_screener_kwargs(qp, latest_snap: date) -> tuple[dict[str, Any], int, int]:
    snap_date = _parse_date(qp.get("snapshot_date")) or latest_snap
    window = qp.get("window", "1y")
    if window not in WINDOW_LABELS:
        window = "1y"
    sort_by = qp.get("sort_by", "latest_net_asset")
    if sort_by not in SCREENER_SORT_COLUMNS:
        sort_by = "latest_net_asset"
    ascending = qp.get("sort_dir", "desc").lower() == "asc"
    page_size = _parse_int(qp.get("page_size"), 50, lo=10, hi=200)
    page = _parse_int(qp.get("page"), 1, lo=1, hi=10000)

    raw_codes = [_sanitize_code(c) for c in _parse_csv_param(qp.get("codes")) if _sanitize_code(c)]
    ts_codes = tuple(dict.fromkeys(raw_codes))[:200]
    in_watchlist = bool(ts_codes)

    kw = dict(
        snapshot_date=snap_date,
        window=window,
        search=(qp.get("search") or "").strip(),
        ts_codes=ts_codes,
        fund_types=tuple(_parse_csv_param(qp.get("fund_types"))),
        markets=tuple(m for m in _parse_csv_param(qp.get("markets")) if m in ("O", "E")),
        include_delisted=_parse_bool(qp.get("include_delisted"), in_watchlist),
        include_unknown_status=_parse_bool(qp.get("include_unknown_status"), in_watchlist),
        main_share_only=_parse_bool(qp.get("main_share_only"), False),
        only_complete=_parse_bool(qp.get("only_complete"), False),
        exclude_unreliable=_parse_bool(qp.get("exclude_unreliable"), not in_watchlist),
        min_scale_yi=_parse_float(qp.get("min_scale_yi")),
        max_scale_yi=_parse_float(qp.get("max_scale_yi")),
        min_age_years=_parse_float(qp.get("min_age_years")),
        max_age_years=_parse_float(qp.get("max_age_years")),
        min_return_pct=_parse_float(qp.get("min_return_pct")),
        max_return_pct=_parse_float(qp.get("max_return_pct")),
        min_ann_return_pct=_parse_float(qp.get("min_ann_return_pct")),
        max_drawdown_pct=_parse_float(qp.get("max_drawdown_pct")),
        min_sharpe=_parse_float(qp.get("min_sharpe")),
        max_fee_pct=_parse_float(qp.get("max_fee_pct")),
        min_mgr_tenure=_parse_float(qp.get("min_mgr_tenure")),
        max_peer_pct=_parse_float(qp.get("max_peer_pct")),
        sort_by=sort_by,
        ascending=ascending,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return kw, page, page_size


async def api_screener(request: Request) -> Response:
    qp = request.query_params

    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        if not meta["snapshot_dates"]:
            return {"total": 0, "page": 1, "max_page": 1, "page_size": 50, "items": [], "snapshot_date": None, "window": "1y", "is_money_only": False}
        kw, page, page_size = _extract_screener_kwargs(qp, meta["snapshot_dates"][0])
        cache_key = ("screener", tuple(sorted(kw.items())))
        df, total = _CACHE.get_or_set(cache_key, lambda: fetch_screener_page(**kw), ttl=180)
        max_page = max(1, math.ceil(total / page_size))
        if page > max_page and total > 0:
            page = 1
            kw2 = {**kw, "offset": 0}
            df, total = _CACHE.get_or_set(("screener", tuple(sorted(kw2.items()))), lambda: fetch_screener_page(**kw2), ttl=180)
        fts = set(kw["fund_types"])
        is_money_only = bool(fts) and fts.issubset({"货币型", "短期理财债券型"})
        items = _df_records(df)
        for it in items:
            it["is_money_like"] = is_money_like_fund(str(it.get("ts_code") or ""), it.get("fund_type"))
        return {
            "total": int(total),
            "page": page,
            "max_page": max_page,
            "page_size": page_size,
            "snapshot_date": kw["snapshot_date"].isoformat(),
            "window": kw["window"],
            "sort_by": kw["sort_by"],
            "sort_dir": "asc" if kw["ascending"] else "desc",
            "is_money_only": is_money_only,
            "items": items,
        }

    return _json_response(await run_in_threadpool(_work))


async def api_sparklines(request: Request) -> Response:
    codes = _parse_csv_param(request.query_params.get("codes"))
    days = _parse_int(request.query_params.get("days"), 365, lo=30, hi=1825)
    points = _parse_int(request.query_params.get("points"), DEFAULT_SPARKLINE_POINTS, lo=10, hi=64)

    def _work():
        clean = tuple(list(dict.fromkeys(_sanitize_code(c) for c in codes if _sanitize_code(c)))[:MAX_SPARKLINE_CODES])
        if not clean:
            return {"series": {}}
        ck = ("sparklines", clean, days, points)
        data = _CACHE.get_or_set(ck, lambda: fetch_fund_sparklines(clean, days=days, points=points), ttl=600)
        return {"series": data}

    return _json_response(await run_in_threadpool(_work), cache_max_age=120)


async def api_fund_overview(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params

    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        snap = _parse_date(qp.get("snapshot_date")) or (meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today())
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        mdf = _CACHE.get_or_set(("metrics_all", tc, snap), lambda: fetch_fund_metrics_all_windows(tc, snap), ttl=300)
        yr_df = _CACHE.get_or_set(("yearly", tc), lambda: fetch_fund_yearly_returns([tc]), ttl=600)
        divs, splits = _CACHE.get_or_set(("events", tc), lambda: fetch_fund_events(tc), ttl=600)
        mgr_df = _CACHE.get_or_set(("managers", tc), lambda: fetch_fund_managers(tc), ttl=600)

        current_managers: list[dict[str, Any]] = []
        manager_changes: list[dict[str, Any]] = []
        if not mgr_df.empty:
            is_delisted_fund = prof.get("status") == "D"
            by_begin: dict[str, list[str]] = {}
            for _, mr in mgr_df.iterrows():
                m_name = str(mr["name"]) if pd.notna(mr.get("name")) else ""
                bd = mr.get("begin_date")
                ed = mr.get("end_date")
                bd_date = bd.date() if isinstance(bd, pd.Timestamp) else (bd if isinstance(bd, date) else None)
                has_ed = ed is not None and not pd.isna(ed)
                if bd_date is not None and m_name:
                    b_iso = bd_date.isoformat()
                    if m_name not in by_begin.setdefault(b_iso, []):
                        by_begin[b_iso].append(m_name)
                if (not has_ed) and (not is_delisted_fund) and m_name:
                    tenure = round(max(0.0, (snap - bd_date).days / 365.25), 2) if bd_date is not None else None
                    current_managers.append({
                        "name": m_name,
                        "begin_date": bd_date.isoformat() if bd_date else None,
                        "tenure_years": tenure,
                    })
            manager_changes = [{"date": d_iso, "names": nms} for d_iso, nms in sorted(by_begin.items())]

        # Resolve deterministic default benchmark from M5 metrics row (no heuristic text parsing!)
        def_bmk = None
        if not mdf.empty and "benchmark_code" in mdf.columns:
            nn = mdf["benchmark_code"].dropna().tolist()
            if nn:
                def_bmk = str(nn[0])
        if not def_bmk and not is_money:
            ft = str(prof.get("fund_type") or "")
            def_bmk = "CBA00101.CS" if ft == "债券型" else "000300.SH"

        metrics_list = _df_records(mdf)
        metrics_by_window = {r["window"]: r for r in metrics_list if r.get("window")}
        return {
            "snapshot_date": snap.isoformat(),
            "profile": {
                **prof,
                "is_money": is_money,
                "default_benchmark": def_bmk,
            },
            "current_managers": current_managers,
            "manager_changes": manager_changes,
            "metrics": metrics_list,
            "metrics_by_window": metrics_by_window,
            "yearly_returns": _df_records(yr_df),
            "dividends": _df_records(divs),
            "splits": _df_records(splits),
        }

    res = await run_in_threadpool(_work)
    if res is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    return _json_response(res)


async def api_fund_series(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params
    nav_type = qp.get("nav_type", "adj_nav")
    if nav_type not in VALID_NAV_TYPES:
        nav_type = "adj_nav"
    bmk_code = _sanitize_code(qp.get("benchmark", "")) if qp.get("benchmark") not in (None, "", "none", "不叠加") else ""
    preset = _norm_preset(qp.get("preset"), "全部")

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        is_unrel = bool(prof.get("is_adj_unreliable"))
        nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)

        # Money-market fund branch: 7-day annualized yield curve
        if is_money:
            money_7d = {"d": [], "y7": []}
            if not nav_df.empty and "adj_nav_src" in nav_df.columns:
                sub = nav_df.dropna(subset=["adj_nav_src"])
                if not sub.empty:
                    ydf = compute_money_7d_frame(sub["nav_date"].tolist(), sub["adj_nav_src"].tolist())
                    if not ydf.empty:
                        if preset and preset != "全部":
                            cut = date_range_preset(ydf["nav_date"].max(), preset)
                            if cut is not None:
                                ydf = ydf[ydf["nav_date"] >= cut]
                        money_7d = {
                            "d": [d.isoformat() for d in ydf["nav_date"].tolist()],
                            "y7": [round(float(x) * 100.0, 4) for x in ydf["y7d"].tolist()],
                        }
            return {
                "ts_code": tc,
                "is_money": True,
                "is_adj_unreliable": is_unrel,
                "nav_type": nav_type,
                "preset": preset,
                "money_7d": money_7d,
                "nav": {"d": [], "v": [], "unit": [], "accum": []},
                "benchmark": None,
                "drawdown": {"d": [], "dd": [], "summary": None},
                "rolling_1y": {"d": [], "r": [], "start": []},
                "etf_premium": None,
            }

        # Effective column for adj_unreliable fallback awareness
        eff_nav_type = nav_type
        if nav_df.empty:
            sub = pd.DataFrame(columns=["nav_date", eff_nav_type, "unit_nav", "accum_nav"])
        else:
            sub = nav_df.dropna(subset=[eff_nav_type]).sort_values("nav_date").copy()

        # Full-history rolling 1Y (computed on adj_nav if available, clipped to preset below)
        roll_out = {"d": [], "r": [], "start": [], "median": None}
        if not nav_df.empty and nav_df["adj_nav"].notna().sum() >= 200 and not is_unrel:
            adj_full = nav_df.dropna(subset=["adj_nav"]).sort_values("nav_date")
            rdf = compute_rolling_1y_return(adj_full["nav_date"].tolist(), adj_full["adj_nav"].tolist())
            if not rdf.empty:
                if preset and preset != "全部" and not sub.empty:
                    cut_r = date_range_preset(sub["nav_date"].max(), preset)
                    if cut_r is not None:
                        rdf_vis = rdf[rdf["nav_date"] >= cut_r]
                        if not rdf_vis.empty:
                            rdf = rdf_vis
                vals_pct = [round(float(x) * 100.0, 3) for x in rdf["rolling_return"].tolist()]
                roll_out = {
                    "d": [d.isoformat() for d in rdf["nav_date"].tolist()],
                    "r": vals_pct,
                    "start": [d.isoformat() for d in rdf["start_date"].tolist()],
                    "median": round(float(np.median(vals_pct)), 3) if vals_pct else None,
                }

        if not sub.empty and preset and preset != "全部":
            cut = date_range_preset(sub["nav_date"].max(), preset)
            if cut is not None:
                sub_cut = sub[sub["nav_date"] >= cut]
                if not sub_cut.empty:
                    sub = sub_cut

        nav_out = {
            "d": [d.isoformat() for d in sub["nav_date"].tolist()],
            "v": [round(float(x), 6) for x in sub[eff_nav_type].tolist()],
            "unit": [round(float(x), 4) if pd.notna(x) else None for x in sub["unit_nav"].tolist()],
            "accum": [round(float(x), 4) if pd.notna(x) else None for x in sub["accum_nav"].tolist()],
        }

        # Dynamic drawdown curve over the visible range (uses same series as active chart)
        dd_out: dict[str, Any] = {"d": [], "dd": [], "summary": None}
        if len(sub) >= 2:
            ddf, mdd_sum = compute_drawdown_curve(sub["nav_date"].tolist(), sub[eff_nav_type].tolist())
            dd_out = {
                "d": [d.isoformat() for d in ddf["nav_date"].tolist()],
                "dd": [round(float(x) * 100.0, 3) for x in ddf["drawdown"].tolist()],
                "summary": _clean_scalar(mdd_sum),
            }

        # Optional reference index overlay normalized to the first shared date of visible range
        bmk_out = None
        if bmk_code and len(sub) >= 2:
            bdf = _CACHE.get_or_set(("idx_series", bmk_code), lambda: fetch_index_series(bmk_code), ttl=600)
            if not bdf.empty:
                s_min, s_max = sub["nav_date"].iloc[0], sub["nav_date"].iloc[-1]
                bsub = bdf[(bdf["nav_date"] >= s_min) & (bdf["nav_date"] <= s_max)].dropna(subset=["close"]).sort_values("nav_date")
                if len(bsub) >= 2:
                    b0 = float(bsub["close"].iloc[0])
                    if b0 > 0:
                        bmk_out = {
                            "ts_code": bmk_code,
                            "d": [d.isoformat() for d in bsub["nav_date"].tolist()],
                            "close": [round(float(x), 3) for x in bsub["close"].tolist()],
                            "pct": [round((float(x) / b0 - 1.0) * 100.0, 3) for x in bsub["close"].tolist()],
                        }

        # Exchange-traded ETF / LOF / REITs premium/discount curve (M4)
        etf_prem = None
        if prof.get("market") == "E":
            pdf = _CACHE.get_or_set(("etf_prem", tc), lambda: fetch_etf_premium_series(tc), ttl=600)
            if not pdf.empty:
                if preset and preset != "全部":
                    pcut = date_range_preset(pdf["trade_date"].max(), preset)
                    if pcut is not None:
                        pvis = pdf[pdf["trade_date"] >= pcut]
                        if not pvis.empty:
                            pdf = pvis
                last_p = pdf.iloc[-1]
                etf_prem = {
                    "d": [d.isoformat() for d in pdf["trade_date"].tolist()],
                    "prem_pct": [round(float(x) * 100.0, 3) for x in pdf["premium_rate"].tolist()],
                    "close": [round(float(x), 4) for x in pdf["close"].tolist()],
                    "unit_nav": [round(float(x), 4) for x in pdf["unit_nav"].tolist()],
                    "latest": {
                        "date": last_p["trade_date"].isoformat(),
                        "prem_pct": round(float(last_p["premium_rate"]) * 100.0, 3),
                        "close": round(float(last_p["close"]), 4),
                        "unit_nav": round(float(last_p["unit_nav"]), 4),
                    },
                }

        return {
            "ts_code": tc,
            "is_money": False,
            "is_adj_unreliable": is_unrel,
            "nav_type": eff_nav_type,
            "preset": preset,
            "nav": nav_out,
            "benchmark": bmk_out,
            "drawdown": dd_out,
            "rolling_1y": roll_out,
            "etf_premium": etf_prem,
        }

    res = await run_in_threadpool(_work)
    if res is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    return _json_response(res)


async def api_fund_holdings(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params
    top_n = _parse_int(qp.get("top_n"), 8, lo=4, hi=15)
    req_rd = _parse_date(qp.get("report_date"))
    req_src = (qp.get("source") or "").strip()
    req_ad = _parse_date(qp.get("ann_date"))

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        mc = prof.get("main_code")
        adf, a_src = _CACHE.get_or_set(("asset_alloc", tc, mc), lambda: fetch_asset_allocation(tc, main_code=mc), ttl=600)
        idf, i_src = _CACHE.get_or_set(("ind_alloc", tc, mc), lambda: fetch_industry_allocation(tc, main_code=mc), ttl=600)

        asset_dedup = deduplicate_allocation_sources(adf) if not adf.empty else pd.DataFrame()
        has_leverage = bool(not asset_dedup.empty and pd.to_numeric(asset_dedup["ratio"], errors="coerce").max() > 100.0)
        ind_area = prepare_industry_area_frame(idf, top_n=top_n) if not idf.empty else pd.DataFrame()

        # Pivot clean stacked series for ECharts
        def _pivot_stacked(df_in: pd.DataFrame, cat_col: str, val_col: str) -> dict[str, Any]:
            if df_in.empty:
                return {"dates": [], "series": []}
            piv = df_in.pivot_table(index="end_date", columns=cat_col, values=val_col, aggfunc="sum").fillna(0.0).sort_index()
            # Keep deterministic order by average weight desc, placing "其他" last
            means = piv.mean(axis=0).sort_values(ascending=False)
            cols = [c for c in means.index if c not in ("其他", "其他行业", "其他资产")] + [c for c in means.index if c in ("其他", "其他行业", "其他资产")]
            return {
                "dates": [d.isoformat() for d in piv.index.tolist()],
                "series": [{"name": str(col), "values": [round(float(x), 2) for x in piv[col].tolist()]} for col in cols],
            }

        periods_df = _CACHE.get_or_set(("stk_periods", tc), lambda: fetch_stock_holding_periods(tc), ttl=600)
        hold_q_code = tc
        if periods_df.empty and mc and mc != tc:
            periods_df = _CACHE.get_or_set(("stk_periods", mc), lambda: fetch_stock_holding_periods(mc), ttl=600)
            hold_q_code = mc

        top10_rows: list[dict[str, Any]] = []
        top10_meta: dict[str, Any] = {
            "query_code": hold_q_code,
            "merged_net_asset": None,
            "sum_ratio_pct": None,
            "note": None,
            "feeder_suppressed": False,
            "active_period": None,
        }
        if not periods_df.empty:
            chosen = periods_df.iloc[0]
            if req_rd is not None:
                m = periods_df[periods_df["end_date"] == req_rd]
                if req_src:
                    m2 = m[m["source"] == req_src]
                    if not m2.empty:
                        m = m2
                if not m.empty:
                    chosen = m.iloc[0]
            rd = chosen["end_date"]
            src = str(chosen["source"])
            ad = chosen["ann_date"] if pd.notna(chosen["ann_date"]) else None
            if req_rd == rd and req_ad is not None:
                ad = req_ad
            raw_h, merged_na = fetch_top10_stock_holding(hold_q_code, rd, src, ad, main_code=mc)
            disp_h, total_pct, hold_note = compute_top10_display_table(
                raw_h, merged_net_asset=merged_na, fund_name=prof.get("name"),
            )
            feeder_supp = (src == "tushare") and is_etf_feeder_name(prof.get("name"))
            if not disp_h.empty:
                for _, hr in disp_h.iterrows():
                    raw_amt = _clean_scalar(hr.get("amount"))
                    amt_unit = str(hr.get("amount_unit") or "").strip()
                    amt_wan: float | None = None
                    if isinstance(raw_amt, (int, float)):
                        amt_wan = float(raw_amt) if ("万" in amt_unit or src == "akshare") else float(raw_amt) / 10000.0
                    top10_rows.append({
                        "rank": _clean_scalar(hr.get("rank")),
                        "symbol": _clean_scalar(hr.get("symbol")),
                        "stock_name": _clean_scalar(hr.get("stock_name")),
                        "mkv_wan": _clean_scalar(hr.get("mkv_wan")),
                        "amount_wan": round(amt_wan, 2) if amt_wan is not None and math.isfinite(amt_wan) else None,
                        "ratio_pct": _clean_scalar(hr.get("calc_nav_pct")),
                    })
            top10_meta = {
                "query_code": hold_q_code,
                "merged_net_asset": _clean_scalar(merged_na),
                "sum_ratio_pct": _clean_scalar(total_pct),
                "note": hold_note,
                "feeder_suppressed": bool(feeder_supp),
                "active_period": {
                    "end_date": rd.isoformat(),
                    "source": src,
                    "ann_date": ad.isoformat() if ad is not None else None,
                    "ann_date_est": chosen["ann_date_est"].isoformat() if pd.notna(chosen.get("ann_date_est")) else None,
                },
            }

        bdf, b_src = _CACHE.get_or_set(("bond_hold", tc, mc), lambda: fetch_latest_bond_holdings(tc, main_code=mc), ttl=600)

        return {
            "ts_code": tc,
            "asset": {
                "src_code": a_src,
                "has_leverage_gt_100": has_leverage,
                "stacked": _pivot_stacked(asset_dedup, "asset_type", "ratio"),
                "rows": _df_records(asset_dedup.sort_values(["end_date", "asset_type"], ascending=[False, True])) if not asset_dedup.empty else [],
            },
            "industry": {
                "src_code": i_src,
                "top_n": top_n,
                "stacked": _pivot_stacked(ind_area, "industry", "nav_ratio"),
                "rows": _df_records(idf.sort_values(["end_date", "nav_ratio"], ascending=[False, False]).head(300)) if not idf.empty else [],
            },
            "stock_periods": _df_records(periods_df.head(40)),
            "top10": top10_rows,
            "top10_meta": top10_meta,
            "bonds": {
                "src_code": b_src,
                "rows": _df_records(bdf.head(30)),
            },
        }

    res = await run_in_threadpool(_work)
    if res is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    return _json_response(res)


async def api_fund_scale_managers(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)

    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        as_of = meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today()
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        mc = prof.get("main_code")
        raw_sc = _CACHE.get_or_set(("scale_grp", tc, mc), lambda: fetch_group_scale_series(tc, main_code=mc), ttl=600)
        sc_df = compute_merged_scale_series(raw_sc, self_ts_code=tc) if not raw_sc.empty else pd.DataFrame()
        is_quarterly = bool(sc_df["is_quarterly"].iloc[0]) if (not sc_df.empty and "is_quarterly" in sc_df.columns) else True

        close_d = prof.get("delist_date") or prof.get("due_date") if prof.get("status") == "D" else None
        mgr_df = _CACHE.get_or_set(("managers", tc), lambda: fetch_fund_managers(tc), ttl=600)
        tl_df, null_begin_cnt = (
            prepare_manager_timeline(mgr_df, as_of_date=as_of, fund_close_date=close_d)
            if not mgr_df.empty
            else (pd.DataFrame(), 0)
        )

        return {
            "ts_code": tc,
            "is_quarterly": is_quarterly,
            "scale": _df_records(sc_df),
            "managers": _df_records(mgr_df),
            "manager_timeline": _df_records(tl_df),
            "null_begin_count": int(null_begin_cnt),
            "as_of_date": as_of.isoformat(),
            "close_date": close_d.isoformat() if close_d else None,
        }

    res = await run_in_threadpool(_work)
    if res is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    return _json_response(res)


async def api_fund_fees_dq(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        fees_df = _CACHE.get_or_set(("fees", tc), lambda: fetch_fund_fees(tc), ttl=600)
        dq_det, dq_sum, dq_tot = _CACHE.get_or_set(("dq_fund", tc), lambda: fetch_fund_dq_issues(tc, limit=500), ttl=300)
        lineage, history = _CACHE.get_or_set(("lin_hist", tc), lambda: fetch_fund_lineage_and_history(tc), ttl=600)
        return {
            "ts_code": tc,
            "fees": _df_records(fees_df),
            "basic_m_fee": prof.get("m_fee"),
            "basic_c_fee": prof.get("c_fee"),
            "dq_total": int(dq_tot),
            "dq_shown": len(dq_det),
            "dq_summary": _df_records(dq_sum),
            "dq_detail": _df_records(dq_det),
            "lineage": lineage,
            "history": history,
        }

    res = await run_in_threadpool(_work)
    if res is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    return _json_response(res)


async def api_compare(request: Request) -> Response:
    qp = request.query_params
    raw_codes = [_sanitize_code(c) for c in _parse_csv_param(qp.get("codes")) if _sanitize_code(c)]
    codes = clamp_compare_codes(raw_codes, max_funds=MAX_COMPARE_FUNDS)
    window = qp.get("window", "3y")
    if window not in WINDOW_LABELS:
        window = "3y"
    nav_type = qp.get("nav_type", "adj_nav")
    if nav_type not in VALID_NAV_TYPES:
        nav_type = "adj_nav"
    bmk_code = _sanitize_code(qp.get("benchmark", "")) if qp.get("benchmark") not in (None, "", "none", "不叠加") else ""
    preset = _norm_preset(qp.get("preset"), "近3年")
    common_start = _parse_bool(qp.get("common_start"), True)
    req_start = _parse_date(qp.get("start_date"))
    req_end = _parse_date(qp.get("end_date"))

    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        snap = _parse_date(qp.get("snapshot_date")) or (meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today())
        if not codes:
            return {"codes": [], "snapshot_date": snap.isoformat(), "window": window, "all_money": False, "date_order_error": False}

        ck = ("cmp_bundle", tuple(codes), snap, window, nav_type)
        bundle = _CACHE.get_or_set(ck, lambda: fetch_compare_bundle(codes, snap, window, nav_type=nav_type), ttl=300)
        prof_df = bundle["profiles"]
        met_df = bundle["metrics"]
        nav_map = dict(bundle["nav_map"])
        money_src_map = dict(bundle.get("money_src_map", {}))
        yr_df = bundle["yearly"]

        all_money = bool(codes) and all(c in money_src_map for c in codes)
        has_money = any(c in money_src_map for c in codes)
        unrel_list = prof_df[prof_df["is_adj_unreliable"] == True]["ts_code"].tolist() if not prof_df.empty else []  # noqa: E712
        empty_nav = [c for c in codes if c not in nav_map or nav_map[c].empty]

        money_series: dict[str, Any] = {}
        norm_series: dict[str, Any] = {}
        dd_series: dict[str, Any] = {}
        correlation: dict[str, Any] | None = None
        eff_s = None
        eff_e = None
        date_order_error = False

        if all_money:
            y7_map: dict[str, pd.DataFrame] = {}
            for c in codes:
                sdf = money_src_map.get(c)
                if sdf is not None and not sdf.empty:
                    ydf = compute_money_7d_frame(sdf["nav_date"].tolist(), sdf["adj_nav_src"].tolist())
                    if not ydf.empty:
                        y7_map[c] = ydf
            if y7_map:
                m_max = max(df["nav_date"].max() for df in y7_map.values())
                m_cut = date_range_preset(m_max, preset) if preset not in ("全部", "共同区间", "自定义") else req_start
                for c, ydf in y7_map.items():
                    yv = ydf[ydf["nav_date"] >= m_cut] if m_cut is not None else ydf
                    if req_end is not None and preset == "自定义":
                        yv = yv[yv["nav_date"] <= req_end]
                    if not yv.empty:
                        money_series[c] = {
                            "d": [d.isoformat() for d in yv["nav_date"].tolist()],
                            "y7": [round(float(x) * 100.0, 4) for x in yv["y7d"].tolist()],
                            "mean": round(float(yv["y7d"].mean()) * 100.0, 3),
                            "latest": round(float(yv["y7d"].iloc[-1]) * 100.0, 3),
                        }
                eff_s_list = [v["d"][0] for v in money_series.values() if v["d"]]
                eff_e_list = [v["d"][-1] for v in money_series.values() if v["d"]]
                eff_s = min(eff_s_list) if eff_s_list else None
                eff_e = max(eff_e_list) if eff_e_list else None
        else:
            all_max = [df["nav_date"].max() for df in nav_map.values() if not df.empty]
            start_d: date | None = None
            end_d: date | None = None
            if preset == "自定义":
                start_d, end_d = req_start, req_end
                if start_d and end_d and start_d > end_d:
                    date_order_error = True
            elif preset not in ("共同区间", "全部") and all_max:
                start_d = date_range_preset(max(all_max), preset)

            if not date_order_error:
                series_in: dict[str, pd.DataFrame] = {c: nav_map[c] for c in codes if c in nav_map and not nav_map[c].empty}
                bmk_key = None
                if bmk_code and series_in:
                    bdf = _CACHE.get_or_set(("idx_series", bmk_code), lambda: fetch_index_series(bmk_code), ttl=600)
                    if not bdf.empty:
                        bmk_key = f"BMK::{bmk_code}"
                        series_in[bmk_key] = bdf.rename(columns={"close": "nav"})
                norm_map, es, ee = normalize_nav_series(
                    series_in, start_date=start_d, end_date=end_d, common_start=common_start, base=1.0,
                )
                eff_s = es.isoformat() if es else None
                eff_e = ee.isoformat() if ee else None
                fund_norm_only = {k: dfn for k, dfn in norm_map.items() if k in codes}
                if len(fund_norm_only) >= 2:
                    correlation = compute_return_correlation_matrix(
                        fund_norm_only,
                        [c for c in codes if c in fund_norm_only],
                        date_col="nav_date",
                        val_col="nav",
                        min_overlap=20,
                    )
                for k, dfn in norm_map.items():
                    if dfn.empty:
                        continue
                    norm_series[k] = {
                        "d": [d.isoformat() for d in dfn["nav_date"].tolist()],
                        "norm": [round(float(x), 5) for x in dfn["norm"].tolist()],
                        "pct": [round(float(x) * 100.0, 3) for x in dfn["cum_return"].tolist()],
                        "last_pct": round(float(dfn["cum_return"].iloc[-1]) * 100.0, 3),
                        "is_benchmark": k == bmk_key,
                    }
                    if k in codes:
                        ddf, msum = compute_drawdown_curve(dfn["nav_date"].tolist(), dfn["nav"].tolist())
                        dd_series[k] = {
                            "d": [d.isoformat() for d in ddf["nav_date"].tolist()],
                            "dd": [round(float(x) * 100.0, 3) for x in ddf["drawdown"].tolist()],
                            "mdd": round(float(msum["max_drawdown"]) * 100.0, 3) if msum else None,
                        }

        return {
            "codes": codes,
            "clipped": len(raw_codes) > MAX_COMPARE_FUNDS,
            "snapshot_date": snap.isoformat(),
            "window": window,
            "nav_type": nav_type,
            "benchmark": bmk_code or None,
            "preset": preset,
            "common_start": common_start,
            "all_money": all_money,
            "has_money": has_money,
            "unreliable_codes": unrel_list,
            "empty_nav_codes": empty_nav,
            "date_order_error": date_order_error,
            "eff_start": eff_s,
            "eff_end": eff_e,
            "profiles": _df_records(prof_df),
            "metrics": _df_records(met_df),
            "normalized": norm_series,
            "drawdowns": dd_series,
            "correlation": correlation,
            "money_7d": money_series,
            "yearly": _df_records(yr_df),
        }

    return _json_response(await run_in_threadpool(_work))


async def api_status(request: Request) -> Response:
    qp = request.query_params
    exact_giant = _parse_bool(qp.get("exact_giant"), False)
    refresh = _parse_bool(qp.get("refresh"), False)

    def _work():
        if refresh:
            _CACHE.clear()
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300, bypass=refresh)
        snap = _parse_date(qp.get("snapshot_date")) or (meta["snapshot_dates"][0] if meta["snapshot_dates"] else None)
        db_size = _CACHE.get_or_set("db_size", fetch_db_size_pretty, ttl=120, bypass=refresh)
        tbl_df = _CACHE.get_or_set(("tbl_status", exact_giant), lambda: fetch_table_status(exact_giant=exact_giant), ttl=120, bypass=refresh)
        cov = _CACHE.get_or_set(("cov_sum", snap), lambda: fetch_coverage_summary(snap), ttl=180, bypass=refresh)
        ct_sum, ct_fail = _CACHE.get_or_set("ct_sum", fetch_collect_task_summary, ttl=120, bypass=refresh)
        dq_sum = _CACHE.get_or_set("dq_sum", fetch_dq_summary, ttl=180, bypass=refresh)
        fl_df = _CACHE.get_or_set("fl_sum", fetch_log_summary, ttl=180, bypass=refresh)

        cov_clean = {k: (_df_records(v) if isinstance(v, pd.DataFrame) else v) for k, v in cov.items()}
        return {
            "snapshot_date": snap.isoformat() if snap else None,
            "exact_giant": exact_giant,
            "db_size": db_size,
            "refreshed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tables": _df_records(tbl_df),
            "coverage": cov_clean,
            "tasks": _df_records(ct_sum),
            "failed_tasks": _df_records(ct_fail),
            "dq_summary": _df_records(dq_sum),
            "fetch_logs": _df_records(fl_df),
        }

    return _json_response(await run_in_threadpool(_work))


async def api_status_dq_samples(request: Request) -> Response:
    qp = request.query_params
    tbl = (qp.get("table_name") or "").strip() or None
    rule = (qp.get("rule") or "").strip() or None
    only_unres = _parse_bool(qp.get("only_unresolved"), True)
    limit = _parse_int(qp.get("limit"), 200, lo=10, hi=500)

    def _work():
        df = fetch_dq_samples(table_name=tbl, rule=rule, only_unresolved=only_unres, limit=limit)
        return {"items": _df_records(df), "count": len(df)}

    return _json_response(await run_in_threadpool(_work))


async def api_export_screener_csv(request: Request) -> Response:
    qp = request.query_params

    def _work():
        meta = _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300)
        if not meta["snapshot_dates"]:
            return b"", "fund_screener_empty.csv"
        kw, page, _ = _extract_screener_kwargs(qp, meta["snapshot_dates"][0])
        df, _ = fetch_screener_page(**kw)
        csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
        fname = f"finbase_screener_{kw['snapshot_date']}_{kw['window']}_p{page}.csv"
        return csv_bytes, fname

    data, fname = await run_in_threadpool(_work)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def spa_serve(request: Request) -> Response:
    """Serve static built React assets offline with strict path-traversal protection."""
    rel = (request.path_params.get("path") or "").lstrip("/")
    root = STATIC_DIR.resolve()
    if rel and not rel.startswith("api/"):
        target = (root / rel).resolve()
        if target.is_relative_to(root) and target.is_file():
            headers = {}
            if rel.startswith("assets/"):
                headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return FileResponse(str(target), headers=headers)
    index_html = root / "index.html"
    if index_html.is_file():
        return FileResponse(str(index_html), headers={"Cache-Control": "no-cache"})
    return PlainTextResponse(
        "FinBase frontend bundle not found in fund_quant/web/static/.\n"
        "Run `npm run build` inside `web/` first, or use `python scripts/run_m6.py --legacy-streamlit`.",
        status_code=503,
    )


def create_app() -> Starlette:
    middleware = [Middleware(GZipMiddleware, minimum_size=512)]
    if os.getenv("FINBASE_DEV_CORS") == "1":
        middleware.append(
            Middleware(
                CORSMiddleware,
                allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
                allow_methods=["GET"],
                allow_headers=["*"],
            )
        )
    routes = [
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/meta", api_meta, methods=["GET"]),
        Route("/api/search", api_search, methods=["GET"]),
        Route("/api/screener", api_screener, methods=["GET"]),
        Route("/api/sparklines", api_sparklines, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/overview", api_fund_overview, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/series", api_fund_series, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/holdings", api_fund_holdings, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/scale_managers", api_fund_scale_managers, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/fees_dq", api_fund_fees_dq, methods=["GET"]),
        Route("/api/compare", api_compare, methods=["GET"]),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/status/dq_samples", api_status_dq_samples, methods=["GET"]),
        Route("/api/export/screener.csv", api_export_screener_csv, methods=["GET"]),
        Route("/", spa_serve, methods=["GET"]),
        Route("/{path:path}", spa_serve, methods=["GET"]),
    ]
    return Starlette(debug=False, routes=routes, middleware=middleware)


app = create_app()
