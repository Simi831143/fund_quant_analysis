"""Shared JSON serialization, query-parameter parsing, TTL cache & search helpers for `FinBase` API.

Strictly read-only; zero `sqlalchemy`, `streamlit`, collector, or network imports.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal
import json
import math
import threading
import time
from typing import Any, Callable

import numpy as np
import pandas as pd
from starlette.responses import Response

from ..dashboard.repo import (
    fetch_fund_search_catalog,
    fetch_manager_search_catalog,
    fetch_snapshot_meta,
    fetch_stock_search_catalog,
)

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

VALID_NAV_TYPES = frozenset({"adj_nav", "unit_nav", "accum_nav"})

PRESET_ALIAS: dict[str, str] = {
    "1m": "近1月", "3m": "近3月", "6m": "近6月", "ytd": "今年以来",
    "1y": "近1年", "2y": "近2年", "3y": "近3年", "5y": "近5年",
    "all": "全部", "inception": "全部", "max": "全部", "common": "共同区间", "custom": "自定义",
}

_FEATURED_CODES: tuple[str, ...] = (
    "000001.OF", "110011.OF", "510300.SH", "000198.OF", "510500.SH", "588000.SH",
    "159915.SZ", "511010.SH", "110022.OF", "005827.OF", "161725.SZ", "000686.OF",
)


class _TTLCache:
    """Thread-safe bounded LRU+TTL cache with zero third-party dependencies."""

    def __init__(self, maxsize: int = 320, ttl_seconds: float = 600.0) -> None:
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


def cached_snapshot_meta(bypass: bool = False) -> dict:
    return _CACHE.get_or_set("snapshot_meta", fetch_snapshot_meta, ttl=300, bypass=bypass)


def resolve_snapshot(raw_date: str | None) -> date:
    meta = cached_snapshot_meta()
    return _parse_date(raw_date) or (meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today())


def _norm_preset(raw: str | None, default: str = "全部") -> str:
    s = (raw or "").strip()
    return PRESET_ALIAS.get(s.lower(), s) if s else default


def _clean_scalar(v: Any) -> Any:
    """Convert numpy/pandas/Decimal/date scalars into strict JSON-safe primitives."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return int(v)
    if isinstance(v, (Decimal, float, np.floating)):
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
    return [{c: _clean_scalar(v) for c, v in zip(cols, row)} for row in df.itertuples(index=False, name=None)]


def _json_response(payload: Any, *, status_code: int = 200, cache_max_age: int = 0) -> Response:
    body = json.dumps(_clean_scalar(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": f"public, max-age={cache_max_age}" if cache_max_age > 0 else "no-store",
    }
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
    return (s in ("1", "true", "yes", "on")) if s else default


def _parse_csv_param(raw: str | None) -> list[str]:
    return [x.strip() for x in raw.split(",") if x.strip()] if raw else []


def _sanitize_code(raw: str) -> str:
    c = (raw or "").strip().upper()
    if not c or len(c) > 24:
        return ""
    return c if all(ch.isalnum() or ch in "._!-" for ch in c) else ""


def search_funds_fast(q: str, *, limit: int = 20, include_delisted: bool = True, eng: Any = None) -> list[dict[str, Any]]:
    idx = _CACHE.get_or_set("search_index", lambda: fetch_fund_search_catalog(eng=eng), ttl=900)
    ql = (q or "").strip().lower()
    if not ql:
        featured = set(_FEATURED_CODES)
        rank_map = {c: i for i, c in enumerate(_FEATURED_CODES)}
        hits = sorted((r for r in idx if r[0] in featured), key=lambda r: rank_map.get(r[0], 99))
        return [
            {"ts_code": r[0], "name": r[1], "management": r[2], "fund_type": r[3], "market": r[4], "status": r[5]}
            for r in hits[:limit]
        ]

    scored: list[tuple[int, str, tuple]] = []
    for r in idx:
        if not include_delisted and r[5] == "D":
            continue
        code_l, text_l, name_l = r[6], r[7], r[1].lower()
        status_pen = 0 if r[5] == "L" else (5 if r[5] == "UNKNOWN" else 10)
        if code_l == ql or code_l.split(".")[0] == ql:
            sc = status_pen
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


def search_managers_fast(q: str, *, limit: int = 5, eng: Any = None) -> list[dict[str, Any]]:
    ql = (q or "").strip().lower()
    if not ql:
        return []
    cat = _CACHE.get_or_set("mgr_search_cat", lambda: fetch_manager_search_catalog(eng=eng), ttl=900)
    scored: list[tuple[int, int, dict]] = []
    for m in cat:
        nm_l, co_l = m["name"].lower(), m["company"].lower()
        if nm_l == ql:
            sc = 0
        elif nm_l.startswith(ql):
            sc = 10
        elif ql in nm_l:
            sc = 20
        elif len(ql) >= 2 and ql in co_l:
            sc = 40
        else:
            continue
        scored.append((sc, -m["active_cnt"], m))
    scored.sort(key=lambda x: (x[0], x[1], x[2]["name"]))
    return [x[2] for x in scored[:limit]]


def search_stocks_fast(q: str, *, limit: int = 5, eng: Any = None) -> tuple[str | None, list[dict[str, Any]]]:
    ql = (q or "").strip().lower()
    if not ql:
        return None, []
    rep_d, cat = _CACHE.get_or_set("stk_search_cat", lambda: fetch_stock_search_catalog(eng=eng), ttl=900)
    scored: list[tuple[int, int, dict]] = []
    for s in cat:
        sym_l, bare_l, nm_l = s["symbol"].lower(), s["bare"].lower(), s["stock_name"].lower()
        if bare_l == ql or sym_l == ql:
            sc = 0
        elif nm_l == ql:
            sc = 5
        elif bare_l.startswith(ql) or nm_l.startswith(ql):
            sc = 15
        elif ql in nm_l or (len(ql) >= 3 and ql in sym_l):
            sc = 30
        else:
            continue
        scored.append((sc, -s["fund_cnt"], s))
    scored.sort(key=lambda x: (x[0], x[1], x[2]["symbol"]))
    return rep_d, [
        {"symbol": x[2]["symbol"], "stock_name": x[2]["stock_name"], "fund_cnt": x[2]["fund_cnt"]}
        for x in scored[:limit]
    ]
