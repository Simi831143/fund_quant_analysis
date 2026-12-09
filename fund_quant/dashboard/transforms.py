"""Pure offline deterministic data transforms for the M6 visualization dashboard.

Zero database access and zero Streamlit imports so every transform is unit-testable offline.
Reuses M5 deterministic helpers (`resolve_merged_net_asset`, `compute_drawdown_stats`,
`compute_money_7d_series`) to guarantee 100% numeric consistency with `docs/metrics.md`.
"""
from __future__ import annotations

import html
import math
from datetime import date, timedelta
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from ..calc.metrics import (
    DEFAULT_MAX_STALE_DAYS,
    compute_drawdown_stats,
    compute_money_7d_series,
    is_etf_feeder_name,
    resolve_merged_net_asset,
)

MAX_COMPARE_FUNDS = 5

WINDOW_LABELS: dict[str, str] = {
    "1w": "近1周",
    "1m": "近1月",
    "3m": "近3月",
    "6m": "近6月",
    "ytd": "今年以来",
    "1y": "近1年",
    "2y": "近2年",
    "3y": "近3年",
    "5y": "近5年",
    "inception": "成立以来",
}

STATUS_LABELS: dict[str, str] = {
    "L": "存续",
    "D": "已清盘",
    "UNKNOWN": "状态未知",
}

MARKET_LABELS: dict[str, str] = {
    "O": "场外",
    "E": "场内",
}

# Strict allow-list for screener ORDER BY (prevents SQL injection completely)
SCREENER_SORT_COLUMNS: dict[str, str] = {
    "latest_net_asset": "m.latest_net_asset",
    "total_return": "m.total_return",
    "ann_return": "m.ann_return",
    "max_drawdown": "m.max_drawdown",
    "volatility": "m.volatility",
    "downside_vol": "m.downside_vol",
    "sharpe": "m.sharpe",
    "sortino": "m.sortino",
    "calmar": "m.calmar",
    "beta": "m.beta",
    "alpha": "m.alpha",
    "tracking_error": "m.tracking_error",
    "info_ratio": "m.info_ratio",
    "monthly_win_rate": "m.monthly_win_rate",
    "peer_percentile": "m.peer_percentile",
    "total_fee_rate_pct": "m.total_fee_rate_pct",
    "top10_holding_ratio": "m.top10_holding_ratio",
    "mgr_tenure_years": "m.mgr_tenure_years",
    "scale_change_qoq": "m.scale_change_qoq",
    "scale_change_yoy": "m.scale_change_yoy",
    "money_7d_yield_mean": "m.money_7d_yield_mean",
    "money_7d_yield_latest": "m.money_7d_yield_latest",
    "found_date": "f.found_date",
    "ts_code": "f.ts_code",
}

SORT_FIELD_LABELS: dict[str, str] = {
    "latest_net_asset": "最新规模（合并）",
    "total_return": "区间收益",
    "ann_return": "年化收益",
    "max_drawdown": "最大回撤",
    "volatility": "年化波动率",
    "sharpe": "夏普比率",
    "sortino": "索提诺比率",
    "calmar": "卡玛比率",
    "alpha": "Alpha（年化）",
    "beta": "Beta",
    "tracking_error": "跟踪误差",
    "info_ratio": "信息比率",
    "monthly_win_rate": "月度胜率",
    "peer_percentile": "同类排名百分位",
    "total_fee_rate_pct": "综合年费率(%)",
    "top10_holding_ratio": "前十大持仓占比",
    "mgr_tenure_years": "经理任期（年）",
    "scale_change_qoq": "规模环比",
    "scale_change_yoy": "规模同比",
    "money_7d_yield_mean": "货基7日年化均值",
    "money_7d_yield_latest": "货基最新7日年化",
    "found_date": "成立日期",
    "ts_code": "基金代码",
}

# Strictly objective deterministic filter shortcuts for everyday usability (ZERO scoring/picking!)
QUICK_LENSES: dict[str, dict] = {
    "全部": {},
    "百亿大盘": {"min_scale_yi": 100.0},
    "场内 ETF/LOF": {"markets": ("E",)},
    "偏股权益": {"fund_types": ("股票型", "混合型")},
    "债券固收": {"fund_types": ("债券型",)},
    "货币现金": {"fund_types": ("货币型", "短期理财债券型")},
    "低费率 ≤0.5%": {"max_fee_pct": 0.5},
    "老牌 ≥5年": {"min_age_years": 5.0},
}


def value_tone(val) -> str:
    """Return domestic CSS semantic tone (`pos`=red, `neg`=green, `muted`=missing, `''`=zero)."""
    fv = _to_float(val)
    if fv is None:
        return "muted"
    if fv > 1e-12:
        return "pos"
    if fv < -1e-12:
        return "neg"
    return ""


def truncate_fund_name(name: str, max_len: int = 10) -> str:
    """Truncate long Chinese fund names cleanly without dangling open parens/punctuation."""
    s = str(name or "").strip()
    if not s or max_len <= 0 or len(s) <= max_len:
        return s
    cut = s[:max_len]
    # Avoid cutting right inside a trailing short parenthetical tag like "(QD" or "（LO"
    for open_ch, close_ch in (("(", ")"), ("（", "）")):
        pos = cut.rfind(open_ch)
        if pos >= 2 and close_ch not in cut[pos:]:
            cut = cut[:pos]
    cut = cut.rstrip(" (（-·—_/、，,")
    if not cut:
        cut = s[:max_len]
    return cut + "…"


def build_compare_matrix_html(
    codes: Sequence[str],
    header_labels: Mapping[str, str],
    colors: Sequence[str],
    sections: Sequence[tuple[str, Sequence[dict]]],
    *,
    full_labels: Mapping[str, str] | None = None,
) -> str:
    """Render an HTML-escaped side-by-side comparison matrix highlighting objective row extremes.

    Strictly highlights mathematical max/min per row (e.g., higher return, smaller fee, less
    negative drawdown) when `len(valid) >= 2` — ZERO weighted composite scoring or ranking models.
    Each row spec dict: `label`, `texts` (list[str]), optional `nums` (list[float|None]),
    optional `extreme` (`'max'` | `'min'` | None), optional `signed_color` (bool).
    """
    th_cells = ["<th>指标维度</th>"]
    for idx, c in enumerate(codes):
        col_hex = html.escape(colors[idx % len(colors)], quote=True)
        lbl = html.escape(str(header_labels.get(c, c)), quote=True)
        full_tip = html.escape(str((full_labels or header_labels).get(c, c)), quote=True)
        code_esc = html.escape(str(c), quote=True)
        th_cells.append(
            f'<th title="{full_tip} ({code_esc})"><span style="display:inline-block;width:7px;height:7px;border-radius:50%;'
            f'background:{col_hex};margin-right:5px;vertical-align:middle;"></span>'
            f'{lbl}<br><span style="font-size:0.68rem;font-weight:500;color:#7B8798;">{code_esc}</span></th>'
        )
    colspan = len(codes) + 1
    body_rows: list[str] = []
    for sec_name, rows in sections:
        body_rows.append(f'<tr class="sec-row"><td colspan="{colspan}">{html.escape(sec_name)}</td></tr>')
        for row in rows:
            lbl = html.escape(str(row["label"]), quote=True)
            texts = row["texts"]
            nums = row.get("nums")
            extreme = row.get("extreme")
            signed_color = bool(row.get("signed_color", False))
            best_idx: set[int] = set()
            if nums is not None and extreme in ("max", "min"):
                valid = [(i, _to_float(v)) for i, v in enumerate(nums)]
                valid_nn = [(i, v) for i, v in valid if v is not None]
                if len(valid_nn) >= 2:
                    target = max(v for _, v in valid_nn) if extreme == "max" else min(v for _, v in valid_nn)
                    # Only highlight when not all tied
                    other = min(v for _, v in valid_nn) if extreme == "max" else max(v for _, v in valid_nn)
                    if abs(target - other) > 1e-12:
                        best_idx = {i for i, v in valid_nn if abs(v - target) <= 1e-12}
            tds = [f"<td>{lbl}</td>"]
            for i, txt in enumerate(texts):
                classes: list[str] = []
                if i in best_idx:
                    classes.append("best")
                if signed_color and nums is not None and i < len(nums):
                    fv = _to_float(nums[i])
                    if fv is not None:
                        if fv > 1e-12:
                            classes.append("pos")
                        elif fv < -1e-12:
                            classes.append("neg")
                cls_attr = f' class="{" ".join(classes)}"' if classes else ""
                tds.append(f"<td{cls_attr}>{html.escape(str(txt), quote=True)}</td>")
            body_rows.append(f"<tr>{''.join(tds)}</tr>")

    return (
        '<div class="fq-cmp-table-wrap">'
        '<table class="fq-cmp-table">'
        f'<thead><tr>{"".join(th_cells)}</tr></thead>'
        f'<tbody>{"".join(body_rows)}</tbody>'
        '</table></div>'
    )


# ---------------------------------------------------------------------
# Formatting helpers (pandas 3.x / Decimal / NaN safe)
# ---------------------------------------------------------------------


def _to_float(val) -> float | None:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def format_pct(val, digits: int = 2, *, signed: bool = False, already_pct: bool = False) -> str:
    fv = _to_float(val)
    if fv is None:
        return "—"
    pv = fv if already_pct else fv * 100.0
    sign = "+" if (signed and pv > 0) else ""
    return f"{sign}{pv:.{digits}f}%"


def format_ratio(val, digits: int = 3) -> str:
    fv = _to_float(val)
    if fv is None:
        return "—"
    return f"{fv:.{digits}f}"


def format_yi(val_yuan, digits: int = 2) -> str:
    """Format RMB yuan to 亿元."""
    fv = _to_float(val_yuan)
    if fv is None:
        return "—"
    return f"{fv / 1e8:,.{digits}f} 亿"


def format_rank(rank, count, pct=None) -> str:
    rk = _to_float(rank)
    cnt = _to_float(count)
    if rk is None or cnt is None or cnt <= 0:
        return "—"
    base = f"{int(rk)} / {int(cnt)}"
    pv = _to_float(pct)
    if pv is not None:
        return f"{base}（前 {pv * 100:.1f}%）"
    return base


def _to_date_ordinal_array(dates: Sequence[date]) -> np.ndarray:
    out = np.empty(len(dates), dtype=np.int64)
    for i, d in enumerate(dates):
        if isinstance(d, pd.Timestamp):
            out[i] = d.date().toordinal()
        else:
            out[i] = d.toordinal()
    return out


# ---------------------------------------------------------------------
# Curve & time-series transforms
# ---------------------------------------------------------------------


def compute_drawdown_curve(
    dates: Sequence[date],
    navs: Sequence[float],
) -> tuple[pd.DataFrame, dict | None]:
    """Compute underwater drawdown series `(nav / cummax - 1)` and exact peak/trough/recovery summary."""
    if len(dates) == 0 or len(dates) != len(navs):
        return pd.DataFrame(columns=["nav_date", "nav", "cummax", "drawdown"]), None

    df = pd.DataFrame({"nav_date": list(dates), "nav": pd.to_numeric(list(navs), errors="coerce")})
    df = df.dropna(subset=["nav_date", "nav"])
    df = df[df["nav"] > 0].sort_values("nav_date").drop_duplicates("nav_date", keep="last").reset_index(drop=True)
    if df.empty:
        return pd.DataFrame(columns=["nav_date", "nav", "cummax", "drawdown"]), None

    arr = df["nav"].to_numpy(dtype=np.float64)
    ords = _to_date_ordinal_array(df["nav_date"].tolist())
    cummax = np.maximum.accumulate(arr)
    dd = arr / cummax - 1.0
    df["cummax"] = cummax
    df["drawdown"] = np.where(dd >= -1e-15, 0.0, dd)

    mdd, peak_d, trough_d, rec_d, cur_dd = compute_drawdown_stats(ords, arr)
    summary = {
        "max_drawdown": mdd,
        "peak_date": peak_d,
        "trough_date": trough_d,
        "recovery_date": rec_d,
        "current_drawdown": cur_dd,
    }
    return df, summary


def compute_rolling_1y_return(
    dates: Sequence[date],
    navs: Sequence[float],
    *,
    window_days: int = 365,
    max_lag_days: int = DEFAULT_MAX_STALE_DAYS,
) -> pd.DataFrame:
    """Compute rolling 1-year return strictly on actual NAV dates (no forward-fill).

    For each date `t`, anchors `s = latest nav_date <= t - window_days`. Emits `nav_t / nav_s - 1`
    iff `(t - window_days - s) <= max_lag_days` (same blackout guard as M5 `docs/metrics.md`).
    """
    cols = ["nav_date", "start_date", "cal_days", "rolling_return"]
    if len(dates) < 2 or len(dates) != len(navs):
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame({"nav_date": list(dates), "nav": pd.to_numeric(list(navs), errors="coerce")})
    df = df.dropna(subset=["nav_date", "nav"])
    df = df[df["nav"] > 0].sort_values("nav_date").drop_duplicates("nav_date", keep="last").reset_index(drop=True)
    if len(df) < 2:
        return pd.DataFrame(columns=cols)

    ords = _to_date_ordinal_array(df["nav_date"].tolist())
    vals = df["nav"].to_numpy(dtype=np.float64)
    targets = ords - window_days
    s_idx = np.searchsorted(ords, targets, side="right") - 1
    valid = s_idx >= 0
    if not np.any(valid):
        return pd.DataFrame(columns=cols)

    t_pos = np.flatnonzero(valid)
    s_pos = s_idx[t_pos]
    lags = targets[t_pos] - ords[s_pos]
    ok = (lags <= max_lag_days) & (s_pos < t_pos)
    t_pos = t_pos[ok]
    s_pos = s_pos[ok]
    if len(t_pos) == 0:
        return pd.DataFrame(columns=cols)

    rets = vals[t_pos] / vals[s_pos] - 1.0
    return pd.DataFrame({
        "nav_date": [date.fromordinal(int(o)) for o in ords[t_pos]],
        "start_date": [date.fromordinal(int(o)) for o in ords[s_pos]],
        "cal_days": (ords[t_pos] - ords[s_pos]).astype(int),
        "rolling_return": rets,
    })


def compute_money_7d_frame(dates: Sequence[date], adj_src: Sequence[float]) -> pd.DataFrame:
    """Wrap M5 `compute_money_7d_series` into a sorted DataFrame for Plotly rendering."""
    cols = ["nav_date", "y7d"]
    if len(dates) < 2 or len(dates) != len(adj_src):
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame({"nav_date": list(dates), "val": pd.to_numeric(list(adj_src), errors="coerce")})
    df = df.dropna(subset=["nav_date", "val"])
    df = df[df["val"] > 0].sort_values("nav_date").drop_duplicates("nav_date", keep="last").reset_index(drop=True)
    if len(df) < 2:
        return pd.DataFrame(columns=cols)
    ords = _to_date_ordinal_array(df["nav_date"].tolist())
    vals = df["val"].to_numpy(dtype=np.float64)
    yo, yv = compute_money_7d_series(ords, vals)
    if len(yo) == 0:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame({
        "nav_date": [date.fromordinal(int(o)) for o in yo],
        "y7d": yv,
    })


def clamp_compare_codes(codes: Iterable[str], *, max_funds: int = MAX_COMPARE_FUNDS) -> list[str]:
    """Deduplicate preserving order and enforce the M6 maximum of 5 comparison funds."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in codes:
        c = str(raw).strip()
        if c and c not in seen:
            seen.add(c)
            out.append(c)
            if len(out) >= max_funds:
                break
    return out


def normalize_nav_series(
    series_map: Mapping[str, pd.DataFrame],
    *,
    date_col: str = "nav_date",
    val_col: str = "nav",
    start_date: date | None = None,
    end_date: date | None = None,
    common_start: bool = True,
    base: float = 1.0,
) -> tuple[dict[str, pd.DataFrame], date | None, date | None]:
    """Normalize multiple NAV/index series to `base` (default `1.0`) at each curve's start point.

    When `common_start=True`, aligns all series to `max(min_date_i, start_date)` so every curve
    begins on the shared overlap horizon (`cum_return = norm / base - 1`). Does NOT forward-fill
    missing dates inside any series.
    """
    cleaned: dict[str, pd.DataFrame] = {}
    for key, raw_df in series_map.items():
        if raw_df is None or raw_df.empty or date_col not in raw_df.columns or val_col not in raw_df.columns:
            continue
        sub = raw_df[[date_col, val_col]].copy()
        sub[val_col] = pd.to_numeric(sub[val_col], errors="coerce")
        sub = sub.dropna(subset=[date_col, val_col])
        sub = sub[sub[val_col] > 0]
        if sub.empty:
            continue
        sub[date_col] = [d.date() if isinstance(d, pd.Timestamp) else d for d in sub[date_col].tolist()]
        if start_date is not None:
            sub = sub[sub[date_col] >= start_date]
        if end_date is not None:
            sub = sub[sub[date_col] <= end_date]
        sub = sub.sort_values(date_col).drop_duplicates(date_col, keep="last").reset_index(drop=True)
        if not sub.empty:
            cleaned[key] = sub

    if not cleaned:
        return {}, None, None

    eff_start: date | None = None
    eff_end: date | None = None
    if common_start and len(cleaned) >= 2:
        eff_start = max(df[date_col].iloc[0] for df in cleaned.values())
        eff_end = min(df[date_col].iloc[-1] for df in cleaned.values())
        if eff_start > eff_end:
            # No overlapping period — fall back to each curve's own start without fabricating data
            eff_start = min(df[date_col].iloc[0] for df in cleaned.values())
            eff_end = max(df[date_col].iloc[-1] for df in cleaned.values())
            common_start = False
    else:
        eff_start = min(df[date_col].iloc[0] for df in cleaned.values())
        eff_end = max(df[date_col].iloc[-1] for df in cleaned.values())

    out: dict[str, pd.DataFrame] = {}
    for key, df in cleaned.items():
        s = df[df[date_col] >= eff_start].reset_index(drop=True) if common_start else df.copy()
        if s.empty:
            continue
        v0 = float(s[val_col].iloc[0])
        if v0 <= 0:
            continue
        vals = s[val_col].to_numpy(dtype=np.float64)
        s["norm"] = (vals / v0) * base
        s["cum_return"] = vals / v0 - 1.0
        out[key] = s

    return out, eff_start, eff_end


def date_range_preset(max_date: date, preset: str) -> date | None:
    """Convert UI horizon label into starting date `<= max_date` (or `None` for all)."""
    mapping = {
        "近1周": 7,
        "近1月": 31,
        "近3月": 92,
        "近6月": 183,
        "近1年": 365,
        "近2年": 730,
        "近3年": 1096,
        "近5年": 1826,
        "近10年": 3653,
    }
    if preset == "今年以来":
        return date(max_date.year - 1, 12, 31)
    days = mapping.get(preset)
    if days is None:
        return None
    return max_date - timedelta(days=days)


# ---------------------------------------------------------------------
# Holdings, allocations, scale & manager timeline transforms
# ---------------------------------------------------------------------


def deduplicate_allocation_sources(
    df: pd.DataFrame,
    *,
    preferred_sources: Sequence[str] = ("akshare_xq", "akshare", "akshare_cninfo", "tushare"),
) -> pd.DataFrame:
    """Pick one winning `(source, ann_date)` per `end_date` so stacked allocation bars never double-count."""
    if df is None or df.empty or "end_date" not in df.columns:
        return pd.DataFrame()
    work = df.copy()
    prio = {s: i for i, s in enumerate(preferred_sources)}
    work["_sprio"] = work["source"].map(lambda x: prio.get(str(x), 99)) if "source" in work.columns else 0
    if "ann_date" in work.columns:
        work["_ann"] = work["ann_date"].map(lambda x: x if pd.notna(x) else date(1900, 1, 1))
    else:
        work["_ann"] = date(1900, 1, 1)

    winners: dict = {}
    for ed, grp in work.groupby("end_date", sort=True):
        # Lowest _sprio wins; within same source, latest _ann wins
        best_sp = int(grp["_sprio"].min())
        sub = grp[grp["_sprio"] == best_sp]
        best_ann = sub["_ann"].max()
        winners[ed] = (best_sp, best_ann)

    mask = [
        (int(sp), ann) == winners[ed]
        for ed, sp, ann in zip(work["end_date"], work["_sprio"], work["_ann"])
    ]
    return work.loc[mask].drop(columns=["_sprio", "_ann"]).reset_index(drop=True)


def prepare_industry_area_frame(df: pd.DataFrame, *, top_n: int = 8) -> pd.DataFrame:
    """Aggregate industry allocation into Top-N industries (by latest/mean weight) + '其他行业'."""
    cols = ["end_date", "industry", "nav_ratio"]
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)
    work = deduplicate_allocation_sources(df)
    if work.empty:
        return pd.DataFrame(columns=cols)
    work["nav_ratio"] = pd.to_numeric(work["nav_ratio"], errors="coerce")
    work = work.dropna(subset=["end_date", "industry", "nav_ratio"])
    if work.empty:
        return pd.DataFrame(columns=cols)

    # Deduplicate same (end_date, industry) defensively
    work = work.groupby(["end_date", "industry"], as_index=False)["nav_ratio"].sum()
    rank_score = work.groupby("industry")["nav_ratio"].mean().sort_values(ascending=False)
    top_inds = set(rank_score.head(top_n).index.tolist())
    work["industry_grp"] = work["industry"].where(work["industry"].isin(top_inds), "其他行业")
    out = work.groupby(["end_date", "industry_grp"], as_index=False)["nav_ratio"].sum()
    out = out.rename(columns={"industry_grp": "industry"}).sort_values(["end_date", "industry"]).reset_index(drop=True)
    return out


def compute_top10_display_table(
    df_hold: pd.DataFrame,
    *,
    merged_net_asset: float | None,
    fund_name: str | None,
) -> tuple[pd.DataFrame, float | None, str | None]:
    """Format top-10 stock holdings table with exact M5 denominator (`merged_net_asset`).

    Returns `(display_df, total_ratio_pct, note)`.
    - For Tushare ETF feeder funds (`%联接%`), omits bogus master-ETF `占净值比(%)` with a clear note.
    """
    if df_hold is None or df_hold.empty:
        return pd.DataFrame(), None, None

    work = df_hold.copy()
    src = str(work["source"].iloc[0]) if "source" in work.columns else "tushare"
    is_feeder_ts = (src == "tushare") and is_etf_feeder_name(fund_name)
    work["mkv_num"] = pd.to_numeric(work["mkv"], errors="coerce")
    mult = 10000.0 if src == "akshare" else 1.0
    work["mkv_wan"] = (work["mkv_num"] * mult) / 10000.0  # unified 万元

    note: str | None = None
    total_pct: float | None = None
    if is_feeder_ts:
        work["calc_nav_pct"] = np.nan
        note = "该基金为 ETF 联接基金（主要持有目标母 ETF），Tushare 返回的股票市值为母 ETF 口径，按 M5 规范不计算占本基金净值比。"
    elif merged_net_asset is not None and merged_net_asset > 0:
        pct_vals = (work["mkv_num"] * mult) / float(merged_net_asset) * 100.0
        s_pct = float(pct_vals.sum(skipna=True)) if pct_vals.notna().any() else math.nan
        if math.isfinite(s_pct) and 0.0 <= s_pct <= 100.0:
            work["calc_nav_pct"] = pct_vals.round(2)
            total_pct = round(s_pct, 2)
        elif src == "akshare" and "stk_mkv_ratio" in work.columns:
            raw_r = pd.to_numeric(work["stk_mkv_ratio"], errors="coerce")
            work["calc_nav_pct"] = raw_r.round(2)
            sr = float(raw_r.sum(skipna=True))
            if math.isfinite(sr) and 0.0 <= sr <= 100.0:
                total_pct = round(sr, 2)
        else:
            work["calc_nav_pct"] = np.nan
            note = "该报告期市值合计超过合并净资产 100%，按 M5 规范占净值比置空。"
    elif src == "akshare" and "stk_mkv_ratio" in work.columns:
        raw_r = pd.to_numeric(work["stk_mkv_ratio"], errors="coerce")
        work["calc_nav_pct"] = raw_r.round(2)
        sr = float(raw_r.sum(skipna=True))
        if math.isfinite(sr) and 0.0 <= sr <= 100.0:
            total_pct = round(sr, 2)
    else:
        work["calc_nav_pct"] = np.nan
        note = "缺少同报告期全基金合并净资产，暂无法换算占净值比。"

    sort_col = "rank" if ("rank" in work.columns and work["rank"].notna().any()) else "mkv_wan"
    asc = sort_col == "rank"
    work = work.sort_values(sort_col, ascending=asc, na_position="last").head(10).reset_index(drop=True)
    return work, total_pct, note


def compute_merged_scale_series(
    df_group_scale: pd.DataFrame,
    *,
    self_ts_code: str,
) -> pd.DataFrame:
    """Build whole-fund merged `net_asset_yi` + self `fd_share_yi` series.

    Prefers quarter-end dates for smooth continuity across Tushare's 2026-03-31 -> 2026-06-30
    per-share to whole-fund merged regime shift (using M5 `resolve_merged_net_asset`).
    For funds with ZERO quarter-end rows (e.g. newly launched ETFs with daily shares only),
    gracefully falls back to actual reported dates (`is_quarterly=False`), keeping up to ~120
    representative points (month-ends + latest) if the daily series is long.
    """
    cols = ["end_date", "merged_net_asset_yi", "self_share_yi", "share_count_in_group", "is_quarterly"]
    if df_group_scale is None or df_group_scale.empty:
        return pd.DataFrame(columns=cols)

    work = df_group_scale.copy()
    work["net_asset_f"] = pd.to_numeric(work["net_asset"], errors="coerce")
    work["fd_share_f"] = pd.to_numeric(work["fd_share"], errors="coerce")
    work["end_date"] = [d.date() if isinstance(d, pd.Timestamp) else d for d in work["end_date"].tolist()]

    self_rows = work[work["ts_code"] == self_ts_code]
    self_max_d = self_rows["end_date"].max() if not self_rows.empty else None

    q_md = {(3, 31), (6, 30), (9, 30), (12, 31)}
    q_self = self_rows[[(d.month, d.day) in q_md for d in self_rows["end_date"]]]
    q_work = work[[(d.month, d.day) in q_md for d in work["end_date"]]]
    if self_max_d is not None:
        q_work = q_work[q_work["end_date"] <= self_max_d]

    has_q = (
        not q_work[q_work["net_asset_f"] > 0].empty
        or not q_self[q_self["fd_share_f"] > 0].empty
    )

    if has_q:
        use_work = q_work
        use_self = q_self
        is_quarterly = True
    else:
        use_work = work[work["end_date"] <= self_max_d] if self_max_d is not None else work
        use_self = self_rows
        is_quarterly = False

    na_rows: dict[date, tuple[float | None, int]] = {}
    for ed, grp in use_work.groupby("end_date", sort=True):
        vals = grp["net_asset_f"].dropna()
        vals = vals[vals > 0].tolist()
        if vals:
            mna = resolve_merged_net_asset(vals)
            na_rows[ed] = (mna / 1e8 if mna is not None else None, len(vals))

    # Self share in 亿份 (Tushare fd_share unit is 万份 -> / 10000)
    share_map: dict[date, float | None] = {}
    for _, r in use_self.iterrows():
        sv = _to_float(r["fd_share_f"])
        if sv is not None and sv > 0:
            share_map[r["end_date"]] = sv / 10_000.0

    all_dates = sorted(set(na_rows.keys()) | set(share_map.keys()))
    if not all_dates:
        return pd.DataFrame(columns=cols)

    # Downsample very long non-quarterly daily share series to month-ends + latest for clean charts
    if not is_quarterly and len(all_dates) > 120:
        by_ym: dict[tuple[int, int], date] = {}
        for d in all_dates:
            by_ym[(d.year, d.month)] = d
        all_dates = sorted(set(by_ym.values()) | {all_dates[0], all_dates[-1]})

    records = []
    for d in all_dates:
        mna_yi, cnt = na_rows.get(d, (None, 0))
        records.append({
            "end_date": d,
            "merged_net_asset_yi": mna_yi,
            "self_share_yi": share_map.get(d),
            "share_count_in_group": cnt,
            "is_quarterly": is_quarterly,
        })
    return pd.DataFrame(records)


def prepare_manager_timeline(
    df_mgr: pd.DataFrame,
    *,
    as_of_date: date,
    fund_close_date: date | None = None,
) -> tuple[pd.DataFrame, int]:
    """Prepare manager Gantt intervals, counting rows with missing `begin_date` without fabricating."""
    cols = ["name", "person_key", "begin_date", "plot_end", "is_current", "tenure_years", "edu", "gender"]
    if df_mgr is None or df_mgr.empty:
        return pd.DataFrame(columns=cols), 0

    work = df_mgr.copy()
    null_begin_cnt = int(work["begin_date"].isna().sum())
    work = work[work["begin_date"].notna()].copy()
    if work.empty:
        return pd.DataFrame(columns=cols), null_begin_cnt

    cap_date = min(as_of_date, fund_close_date) if fund_close_date is not None else as_of_date
    records = []
    for _, r in work.iterrows():
        bd = r["begin_date"].date() if isinstance(r["begin_date"], pd.Timestamp) else r["begin_date"]
        raw_ed = r["end_date"]
        has_ed = raw_ed is not None and not pd.isna(raw_ed)
        ed = (raw_ed.date() if isinstance(raw_ed, pd.Timestamp) else raw_ed) if has_ed else cap_date
        if ed < bd:
            ed = bd
        is_cur = (not has_ed) and (fund_close_date is None or fund_close_date >= as_of_date)
        records.append({
            "name": str(r["name"]),
            "person_key": str(r["person_key"]) if pd.notna(r.get("person_key")) else "",
            "begin_date": bd,
            "plot_end": ed,
            "is_current": is_cur,
            "tenure_years": round((ed - bd).days / 365.25, 2),
            "edu": str(r["edu"]) if pd.notna(r.get("edu")) else "—",
            "gender": str(r["gender"]) if pd.notna(r.get("gender")) else "—",
        })
    out = pd.DataFrame(records).sort_values(["begin_date", "name"]).reset_index(drop=True)
    return out, null_begin_cnt


def escape_ilike(pattern: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters (`\\`, `%`, `_`) so user searches match literally."""
    return pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# SQL expression for active fund age in calendar days (caps delisted funds at their close date)
ACTIVE_AGE_DAYS_SQL = (
    "GREATEST(0, ("
    "CASE WHEN f.status = 'D' "
    "THEN LEAST(:snap_d, COALESCE(LEAST(f.delist_date, f.due_date), :snap_d)) "
    "ELSE :snap_d END"
    " - f.found_date))"
)


def build_screener_where_sql(
    *,
    search: str = "",
    fund_types: Sequence[str] = (),
    markets: Sequence[str] = (),
    include_delisted: bool = False,
    include_unknown_status: bool = False,
    main_share_only: bool = False,
    only_complete: bool = False,
    min_scale_yi: float | None = None,
    max_scale_yi: float | None = None,
    min_age_years: float | None = None,
    max_age_years: float | None = None,
    min_return_pct: float | None = None,
    max_return_pct: float | None = None,
    min_ann_return_pct: float | None = None,
    max_drawdown_pct: float | None = None,
    min_sharpe: float | None = None,
    max_fee_pct: float | None = None,
    min_mgr_tenure: float | None = None,
    max_peer_pct: float | None = None,
    snapshot_date: date | None = None,
) -> tuple[str, dict]:
    """Build strictly parameterized SQL WHERE clause fragments for the screener query.

    `max_drawdown_pct` is entered as a positive max loss magnitude (e.g. `20.0` => `max_drawdown >= -0.20`).
    """
    clauses: list[str] = []
    params: dict = {}

    # Status handling: default strictly excludes delisted ('D') & unknown (NULL) funds (HANDOFF §7 M6)
    allowed_status = ["L"]
    if include_delisted:
        allowed_status.append("D")
    if include_unknown_status:
        clauses.append("(f.status = ANY(:statuses) OR f.status IS NULL)")
    else:
        clauses.append("f.status = ANY(:statuses)")
    params["statuses"] = allowed_status

    q = search.strip()
    if q:
        clauses.append(
            "(f.ts_code ILIKE :q ESCAPE '\\' OR f.name ILIKE :q ESCAPE '\\' "
            "OR COALESCE(f.management, '') ILIKE :q ESCAPE '\\')"
        )
        params["q"] = f"%{escape_ilike(q)}%"

    if fund_types:
        clauses.append("f.fund_type = ANY(:ftypes)")
        params["ftypes"] = list(fund_types)

    if markets:
        clauses.append("f.market = ANY(:mkts)")
        params["mkts"] = list(markets)

    if main_share_only:
        clauses.append("(f.main_code = f.ts_code OR f.main_code IS NULL)")

    if only_complete:
        clauses.append("m.is_complete = true")

    if min_scale_yi is not None and min_scale_yi > 0:
        clauses.append("m.latest_net_asset >= :min_na")
        params["min_na"] = float(min_scale_yi) * 1e8
    if max_scale_yi is not None and max_scale_yi > 0:
        clauses.append("m.latest_net_asset <= :max_na")
        params["max_na"] = float(max_scale_yi) * 1e8

    if snapshot_date is not None:
        if min_age_years is not None and min_age_years > 0:
            clauses.append(f"f.found_date IS NOT NULL AND {ACTIVE_AGE_DAYS_SQL} >= :min_age_d")
            params["snap_d"] = snapshot_date
            params["min_age_d"] = int(round(float(min_age_years) * 365.25))
        if max_age_years is not None and max_age_years > 0:
            clauses.append(f"f.found_date IS NOT NULL AND {ACTIVE_AGE_DAYS_SQL} <= :max_age_d")
            params["snap_d"] = snapshot_date
            params["max_age_d"] = int(round(float(max_age_years) * 365.25))

    if min_return_pct is not None:
        clauses.append("m.total_return >= :min_ret")
        params["min_ret"] = float(min_return_pct) / 100.0
    if max_return_pct is not None:
        clauses.append("m.total_return <= :max_ret")
        params["max_ret"] = float(max_return_pct) / 100.0
    if min_ann_return_pct is not None:
        clauses.append("m.ann_return >= :min_ann")
        params["min_ann"] = float(min_ann_return_pct) / 100.0
    if max_drawdown_pct is not None and max_drawdown_pct >= 0:
        # e.g. user specifies max drawdown magnitude <= 20% => m.max_drawdown >= -0.20
        clauses.append("m.max_drawdown IS NOT NULL AND m.max_drawdown >= :min_mdd")
        params["min_mdd"] = -abs(float(max_drawdown_pct)) / 100.0
    if min_sharpe is not None:
        clauses.append("m.sharpe >= :min_sh")
        params["min_sh"] = float(min_sharpe)
    if max_fee_pct is not None and max_fee_pct >= 0:
        clauses.append("m.total_fee_rate_pct IS NOT NULL AND m.total_fee_rate_pct <= :max_fee")
        params["max_fee"] = float(max_fee_pct)
    if min_mgr_tenure is not None and min_mgr_tenure > 0:
        clauses.append("m.mgr_tenure_years >= :min_ten")
        params["min_ten"] = float(min_mgr_tenure)
    if max_peer_pct is not None and 0 < max_peer_pct <= 100:
        clauses.append("m.peer_percentile IS NOT NULL AND m.peer_percentile <= :max_pp")
        params["max_pp"] = float(max_peer_pct) / 100.0

    return " AND ".join(clauses) if clauses else "TRUE", params


def resolve_sort_sql(sort_by: str, ascending: bool = False) -> str:
    """Resolve whitelisted sort column to safe SQL `ORDER BY` expression (`NULLS LAST`)."""
    col = SCREENER_SORT_COLUMNS.get(sort_by, "m.latest_net_asset")
    direction = "ASC" if ascending else "DESC"
    return f"{col} {direction} NULLS LAST, f.ts_code ASC"


def compute_return_correlation_matrix(
    series_map: Mapping[str, pd.DataFrame],
    codes: Sequence[str],
    *,
    date_col: str = "nav_date",
    val_col: str = "nav",
    min_overlap: int = 20,
) -> dict:
    """Compute pairwise Pearson daily-return correlation strictly on shared real NAV dates.

    Never forward-fills missing dates. Returns `None` for any pair with fewer than `min_overlap`
    overlapping daily return observations or zero variance.
    """
    code_list = list(codes)
    rets: dict[str, pd.Series] = {}
    for c in code_list:
        df = series_map.get(c)
        if df is None or df.empty or date_col not in df.columns or val_col not in df.columns:
            continue
        sub = df[[date_col, val_col]].copy()
        sub[val_col] = pd.to_numeric(sub[val_col], errors="coerce")
        sub = sub.dropna(subset=[date_col, val_col])
        sub = sub[sub[val_col] > 0].sort_values(date_col).drop_duplicates(date_col, keep="last")
        if len(sub) < 2:
            continue
        s = pd.Series(sub[val_col].to_numpy(dtype=np.float64), index=sub[date_col].tolist())
        r = s.pct_change().dropna()
        if not r.empty:
            rets[c] = r

    n = len(code_list)
    matrix: list[list[float | None]] = [[None] * n for _ in range(n)]
    overlap_days: list[list[int]] = [[0] * n for _ in range(n)]
    for i in range(n):
        ri = rets.get(code_list[i])
        for j in range(i, n):
            rj = rets.get(code_list[j])
            if ri is None or rj is None:
                continue
            if i == j:
                matrix[i][i] = 1.0
                overlap_days[i][i] = int(len(ri))
                continue
            common_idx = ri.index.intersection(rj.index)
            ov = int(len(common_idx))
            overlap_days[i][j] = ov
            overlap_days[j][i] = ov
            if ov < min_overlap:
                continue
            x = ri.loc[common_idx].to_numpy(dtype=np.float64)
            y = rj.loc[common_idx].to_numpy(dtype=np.float64)
            sx = float(np.std(x, ddof=1))
            sy = float(np.std(y, ddof=1))
            if sx <= 1e-12 or sy <= 1e-12:
                continue
            corr = float(np.corrcoef(x, y)[0, 1])
            if math.isfinite(corr):
                val = round(max(-1.0, min(1.0, corr)), 4)
                matrix[i][j] = val
                matrix[j][i] = val
    return {"codes": code_list, "matrix": matrix, "overlap_days": overlap_days, "min_overlap": int(min_overlap)}
