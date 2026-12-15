"""Multi-fund Comparison panel (`HANDOFF.md` §7 M6, max 5 funds).

Embeds directly inside the unified Research Workbench (either side-by-side with the fund
list so users can swap funds in/out LIVE while watching curves update, or expanded full-width),
and also exposes a standalone `render()` entry for deep links & backward-compatible testing.
"""
from __future__ import annotations

import html
from datetime import date
from typing import Callable

import pandas as pd
import streamlit as st

from ..charts import (
    PLOTLY_CONFIG,
    fig_compare_drawdown,
    fig_compare_money_7d,
    fig_compare_nav,
    fig_compare_yearly_bar,
)
from ..queries import (
    cached_compare_bundle,
    cached_fund_picker_options,
    cached_index_catalog,
    cached_index_series,
    cached_snapshot_meta,
)
from ..style import (
    BENCHMARK_COLOR,
    NEG_COLOR,
    PALETTE,
    POS_COLOR,
    render_fund_hero,
    render_notice,
    render_section_title,
    render_stage1_footnote,
)
from ..transforms import (
    MAX_COMPARE_FUNDS,
    STATUS_LABELS,
    WINDOW_LABELS,
    build_compare_matrix_html,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_money_7d_frame,
    date_range_preset,
    format_pct,
    format_rank,
    format_ratio,
    format_yi,
    merge_money_7d_frames,
    normalize_nav_series,
    truncate_fund_name,
)

COMPARE_PRESETS: dict[str, list[str]] = {
    "经典代表 3 只": ["000001.OF", "110011.OF", "510300.SH"],
    "宽基 ETF 4 只": ["510300.SH", "510500.SH", "513100.SH", "159920.SZ"],
    "股债平衡对照": ["510300.SH", "000015.OF"],
    "头部货基对比": ["000198.OF", "000686.OF", "000359.OF"],
}


def render_compare_panel(
    codes: list[str],
    snap_date: date,
    *,
    short_labels: dict[str, str] | None = None,
    active_window: str = "3y",
    compact: bool = True,
    on_expand: Callable[[], None] | None = None,
    on_collapse: Callable[[], None] | None = None,
    on_back_detail: Callable[[], None] | None = None,
) -> None:
    """Render sleek side-by-side comparison charts & objective highlight diff table."""
    codes = clamp_compare_codes(codes, max_funds=MAX_COMPARE_FUNDS)

    h_left, h_right = st.columns([3.2, 2.0], vertical_alignment="top")
    with h_left:
        render_fund_hero(
            f"多基横向对比（{len(codes)} / {MAX_COMPARE_FUNDS} 只）",
            "归一化走势叠加 · 动态回撤对比 · 逐年收益对照 · 客观极值高亮指标矩阵（蓝色底纹仅标示单行数学极值，不含加权打分）",
            badges=[
                (f"快照 {snap_date}", "navy"),
                ("不前向填充缺失日", "slate"),
            ],
        )
    with h_right:
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if on_back_detail:
                if st.button("← 单基详情", key="cmp_btn_back"):
                    on_back_detail()
                    st.rerun()
            if on_expand and compact:
                if st.button("⤢ 全屏", key="cmp_btn_exp", help="展开为全宽对比视图"):
                    on_expand()
                    st.rerun()
            elif on_collapse and not compact:
                if st.button("⤡ 分栏", key="cmp_btn_col", help="返回左表右对比分栏"):
                    on_collapse()
                    st.rerun()

    if not codes:
        render_notice("对比栏为空：请在左侧列表选中基金点击“＋ 加入对比”，或点击上方对比栏中的“＋ 添加 / 示例”。", kind="info")
        return

    # Controls bar
    idx_cat = cached_index_catalog()
    idx_opts = ["不叠加"] + idx_cat["ts_code"].tolist()
    idx_names = {r["ts_code"]: f"{r['ts_code']} · {r['name']}" for _, r in idx_cat.iterrows()}

    win_keys = list(WINDOW_LABELS.keys())
    if "cmp_win" not in st.session_state:
        st.session_state["cmp_win"] = active_window if active_window in win_keys else "3y"
    if "cmp_bmk" not in st.session_state:
        st.session_state["cmp_bmk"] = "000300.SH" if "000300.SH" in idx_opts else "不叠加"

    cc1, cc2, cc3 = st.columns([1.2, 1.3, 1.5], vertical_alignment="bottom")
    with cc1:
        metric_win = st.selectbox(
            "指标表窗口", options=win_keys,
            format_func=lambda w: f"{WINDOW_LABELS[w]} ({w})", key="cmp_win",
        )
    with cc2:
        nav_label = st.selectbox(
            "净值口径", options=["复权净值 (v2)", "单位净值", "累计净值"], key="cmp_nav_type",
        )
    with cc3:
        bmk_pick = st.selectbox(
            "叠加参考指数", options=idx_opts,
            format_func=lambda x: "不叠加参考指数" if x == "不叠加" else idx_names.get(x, x),
            key="cmp_bmk",
        )
    nav_type = {"复权净值 (v2)": "adj_nav", "单位净值": "unit_nav", "累计净值": "accum_nav"}[nav_label]

    bundle = cached_compare_bundle(tuple(codes), snap_date, metric_win, nav_type)
    prof_df = bundle["profiles"]
    met_df = bundle["metrics"]
    nav_map = dict(bundle["nav_map"])
    money_src_map = dict(bundle.get("money_src_map", {}))
    money_yield_map = dict(bundle.get("money_yield_map", {}))
    yr_df = bundle["yearly"]
    all_money = bool(codes) and all((c in money_src_map or c in money_yield_map) for c in codes)

    name_only = {}
    if not prof_df.empty:
        name_only = {str(r["ts_code"]): str(r["name"] or r["ts_code"]) for _, r in prof_df.iterrows()}
    if short_labels:
        for c in codes:
            name_only.setdefault(c, short_labels.get(c, c))
    label_len = 8 if compact else 11
    label_map = {c: f"{c} {truncate_fund_name(name_only.get(c, ''), label_len)}".strip() for c in codes}

    if not prof_df.empty:
        unrel_list = prof_df[prof_df["is_adj_unreliable"] == True]["ts_code"].tolist()  # noqa: E712
        if unrel_list and nav_type == "adj_nav":
            render_notice(
                f"以下基金为 adj_unreliable（v2 复权净值已隔离置空）：{', '.join(unrel_list)}，可切换“单位净值”查看原始曲线。",
                kind="warn",
            )

    empty_nav = [c for c in codes if c not in nav_map or nav_map[c].empty]
    if empty_nav and not all_money:
        render_notice(f"以下基金在 {nav_label} 口径下无有效净值序列（如货币基金或已隔离基金）：{', '.join(empty_nav)}。", kind="info")

    if all_money:
        render_notice("所选均为货币类/短期理财债基金，已自动切换为 7 日年化收益率叠加对比（口径见 docs/metrics.md §5）。", kind="info")
        m_preset = st.pills(
            "时间区间", options=["近6月", "近1年", "近3年", "近5年", "全部"],
            default="近3年", label_visibility="collapsed", key="cmp_mpreset",
        ) or "全部"
        y7_map: dict[str, pd.DataFrame] = {}
        for c in codes:
            sdf = money_src_map.get(c)
            der_df = compute_money_7d_frame(sdf["nav_date"].tolist(), sdf["adj_nav_src"].tolist()) if (sdf is not None and not sdf.empty) else None
            ydf = merge_money_7d_frames(der_df, money_yield_map.get(c))
            if not ydf.empty:
                y7_map[c] = ydf
        if y7_map:
            m_max = max(df["nav_date"].max() for df in y7_map.values())
            m_cut = date_range_preset(m_max, m_preset)
            y7_plot = {k: v[v["nav_date"] >= m_cut] for k, v in y7_map.items()} if m_cut is not None else y7_map
            st.plotly_chart(fig_compare_money_7d(y7_plot, label_map), width="stretch", config=PLOTLY_CONFIG)
            fig_myr = fig_compare_yearly_bar(yr_df, codes, label_map, is_money=True)
            if fig_myr.data:
                render_section_title("逐年 7 日年化均值对比", "最近 10 个自然年")
                st.plotly_chart(fig_myr, width="stretch", config=PLOTLY_CONFIG)
        else:
            render_notice("所选货币基金暂无有效 7 日年化序列。", kind="info")
    else:
        st.session_state.setdefault("cmp_preset", "近3年")
        if compact:
            # Two clean full-width rows in split mode so controls never squash into narrow columns
            preset = st.pills(
                "时间区间",
                options=["近6月", "今年以来", "近1年", "近3年", "近5年", "共同区间", "自定义"],
                label_visibility="collapsed",
                key="cmp_preset",
            ) or "共同区间"
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                disp_mode = st.radio(
                    "纵轴", ["累计收益(%)", "归一化=1.0"], horizontal=True,
                    label_visibility="collapsed", key="cmp_ymode",
                )
                show_pct = disp_mode == "累计收益(%)"
                with st.container(horizontal=True, gap="medium", vertical_alignment="center"):
                    common_start = st.checkbox("共同起点", value=True, key="cmp_common")
                    log_scale = st.checkbox("对数", value=False, disabled=show_pct, key="cmp_log")
        else:
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", wrap=True):
                preset = st.pills(
                    "时间区间",
                    options=["近6月", "今年以来", "近1年", "近3年", "近5年", "共同区间", "自定义"],
                    label_visibility="collapsed",
                    key="cmp_preset",
                ) or "共同区间"
                with st.container(horizontal=True, gap="medium", vertical_alignment="center"):
                    disp_mode = st.radio(
                        "纵轴", ["累计收益(%)", "归一化=1.0"], horizontal=True,
                        label_visibility="collapsed", key="cmp_ymode",
                    )
                    show_pct = disp_mode == "累计收益(%)"
                    common_start = st.checkbox("共同起点", value=True, key="cmp_common")
                    log_scale = st.checkbox("对数", value=False, disabled=show_pct, key="cmp_log")

        all_max = [df["nav_date"].max() for df in nav_map.values() if not df.empty]
        all_min = [df["nav_date"].min() for df in nav_map.values() if not df.empty]
        start_d: date | None = None
        end_d: date | None = None
        date_order_err = False
        if all_max:
            max_avail, min_avail = max(all_max), min(all_min)
            if preset == "自定义":
                dc1, dc2 = st.columns(2)
                with dc1:
                    start_d = st.date_input(
                        "起始日", value=max(min_avail, date_range_preset(max_avail, "近3年") or min_avail),
                        min_value=min_avail, max_value=max_avail, key="cmp_sd",
                    )
                with dc2:
                    end_d = st.date_input(
                        "截止日", value=max_avail, min_value=min_avail, max_value=max_avail, key="cmp_ed",
                    )
                if start_d and end_d and start_d > end_d:
                    date_order_err = True
            elif preset != "共同区间":
                start_d = date_range_preset(max_avail, preset)

        if date_order_err:
            st.warning(f"⚠️ 起始日（`{start_d}`）不能晚于截止日（`{end_d}`），请重新选择日期区间。")
            norm_map, eff_s, eff_e, bmk_key = {}, None, None, None
        else:
            series_in: dict[str, pd.DataFrame] = {c: nav_map[c] for c in codes if c in nav_map and not nav_map[c].empty}
            bmk_key = None
            if bmk_pick != "不叠加" and series_in:
                bmk_key = f"BMK::{bmk_pick}"
                series_in[bmk_key] = cached_index_series(bmk_pick).rename(columns={"close": "nav"})
                label_map[bmk_key] = f"指数 · {idx_names.get(bmk_pick, bmk_pick)}"
            norm_map, eff_s, eff_e = normalize_nav_series(
                series_in, start_date=start_d, end_date=end_d, common_start=common_start, base=1.0,
            )

        if norm_map:
            # Color-coded aligned-period cumulative return strip
            mini_html = []
            c_idx = 0
            for k, dfn in norm_map.items():
                if dfn.empty:
                    continue
                cr = float(dfn["cum_return"].iloc[-1]) * 100.0
                ret_col = POS_COLOR if cr > 0 else (NEG_COLOR if cr < 0 else "#475569")
                is_b = k == bmk_key
                top_col = BENCHMARK_COLOR if is_b else PALETTE[c_idx % 5]
                if not is_b:
                    c_idx += 1
                disp_name = idx_names.get(bmk_pick, bmk_pick) if is_b else name_only.get(k, k)
                disp_code = "参考指数" if is_b else k
                mini_html.append(
                    f'<div class="fq-cmp-mini" style="border-top-color:{top_col};">'
                    f'<div class="fq-cmp-mini-name" title="{html.escape(disp_name, quote=True)}">{html.escape(disp_name)}</div>'
                    f'<div class="fq-cmp-mini-code">{html.escape(disp_code)}</div>'
                    f'<div class="fq-cmp-mini-ret" style="color:{ret_col};">{cr:+.2f}%</div>'
                    f'</div>'
                )
            st.markdown(f'<div class="fq-cmp-cards">{"".join(mini_html)}</div>', unsafe_allow_html=True)

            ct_nav, ct_dd, ct_yr = st.tabs(["归一化走势", "动态回撤对比", "逐年收益对比"])
            with ct_nav:
                st.plotly_chart(
                    fig_compare_nav(
                        norm_map, label_map, show_pct=show_pct, log_scale=log_scale,
                        bmk_key=bmk_key, height=345 if compact else 430,
                    ),
                    width="stretch", config=PLOTLY_CONFIG,
                )
                st.caption(f"对齐展示区间：{eff_s} ~ {eff_e}（严格按各自真实净值日绘制，不前向填充）")
            with ct_dd:
                dd_map = {}
                for c in codes:
                    if c in norm_map and not norm_map[c].empty:
                        ddf, _ = compute_drawdown_curve(norm_map[c]["nav_date"].tolist(), norm_map[c]["nav"].tolist())
                        dd_map[c] = ddf
                if dd_map:
                    st.plotly_chart(fig_compare_drawdown(dd_map, label_map), width="stretch", config=PLOTLY_CONFIG)
                else:
                    render_notice("暂无可对比的回撤曲线。", kind="info")
            with ct_yr:
                fig_yr = fig_compare_yearly_bar(yr_df, codes, label_map)
                if fig_yr.data:
                    st.plotly_chart(fig_yr, width="stretch", config=PLOTLY_CONFIG)
                    st.caption("展示最近 10 个自然年的非货币基金收益率（含非完整首年/当前年）。")
                else:
                    render_notice("所选基金暂无非货币逐年收益数据。", kind="info")
        elif not date_order_err:
            render_notice("所选区间内无有效重叠净值曲线。", kind="info")

    # Grouped HTML editorial comparison matrix with objective single-row extreme highlight
    render_section_title(
        f"指标横向对照矩阵（{WINDOW_LABELS[metric_win]} · {metric_win}）",
        "浅蓝底纹 = 该行数学极值（仅供快速扫读，非评分）",
    )
    by_code = {str(r["ts_code"]): r for _, r in met_df.iterrows()} if not met_df.empty else {}

    def _spec(label: str, fmt_fn, *, num_key: str | None = None, extreme: str | None = None, signed_color: bool = False) -> dict:
        texts = [fmt_fn(by_code.get(c)) if by_code.get(c) is not None else "—" for c in codes]
        nums = [by_code[c][num_key] if (c in by_code and num_key) else None for c in codes] if num_key else None
        return {"label": label, "texts": texts, "nums": nums, "extreme": extreme, "signed_color": signed_color}

    sections = [
        ("基本信息与规模", [
            _spec("基金类型", lambda r: r["fund_type"] or "—"),
            _spec("存续状态", lambda r: STATUS_LABELS.get(str(r["status"]) if pd.notna(r["status"]) else "UNKNOWN", "—")),
            _spec("成立日期", lambda r: str(r["found_date"]) if pd.notna(r["found_date"]) else "—"),
            _spec("窗口完整", lambda r: "完整" if r["is_complete"] is True else ("不足" if r["is_complete"] is False else "—")),
            _spec("最新合并规模", lambda r: format_yi(r["latest_net_asset"]), num_key="latest_net_asset", extreme="max"),
            _spec("规模环比 (QoQ)", lambda r: format_pct(r["scale_change_qoq"], 2, signed=True), num_key="scale_change_qoq", signed_color=True),
            _spec("规模同比 (YoY)", lambda r: format_pct(r["scale_change_yoy"], 2, signed=True), num_key="scale_change_yoy", signed_color=True),
        ]),
        ("收益表现", [
            _spec("区间收益", lambda r: format_pct(r["total_return"], 2, signed=True), num_key="total_return", extreme="max", signed_color=True),
            _spec("年化收益", lambda r: format_pct(r["ann_return"], 2, signed=True), num_key="ann_return", extreme="max", signed_color=True),
            _spec("货基7日年化均值", lambda r: format_pct(r["money_7d_yield_mean"], 3), num_key="money_7d_yield_mean", extreme="max"),
            _spec("货基最新7日年化", lambda r: format_pct(r["money_7d_yield_latest"], 3), num_key="money_7d_yield_latest", extreme="max"),
        ]),
        ("风险与回撤", [
            _spec("最大回撤", lambda r: format_pct(r["max_drawdown"], 2), num_key="max_drawdown", extreme="max", signed_color=True),
            _spec("当前回撤", lambda r: format_pct(r["current_drawdown"], 2), num_key="current_drawdown", signed_color=True),
            _spec("年化波动率", lambda r: format_pct(r["volatility"], 2), num_key="volatility", extreme="min"),
            _spec("下行波动率", lambda r: format_pct(r["downside_vol"], 2), num_key="downside_vol", extreme="min"),
            _spec("回撤修复日", lambda r: str(r["mdd_recovery_date"]) if pd.notna(r["mdd_recovery_date"]) else ("未修复" if pd.notna(r["max_drawdown"]) else "—")),
        ]),
        ("风险收益比（扣 Shibor 3M）", [
            _spec("夏普比率", lambda r: format_ratio(r["sharpe"]), num_key="sharpe", extreme="max"),
            _spec("索提诺比率", lambda r: format_ratio(r["sortino"]), num_key="sortino", extreme="max"),
            _spec("卡玛比率", lambda r: format_ratio(r["calmar"]), num_key="calmar", extreme="max"),
        ]),
        ("固定参考基准相对指标", [
            _spec("参考基准", lambda r: str(r["benchmark_code"]) if pd.notna(r["benchmark_code"]) else "—"),
            _spec("Alpha (年化)", lambda r: format_pct(r["alpha"], 2, signed=True), num_key="alpha", extreme="max", signed_color=True),
            _spec("Beta", lambda r: format_ratio(r["beta"])),
            _spec("跟踪误差", lambda r: format_pct(r["tracking_error"], 2), num_key="tracking_error", extreme="min"),
            _spec("信息比率", lambda r: format_ratio(r["info_ratio"]), num_key="info_ratio", extreme="max"),
            _spec("月度胜率", lambda r: format_pct(r["monthly_win_rate"], 1), num_key="monthly_win_rate", extreme="max"),
        ]),
        ("排名、费率与持仓", [
            _spec("同类排名", lambda r: format_rank(r["peer_rank"], r["peer_count"], r["peer_percentile"]), num_key="peer_percentile", extreme="min"),
            _spec(
                "综合年费率(%)",
                lambda r: (format_pct(r["total_fee_rate_pct"], 2, already_pct=True) + ("" if r["sales_fee_known"] else "*")) if pd.notna(r["total_fee_rate_pct"]) else "—",
                num_key="total_fee_rate_pct", extreme="min",
            ),
            _spec("前十大持仓占比", lambda r: format_pct(r["top10_holding_ratio"], 2)),
            _spec("现任经理任期(年)", lambda r: f"{float(r['mgr_tenure_years']):.2f}" if pd.notna(r["mgr_tenure_years"]) else "—", num_key="mgr_tenure_years", extreme="max"),
        ]),
    ]

    # Hide money-only rows when no money fund is in comparison, and hide non-money rows when all-money
    has_money = any(c in money_src_map for c in codes)
    filtered_sections = []
    for sname, srows in sections:
        if all_money and sname in ("风险与回撤", "风险收益比（扣 Shibor 3M）", "固定参考基准相对指标"):
            continue
        kept = []
        for sr in srows:
            if not has_money and sr["label"].startswith("货基"):
                continue
            if all_money and sr["label"] in ("区间收益", "年化收益", "前十大持仓占比"):
                continue
            kept.append(sr)
        if kept:
            filtered_sections.append((sname, kept))

    short_hdr = {c: truncate_fund_name(name_only.get(c, c), 10 if compact else 13) for c in codes}
    st.markdown(
        build_compare_matrix_html(codes, short_hdr, PALETTE, filtered_sections, full_labels=name_only),
        unsafe_allow_html=True,
    )

    # Exportable flat CSV
    csv_records = []
    for sname, srows in filtered_sections:
        for sr in srows:
            rec = {"分组": sname, "指标": sr["label"]}
            for i, c in enumerate(codes):
                rec[f"{c} {name_only.get(c, '')}".strip()] = sr["texts"][i]
            csv_records.append(rec)
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.caption("注：年费率后带 `*` 表示尚未采集到销售服务费，暂按管理费+托管费展示。")
        st.download_button(
            "导出对比表 CSV",
            data=pd.DataFrame(csv_records).to_csv(index=False).encode("utf-8-sig"),
            file_name=f"fund_compare_{snap_date}_{metric_win}.csv",
            mime="text/csv",
        )


def render() -> None:
    """Standalone comparison entry (no sidebar) for deep links & backward-compatible AppTest."""
    meta = cached_snapshot_meta()
    snap_date: date | None = meta["latest_snapshot"]
    if snap_date is None:
        st.error("`fund_metrics` 暂无快照数据，请先运行 M5 指标计算。")
        return

    picker_df = cached_fund_picker_options(include_delisted=True)
    all_codes = picker_df["ts_code"].tolist()
    code_set = set(all_codes)
    picker_labels = {
        tc: f"{tc} · {nm}（{ft}｜{STATUS_LABELS.get(st_, st_)}）"
        for tc, nm, ft, st_ in zip(
            picker_df["ts_code"], picker_df["name"], picker_df["fund_type"], picker_df["status"],
        )
    }
    short_labels = dict(zip(picker_df["ts_code"], picker_df["name"]))

    pending_sync = st.session_state.pop("_cmp_sync", None)
    if pending_sync is not None:
        cleaned_sync = clamp_compare_codes([c for c in pending_sync if c in code_set], max_funds=MAX_COMPARE_FUNDS)
        st.session_state["compare_codes"] = cleaned_sync
        st.session_state["cmp_multi"] = cleaned_sync

    init_codes = clamp_compare_codes(
        [c for c in st.session_state.get("compare_codes", ["000001.OF", "110011.OF", "510300.SH"]) if c in code_set],
        max_funds=MAX_COMPARE_FUNDS,
    )
    if "cmp_multi" not in st.session_state:
        st.session_state["cmp_multi"] = init_codes

    with st.container(border=True):
        chosen = st.multiselect(
            f"选择对比基金（最多 {MAX_COMPARE_FUNDS} 只）",
            options=all_codes,
            max_selections=MAX_COMPARE_FUNDS,
            format_func=lambda c: picker_labels.get(c, c),
            key="cmp_multi",
        )
        codes = clamp_compare_codes(chosen, max_funds=MAX_COMPARE_FUNDS)
        st.session_state["compare_codes"] = codes
        with st.container(horizontal=True, gap="small", wrap=True):
            for plabel, pcodes in COMPARE_PRESETS.items():
                valid_p = [c for c in pcodes if c in code_set][:MAX_COMPARE_FUNDS]
                if valid_p and st.button(plabel, key=f"cmp_pre_{plabel}"):
                    st.session_state["_cmp_sync"] = valid_p
                    st.rerun()
            if st.button("清空", key="cmp_pre_clr", type="tertiary"):
                st.session_state["_cmp_sync"] = []
                st.rerun()

    with st.container(border=True):
        render_compare_panel(codes, snap_date, short_labels=short_labels, compact=False)

    render_stage1_footnote(str(snap_date))
