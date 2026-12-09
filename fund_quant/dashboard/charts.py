"""Editorial institutional Plotly figure builders for the M6 Research Workbench.

Clean horizontal-only hairline grids, subtle crosshair spikes, white floating hover cards,
minimal hover modebar, and zero clipping on legends/annotations.
"""
from __future__ import annotations

from datetime import date
from typing import Mapping

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .style import (
    ASSET_COLORS,
    BENCHMARK_COLOR,
    BRAND_SAPPHIRE,
    DRAWDOWN_FILL,
    DRAWDOWN_LINE,
    FONT_FAMILY,
    INDUSTRY_COLORS,
    NEG_COLOR,
    PALETTE,
    POS_COLOR,
)

# Clean minimal chart config (strip noisy Plotly logo / lasso buttons)
PLOTLY_CONFIG: dict = {
    "displayModeBar": "hover",
    "displaylogo": False,
    "modeBarButtonsToRemove": [
        "select2d", "lasso2d", "autoScale2d", "hoverClosestCartesian", "hoverCompareCartesian",
    ],
}


def _base_layout(
    title: str = "",
    *,
    height: int = 380,
    yaxis_title: str = "",
    hovermode: str = "x unified",
    show_legend: bool = True,
    margin: dict | None = None,
) -> dict:
    return dict(
        title=dict(text=title, font=dict(size=13, color="#0B1F3A"), x=0.0, xanchor="left") if title else None,
        height=height,
        margin=margin or dict(l=52, r=20, t=34 if show_legend else 18, b=34),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        font=dict(family=FONT_FAMILY, size=11.5, color="#475569"),
        hovermode=hovermode,
        hoverlabel=dict(
            bgcolor="rgba(255,255,255,0.97)",
            bordercolor="#D7DFEA",
            font=dict(family=FONT_FAMILY, size=11.5, color="#0F1B2D"),
        ),
        showlegend=show_legend,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0.0,
            bgcolor="rgba(255,255,255,0.0)",
            font=dict(size=11, color="#334155"),
            itemsizing="constant",
        ),
        xaxis=dict(
            showgrid=False,
            showline=True,
            linecolor="#E2E8F0",
            linewidth=1,
            zeroline=False,
            tickfont=dict(size=10.5, color="#64748B"),
            showspikes=True,
            spikemode="across",
            spikesnap="cursor",
            spikethickness=1,
            spikecolor="#CBD5E1",
            spikedash="dot",
        ),
        yaxis=dict(
            title=dict(text=yaxis_title, font=dict(size=11, color="#64748B")) if yaxis_title else None,
            showgrid=True,
            gridcolor="#EEF1F5",
            gridwidth=1,
            showline=False,
            zeroline=False,
            tickfont=dict(size=10.5, color="#64748B"),
        ),
    )


def fig_nav_curve(
    fund_df: pd.DataFrame,
    *,
    fund_label: str,
    nav_col_label: str,
    bmk_df: pd.DataFrame | None = None,
    bmk_label: str | None = None,
    normalized: bool = False,
    log_scale: bool = False,
    div_dates: list[date] | None = None,
    height: int = 380,
) -> go.Figure:
    """Plot single-fund NAV curve (raw or normalized to 1.0) with optional index overlay & log axis."""
    fig = go.Figure()
    has_bmk = bmk_df is not None and not bmk_df.empty and bool(bmk_label)
    if normalized:
        y_vals = fund_df["norm"]
        hover_tmpl = "%{y:.4f} (%{customdata:+.2f}%)<extra>%{fullData.name}</extra>"
        custom = fund_df["cum_return"] * 100.0
        y_title = "归一化净值 (起点=1.0)"
    else:
        y_vals = fund_df["nav"]
        hover_tmpl = "%{y:.4f}<extra>%{fullData.name}</extra>"
        custom = None
        y_title = f"{nav_col_label} (元)"

    fill_kw: dict = {}
    if not log_scale and not has_bmk and len(fund_df) >= 2:
        fill_kw = dict(fill="tozeroy", fillcolor="rgba(30, 86, 160, 0.065)")

    fig.add_trace(go.Scatter(
        x=fund_df["nav_date"],
        y=y_vals,
        customdata=custom,
        name=f"{fund_label} · {nav_col_label}",
        mode="lines",
        line=dict(color=BRAND_SAPPHIRE, width=2.2),
        hovertemplate=hover_tmpl,
        **fill_kw,
    ))

    if has_bmk and bmk_df is not None and bmk_label is not None:
        fig.add_trace(go.Scatter(
            x=bmk_df["nav_date"],
            y=bmk_df["norm"],
            customdata=bmk_df["cum_return"] * 100.0,
            name=f"参考 · {bmk_label}",
            mode="lines",
            line=dict(color=BENCHMARK_COLOR, width=1.6, dash="dot"),
            hovertemplate="%{y:.4f} (%{customdata:+.2f}%)<extra>%{fullData.name}</extra>",
        ))

    if div_dates:
        for dd in div_dates[:60]:
            fig.add_vline(
                x=str(dd),
                line_width=1,
                line_dash="dash",
                line_color="rgba(200, 125, 32, 0.36)",
            )

    fig.update_layout(**_base_layout(height=height, yaxis_title=y_title, show_legend=True))
    if log_scale:
        fig.update_yaxes(type="log")
    elif not normalized and len(y_vals) >= 2:
        # Tight, readable vertical range so curves fill the stage gracefully instead of squishing near top
        ymin = float(y_vals.min())
        ymax = float(y_vals.max())
        pad = max((ymax - ymin) * 0.08, ymin * 0.01)
        fig.update_yaxes(range=[max(0.0, ymin - pad), ymax + pad])
    if normalized:
        fig.add_hline(y=1.0, line_width=1, line_dash="dash", line_color="#CBD5E1")
    return fig


def fig_money_7d_curve(df_y7d: pd.DataFrame, *, fund_label: str, height: int = 340) -> go.Figure:
    fig = go.Figure()
    pct = df_y7d["y7d"] * 100.0
    fig.add_trace(go.Scatter(
        x=df_y7d["nav_date"],
        y=pct,
        name=f"{fund_label} · 7日年化收益率",
        mode="lines",
        line=dict(color=PALETTE[2], width=2.0),
        fill="tozeroy",
        fillcolor="rgba(17, 122, 91, 0.09)",
        hovertemplate="%{y:.3f}%<extra>7日年化</extra>",
    ))
    mean_v = float(pct.mean())
    fig.add_hline(
        y=mean_v,
        line_dash="dot",
        line_color="#64748B",
        annotation_text=f"区间均值 {mean_v:.3f}%",
        annotation_font=dict(size=10.5, color="#475569"),
        annotation_position="top left",
    )
    fig.update_layout(**_base_layout(height=height, yaxis_title="7日年化收益率 (%)"))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_drawdown_curve(
    dd_df: pd.DataFrame,
    summary: dict | None = None,
    *,
    height: int = 270,
) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=dd_df["nav_date"],
        y=dd_df["drawdown"] * 100.0,
        name="动态回撤",
        mode="lines",
        line=dict(color=DRAWDOWN_LINE, width=1.6),
        fill="tozeroy",
        fillcolor=DRAWDOWN_FILL,
        hovertemplate="%{y:.2f}%<extra>回撤</extra>",
    ))
    if summary and summary["max_drawdown"] < 0:
        mdd_pct = summary["max_drawdown"] * 100.0
        d_min = dd_df["nav_date"].iloc[0]
        d_max = dd_df["nav_date"].iloc[-1]
        span = max(1, (d_max - d_min).days)
        pk_frac = (summary["peak_date"] - d_min).days / span
        tr_frac = (summary["trough_date"] - d_min).days / span
        pk_pos = "top right" if pk_frac < 0.25 else ("top left" if pk_frac > 0.75 else "top center")
        tr_pos = "bottom right" if tr_frac < 0.28 else ("bottom left" if tr_frac > 0.72 else "bottom center")
        fig.add_trace(go.Scatter(
            x=[summary["peak_date"], summary["trough_date"]],
            y=[0.0, mdd_pct],
            mode="markers+text",
            name="最大回撤峰/谷",
            marker=dict(size=7.5, color=[NEG_COLOR, DRAWDOWN_LINE], line=dict(width=1.5, color="#FFFFFF")),
            text=[f"峰 {summary['peak_date']}", f"谷 {mdd_pct:.2f}% ({summary['trough_date']})"],
            textposition=[pk_pos, tr_pos],
            textfont=dict(size=10, color="#334155"),
            cliponaxis=False,
            hoverinfo="skip",
        ))
        if summary["recovery_date"] is not None:
            fig.add_trace(go.Scatter(
                x=[summary["recovery_date"]],
                y=[0.0],
                mode="markers",
                name=f"修复 {summary['recovery_date']}",
                marker=dict(size=7.5, symbol="diamond", color=BRAND_SAPPHIRE, line=dict(width=1.2, color="#FFFFFF")),
                hovertemplate=f"修复日: {summary['recovery_date']}<extra></extra>",
            ))
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title="回撤 (%)",
        margin=dict(l=52, r=28, t=42, b=38),
    ))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_rolling_1y_return(roll_df: pd.DataFrame, *, height: int = 270) -> go.Figure:
    fig = go.Figure()
    vals = roll_df["rolling_return"] * 100.0
    fig.add_trace(go.Scatter(
        x=roll_df["nav_date"],
        y=vals,
        customdata=roll_df["start_date"].astype(str),
        name="滚动1年收益率",
        mode="lines",
        line=dict(color=BRAND_SAPPHIRE, width=1.8),
        fill="tozeroy",
        fillcolor="rgba(30, 86, 160, 0.075)",
        hovertemplate="%{y:+.2f}% (起日 %{customdata})<extra>滚动1年</extra>",
    ))
    fig.add_hline(y=0.0, line_width=1, line_color="#94A3B8")
    med = float(vals.median())
    fig.add_hline(
        y=med,
        line_dash="dot",
        line_color=PALETTE[1],
        annotation_text=f"中位数 {med:+.2f}%",
        annotation_font=dict(size=10, color="#945B0B"),
        annotation_position="top left",
    )
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title="滚动1年 (%)",
        margin=dict(l=52, r=20, t=34, b=38),
    ))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_yearly_return_bar(yr_df: pd.DataFrame, *, is_money: bool = False, height: int = 300) -> go.Figure:
    fig = go.Figure()
    col = "money_7d_yield_mean" if is_money else "total_return"
    sub = yr_df.dropna(subset=[col]).sort_values("year").copy()
    if sub.empty:
        return fig
    vals = sub[col] * 100.0
    labels = [
        f"{int(y)}" if full else f"{int(y)}*"
        for y, full in zip(sub["year"], sub["is_full_year"])
    ]
    colors = [
        (PALETTE[2] if is_money else (POS_COLOR if v >= 0 else NEG_COLOR))
        for v in vals
    ]
    opacities = [0.88 if full else 0.48 for full in sub["is_full_year"]]
    hover_extra = [
        (
            f"{int(rk)}/{int(cnt)} (前{pp*100:.1f}%)"
            if pd.notna(rk) and pd.notna(cnt) and pd.notna(pp)
            else ("非完整自然年" if not full else "—")
        )
        for rk, cnt, pp, full in zip(
            sub["peer_rank"], sub["peer_count"], sub["peer_percentile"], sub["is_full_year"],
        )
    ]
    show_text = len(sub) <= 18
    fig.add_trace(go.Bar(
        x=labels,
        y=vals,
        customdata=hover_extra,
        marker=dict(color=colors, opacity=opacities, line=dict(width=0), cornerradius=3),
        text=[f"{v:+.1f}%" if not is_money else f"{v:.2f}%" for v in vals] if show_text else None,
        textposition="outside" if show_text else "none",
        textfont=dict(size=9.5, color="#334155"),
        cliponaxis=False,
        name="7日年化均值" if is_money else "自然年收益率",
        hovertemplate=(
            "<b>%{x}</b><br>"
            + ("7日年化均值: %{y:.3f}%" if is_money else "收益率: %{y:+.2f}%")
            + "<br>同类排名: %{customdata}<extra></extra>"
        ),
    ))
    fig.add_hline(y=0.0, line_width=1, line_color="#CBD5E1")
    y_title = "7日年化均值 (%)" if is_money else "收益率 (%)"
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title=y_title,
        hovermode="closest",
        show_legend=False,
        margin=dict(l=52, r=18, t=28, b=40),
    ))
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(type="category", tickangle=-35 if len(sub) > 14 else 0, showspikes=False)
    return fig


def fig_etf_premium_discount(prem_df: pd.DataFrame, *, height: int = 280) -> go.Figure:
    fig = go.Figure()
    pct = prem_df["premium_rate"] * 100.0
    fig.add_trace(go.Scatter(
        x=prem_df["trade_date"],
        y=pct,
        name="场内折溢价率",
        mode="lines",
        line=dict(color=BRAND_SAPPHIRE, width=1.4),
        hovertemplate="%{y:+.2f}%<extra>折溢价率</extra>",
    ))
    outliers = prem_df[prem_df["is_outlier"] == True]  # noqa: E712
    if not outliers.empty:
        fig.add_trace(go.Scatter(
            x=outliers["trade_date"],
            y=outliers["premium_rate"] * 100.0,
            name="极端值 (|折溢价|>30%)",
            mode="markers",
            marker=dict(color=POS_COLOR, size=5.5, symbol="circle-open"),
            hovertemplate="%{y:+.2f}% (极端标记)<extra></extra>",
        ))
    fig.add_hline(y=0.0, line_width=1, line_color="#94A3B8", line_dash="dash")
    fig.update_layout(**_base_layout(height=height, yaxis_title="折溢价率 (%)"))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_asset_allocation(df_dedup: pd.DataFrame, *, height: int = 330) -> go.Figure:
    fig = go.Figure()
    if df_dedup.empty:
        return fig
    piv = df_dedup.pivot_table(index="end_date", columns="asset_type", values="ratio", aggfunc="sum", fill_value=0.0)
    piv = piv.sort_index()
    x_labels = [str(d) for d in piv.index]
    order = [c for c in ("股票", "债券", "现金", "其他") if c in piv.columns] + [
        c for c in piv.columns if c not in ("股票", "债券", "现金", "其他")
    ]
    use_area = len(piv) >= 5
    for idx, col in enumerate(order):
        color = ASSET_COLORS.get(col, INDUSTRY_COLORS[idx % len(INDUSTRY_COLORS)])
        if use_area:
            fig.add_trace(go.Scatter(
                x=x_labels, y=piv[col], name=col, mode="lines",
                stackgroup="one", line=dict(width=0.6, color=color),
                fillcolor=color,
                hovertemplate="%{y:.2f}%<extra>%{fullData.name}</extra>",
            ))
        else:
            fig.add_trace(go.Bar(
                x=x_labels, y=piv[col], name=col,
                marker=dict(color=color, cornerradius=2),
                hovertemplate="%{y:.2f}%<extra>%{fullData.name}</extra>",
            ))
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title="占比 (%)",
        margin=dict(l=50, r=16, t=14, b=86),
    ))
    fig.update_layout(
        legend=dict(orientation="h", yanchor="top", y=-0.26, xanchor="left", x=0.0, font=dict(size=10.5)),
    )
    if not use_area:
        fig.update_layout(barmode="stack")
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(type="category", tickangle=-28, showspikes=False)
    return fig


def fig_industry_allocation(ind_area_df: pd.DataFrame, *, height: int = 390) -> go.Figure:
    fig = go.Figure()
    if ind_area_df.empty:
        return fig
    piv = ind_area_df.pivot_table(index="end_date", columns="industry", values="nav_ratio", aggfunc="sum", fill_value=0.0)
    piv = piv.sort_index()
    cols = [c for c in piv.mean().sort_values(ascending=False).index if c != "其他行业"]
    if "其他行业" in piv.columns:
        cols.append("其他行业")
    x_labels = [str(d) for d in piv.index]
    use_area = len(piv) >= 5
    for idx, col in enumerate(cols):
        color = "#CBD5E1" if col == "其他行业" else INDUSTRY_COLORS[idx % len(INDUSTRY_COLORS)]
        if use_area:
            fig.add_trace(go.Scatter(
                x=x_labels, y=piv[col], name=col, mode="lines",
                stackgroup="one", line=dict(width=0.5, color=color),
                hovertemplate="%{y:.2f}%<extra>%{fullData.name}</extra>",
            ))
        else:
            fig.add_trace(go.Bar(
                x=x_labels, y=piv[col], name=col,
                marker=dict(color=color, cornerradius=2),
                hovertemplate="%{y:.2f}%<extra>%{fullData.name}</extra>",
            ))
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title="占净值比 (%)",
        margin=dict(l=50, r=16, t=14, b=116),
    ))
    fig.update_layout(
        legend=dict(orientation="h", yanchor="top", y=-0.28, xanchor="left", x=0.0, font=dict(size=10)),
    )
    if not use_area:
        fig.update_layout(barmode="stack")
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(type="category", tickangle=-30, showspikes=False)
    return fig


def fig_scale_and_share(scale_df: pd.DataFrame, *, height: int = 320) -> go.Figure:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    x_dates = scale_df["end_date"]
    if scale_df["merged_net_asset_yi"].notna().any():
        fig.add_trace(
            go.Bar(
                x=x_dates,
                y=scale_df["merged_net_asset_yi"],
                name="全基金合并净资产 (亿元)",
                marker=dict(color="rgba(30, 86, 160, 0.72)", cornerradius=2),
                hovertemplate="%{y:,.2f} 亿元<extra>合并净资产</extra>",
            ),
            secondary_y=False,
        )
    if scale_df["self_share_yi"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=x_dates,
                y=scale_df["self_share_yi"],
                name="本份额总份额 (亿份)",
                mode="lines+markers",
                line=dict(color=PALETTE[1], width=2.0),
                marker=dict(size=4, color=PALETTE[1]),
                hovertemplate="%{y:,.2f} 亿份<extra>本份额</extra>",
            ),
            secondary_y=True,
        )
    layout = _base_layout(height=height, margin=dict(l=54, r=54, t=34, b=34))
    layout.pop("yaxis", None)
    fig.update_layout(**layout)
    fig.update_yaxes(
        title=dict(text="合并净资产 (亿元)", font=dict(size=10.5, color="#64748B")),
        secondary_y=False, showgrid=True, gridcolor="#EEF1F5",
        tickfont=dict(size=10.5, color="#64748B"),
    )
    fig.update_yaxes(
        title=dict(text="本份额 (亿份)", font=dict(size=10.5, color="#64748B")),
        secondary_y=True, showgrid=False,
        tickfont=dict(size=10.5, color="#64748B"),
    )
    return fig


def fig_manager_timeline(tl_df: pd.DataFrame, *, height: int | None = None) -> go.Figure:
    """Horizontal Gantt bar chart for manager tenure intervals."""
    fig = go.Figure()
    if tl_df.empty:
        return fig
    rows = tl_df.reset_index(drop=True)
    for _, r in rows.iterrows():
        start_ts = pd.Timestamp(r["begin_date"])
        end_ts = pd.Timestamp(r["plot_end"])
        dur_ms = max(int((end_ts - start_ts).total_seconds() * 1000), 86_400_000 * 14)
        color = BRAND_SAPPHIRE if r["is_current"] else "#9AA5B4"
        status_txt = "在任" if r["is_current"] else f"离任 ({r['plot_end']})"
        fig.add_trace(go.Bar(
            y=[r["name"]],
            x=[dur_ms],
            base=[start_ts],
            orientation="h",
            marker=dict(color=color, line=dict(width=0.5, color="#FFFFFF"), cornerradius=3),
            showlegend=False,
            text=f"{r['tenure_years']:.1f}年" if r["tenure_years"] >= 0.8 else "",
            textposition="inside",
            insidetextanchor="middle",
            textfont=dict(size=9.5, color="#FFFFFF"),
            hovertemplate=(
                f"<b>{r['name']}</b>（{r['gender']} · {r['edu']}）<br>"
                f"任期：{r['begin_date']} → {status_txt}<br>"
                f"时长：{r['tenure_years']:.2f} 年<extra></extra>"
            ),
        ))
    uniq_mgrs = rows["name"].nunique()
    calc_h = height or max(200, min(480, 66 + uniq_mgrs * 30))
    fig.update_layout(**_base_layout(
        height=calc_h,
        hovermode="closest",
        show_legend=False,
        margin=dict(l=20, r=20, t=14, b=36),
    ))
    fig.update_xaxes(type="date", showgrid=True, gridcolor="#EEF1F5", showspikes=False)
    fig.update_yaxes(automargin=True, showgrid=False)
    return fig


def fig_compare_nav(
    norm_map: Mapping[str, pd.DataFrame],
    label_map: Mapping[str, str],
    *,
    show_pct: bool = True,
    log_scale: bool = False,
    bmk_key: str | None = None,
    height: int = 390,
) -> go.Figure:
    fig = go.Figure()
    color_idx = 0
    for key, df in norm_map.items():
        if df.empty:
            continue
        is_bmk = key == bmk_key
        if is_bmk:
            line = dict(color=BENCHMARK_COLOR, width=1.6, dash="dot")
        else:
            line = dict(color=PALETTE[color_idx % 5], width=2.2)
            color_idx += 1
        y_vals = (df["cum_return"] * 100.0) if show_pct else df["norm"]
        hover = "%{y:+.2f}%<extra>%{fullData.name}</extra>" if show_pct else "%{y:.4f}<extra>%{fullData.name}</extra>"
        fig.add_trace(go.Scatter(
            x=df["nav_date"],
            y=y_vals,
            name=label_map.get(key, key),
            mode="lines",
            line=line,
            hovertemplate=hover,
        ))
    y_title = "累计收益率 (%)" if show_pct else "归一化净值 (起点=1.0)"
    fig.update_layout(**_base_layout(height=height, yaxis_title=y_title, margin=dict(l=52, r=18, t=42, b=32)))
    if show_pct:
        fig.update_yaxes(ticksuffix="%")
        fig.add_hline(y=0.0, line_width=1, line_dash="dash", line_color="#CBD5E1")
    else:
        fig.add_hline(y=1.0, line_width=1, line_dash="dash", line_color="#CBD5E1")
        if log_scale:
            fig.update_yaxes(type="log")
    return fig


def fig_compare_drawdown(
    dd_map: Mapping[str, pd.DataFrame],
    label_map: Mapping[str, str],
    *,
    height: int = 300,
) -> go.Figure:
    fig = go.Figure()
    for idx, (key, df) in enumerate(dd_map.items()):
        if df.empty:
            continue
        fig.add_trace(go.Scatter(
            x=df["nav_date"],
            y=df["drawdown"] * 100.0,
            name=label_map.get(key, key),
            mode="lines",
            line=dict(color=PALETTE[idx % 5], width=1.8),
            hovertemplate="%{y:.2f}%<extra>%{fullData.name}</extra>",
        ))
    fig.update_layout(**_base_layout(height=height, yaxis_title="动态回撤 (%)", margin=dict(l=52, r=18, t=38, b=32)))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_compare_money_7d(
    y7_map: Mapping[str, pd.DataFrame],
    label_map: Mapping[str, str],
    *,
    height: int = 370,
) -> go.Figure:
    """Overlay rolling 7-day annualized yield curves (%) for comparing money-market funds."""
    fig = go.Figure()
    for idx, (key, df) in enumerate(y7_map.items()):
        if df.empty:
            continue
        fig.add_trace(go.Scatter(
            x=df["nav_date"],
            y=df["y7d"] * 100.0,
            name=label_map.get(key, key),
            mode="lines",
            line=dict(color=PALETTE[idx % 5], width=2.0),
            hovertemplate="%{y:.3f}%<extra>%{fullData.name}</extra>",
        ))
    fig.update_layout(**_base_layout(height=height, yaxis_title="7日年化收益率 (%)", margin=dict(l=52, r=18, t=38, b=32)))
    fig.update_yaxes(ticksuffix="%")
    return fig


def fig_compare_yearly_bar(
    yearly_df: pd.DataFrame,
    codes: list[str],
    label_map: Mapping[str, str],
    *,
    is_money: bool = False,
    height: int = 320,
) -> go.Figure:
    fig = go.Figure()
    if yearly_df.empty:
        return fig
    col = "money_7d_yield_mean" if is_money else "total_return"
    sub = yearly_df[yearly_df["is_money_fund"] == is_money].dropna(subset=[col])
    if sub.empty:
        return fig
    years = sorted(sub["year"].unique().tolist())[-10:]
    sub = sub[sub["year"].isin(years)]
    for idx, tc in enumerate(codes):
        sdf = sub[sub["ts_code"] == tc].sort_values("year")
        if sdf.empty:
            continue
        fig.add_trace(go.Bar(
            x=[str(int(y)) for y in sdf["year"]],
            y=sdf[col] * 100.0,
            name=label_map.get(tc, tc),
            marker=dict(color=PALETTE[idx % 5], cornerradius=3),
            hovertemplate=("%{y:.3f}%" if is_money else "%{y:+.2f}%") + "<extra>%{fullData.name}</extra>",
        ))
    fig.add_hline(y=0.0, line_width=1, line_color="#CBD5E1")
    y_title = "7日年化均值 (%)" if is_money else "自然年收益率 (%)"
    fig.update_layout(**_base_layout(
        height=height,
        yaxis_title=y_title,
        margin=dict(l=52, r=18, t=38, b=36),
    ))
    fig.update_layout(barmode="group")
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(type="category", showspikes=False)
    return fig


def fig_dq_summary_bar(dq_df: pd.DataFrame, *, top_n: int = 15, height: int = 390) -> go.Figure:
    fig = go.Figure()
    if dq_df.empty:
        return fig
    agg = (
        dq_df.groupby(["table_name", "rule"], as_index=False)["issue_count"]
        .sum()
        .sort_values("issue_count", ascending=False)
        .head(top_n)
        .iloc[::-1]
    )
    labels = [f"{r} · {t}" for t, r in zip(agg["table_name"], agg["rule"])]
    fig.add_trace(go.Bar(
        y=labels,
        x=agg["issue_count"],
        orientation="h",
        marker=dict(color=BRAND_SAPPHIRE, opacity=0.86, cornerradius=3),
        text=[f"{int(v):,d}" for v in agg["issue_count"]],
        textposition="outside",
        textfont=dict(size=10.5, color="#334155"),
        cliponaxis=False,
        hovertemplate="<b>%{y}</b><br>问题数: %{x:,d}<extra></extra>",
    ))
    fig.update_layout(**_base_layout(
        height=height,
        hovermode="closest",
        show_legend=False,
        margin=dict(l=20, r=76, t=14, b=38),
    ))
    fig.update_xaxes(title=dict(text="记录行数", font=dict(size=11, color="#64748B")), showgrid=True, gridcolor="#EEF1F5", showspikes=False)
    fig.update_yaxes(automargin=True, showgrid=False)
    return fig
