"""Single-fund Detail Inspector panel (`HANDOFF.md` §7 M6).

Designed primarily to embed seamlessly inside the unified Research Workbench (both compact
split-view and spacious full-width mode), and also provides a standalone `render()` entry
for deep links (`?view=detail&code=...`) and direct testing.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

import pandas as pd
import streamlit as st

from ...calc.metrics import is_money_like_fund
from ..charts import (
    PLOTLY_CONFIG,
    fig_asset_allocation,
    fig_drawdown_curve,
    fig_etf_premium_discount,
    fig_industry_allocation,
    fig_manager_timeline,
    fig_money_7d_curve,
    fig_nav_curve,
    fig_rolling_1y_return,
    fig_scale_and_share,
    fig_yearly_return_bar,
)
from ..queries import (
    cached_asset_allocation,
    cached_etf_premium_series,
    cached_fund_dq_issues,
    cached_fund_events,
    cached_fund_fees,
    cached_fund_managers,
    cached_fund_metrics_all_windows,
    cached_fund_nav_series,
    cached_fund_picker_options,
    cached_fund_profile,
    cached_fund_yearly_returns,
    cached_group_scale_series,
    cached_index_catalog,
    cached_index_series,
    cached_industry_allocation,
    cached_latest_bond_holdings,
    cached_money_yield_series,
    cached_snapshot_meta,
    cached_stock_holding_periods,
    cached_top10_stock_holding,
)
from ..style import (
    render_fund_hero,
    render_kpi_grid,
    render_notice,
    render_section_title,
    render_stage1_footnote,
)
from ..transforms import (
    MARKET_LABELS,
    MAX_COMPARE_FUNDS,
    STATUS_LABELS,
    WINDOW_LABELS,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_merged_scale_series,
    compute_money_7d_frame,
    compute_rolling_1y_return,
    compute_top10_display_table,
    date_range_preset,
    deduplicate_allocation_sources,
    format_pct,
    format_rank,
    format_ratio,
    format_yi,
    merge_money_7d_frames,
    normalize_nav_series,
    prepare_industry_area_frame,
    prepare_manager_timeline,
    value_tone,
)

QUICK_SAMPLES: list[tuple[str, str]] = [
    ("000001.OF", "华夏成长"),
    ("110011.OF", "易方达精选"),
    ("510300.SH", "沪深300ETF"),
    ("000198.OF", "天弘余额宝"),
    ("001228.OF", "已清盘示例"),
]


def _default_switch_fund(code: str) -> None:
    st.session_state["selected_fund"] = code
    st.session_state["_dtl_sync"] = code
    st.query_params["code"] = code


def render_detail_panel(
    cur_code: str,
    snap_date: date,
    *,
    active_window: str = "1y",
    compact: bool = True,
    on_expand: Callable[[], None] | None = None,
    on_collapse: Callable[[], None] | None = None,
    on_switch_fund: Callable[[str], None] | None = None,
    on_open_compare: Callable[[], None] | None = None,
) -> None:
    """Render the full editorial single-fund detail inspector inside the current container."""
    switch_fn = on_switch_fund or _default_switch_fund

    # Reset fund-specific sticky widget states whenever focused fund changes
    if st.session_state.get("_dtl_prev_fund") != cur_code:
        for sk in ("dtl_bmk", "dtl_hp", "dtl_nav_type"):
            st.session_state.pop(sk, None)
        st.session_state["_dtl_prev_fund"] = cur_code

    profile = cached_fund_profile(cur_code)
    if not profile:
        render_notice(f"未在 fund 主表找到基金 {cur_code}。", kind="warn")
        return

    is_money = is_money_like_fund(cur_code, profile.get("fund_type"))
    is_unrel = bool(profile.get("is_adj_unreliable"))
    status_raw = profile.get("status") or "UNKNOWN"
    status_tone = "green" if status_raw == "L" else ("red" if status_raw == "D" else "amber")
    main_code = profile.get("main_code")

    compare_codes: list[str] = list(st.session_state.get("compare_codes", []))
    in_compare = cur_code in compare_codes

    # Top hero row: fund identity (left) + crisp action controls (right)
    h_left, h_right = st.columns([3.4, 1.8], vertical_alignment="top")
    with h_left:
        badges: list[tuple[str, str]] = [
            (profile["ts_code"], "navy"),
            (STATUS_LABELS.get(status_raw, status_raw), status_tone),
            (profile.get("fund_type") or "未知类型", "blue"),
            (MARKET_LABELS.get(profile.get("market") or "", "未知市场"), "slate"),
        ]
        if profile.get("invest_type") and profile.get("invest_type") != profile.get("fund_type"):
            badges.append((str(profile["invest_type"]), "slate"))
        if is_money:
            badges.append(("7日年化口径", "green"))
        if is_unrel:
            badges.append(("复权不可靠已隔离", "red"))

        meta_parts = [
            f"管理人：{profile.get('management') or '—'}",
            f"成立：{profile.get('found_date') or '—'}",
        ]
        if profile.get("custodian") and not compact:
            meta_parts.append(f"托管：{profile.get('custodian')}")
        if profile.get("delist_date") or profile.get("due_date"):
            meta_parts.append(f"终止：{profile.get('delist_date') or profile.get('due_date')}")

        render_fund_hero(
            profile.get("name") or cur_code,
            " · ".join(meta_parts),
            badges=badges,
        )

    with h_right:
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if in_compare:
                if st.button("✓ 已在对比", key=f"dtl_cmp_rm_{cur_code}", help="点击从对比栏移出"):
                    nxt = [c for c in compare_codes if c != cur_code]
                    st.session_state["compare_codes"] = nxt
                    st.session_state["_cmp_sync"] = nxt
                    st.rerun()
            else:
                at_limit = len(compare_codes) >= MAX_COMPARE_FUNDS
                if st.button(
                    "＋ 加入对比",
                    key=f"dtl_cmp_add_{cur_code}",
                    type="primary",
                    disabled=at_limit,
                    help=(f"对比栏已满 {MAX_COMPARE_FUNDS} 只，请先移除一只" if at_limit else "加入顶部对比栏"),
                ):
                    nxt = clamp_compare_codes(compare_codes + [cur_code], max_funds=MAX_COMPARE_FUNDS)
                    st.session_state["compare_codes"] = nxt
                    st.session_state["_cmp_sync"] = nxt
                    st.rerun()

            if on_expand and compact:
                if st.button("⤢ 全屏", key=f"dtl_exp_{cur_code}", help="展开为全宽详情视图"):
                    on_expand()
                    st.rerun()
            elif on_collapse and not compact:
                if st.button("⤡ 分栏", key=f"dtl_col_{cur_code}", help="返回左表右详分栏视图"):
                    on_collapse()
                    st.rerun()
            elif on_open_compare and len(compare_codes) >= 1:
                if st.button(f"对比 ({len(compare_codes)})", key=f"dtl_gocmp_{cur_code}"):
                    on_open_compare()
                    st.rerun()

    # Sibling share classes inline pill switcher (A / C / E / I / Y)
    siblings = profile.get("siblings") or []
    if len(siblings) > 1:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.caption(f"同基金份额（{len(siblings)}）：")
            for sib in siblings[:8]:
                stc = sib["ts_code"]
                is_self = stc == cur_code
                s_nm = str(sib.get("name") or "")
                suffix = s_nm.split("-")[-1] if "-" in s_nm and len(s_nm.split("-")[-1]) <= 3 else ""
                tag = f"{stc} ({suffix})" if suffix else stc
                if st.button(
                    tag,
                    key=f"sib_{cur_code}_{stc}",
                    type="primary" if is_self else "secondary",
                    disabled=is_self,
                ):
                    switch_fn(stc)
                    st.rerun()

    if is_unrel:
        render_notice(
            "该基金在 M2 校验中被标记为 adj_unreliable（复权净值不可靠），v2 复权净值与 M5 净值指标已隔离置空，当前仅展示原始单位/累计净值与质量明细。",
            kind="danger",
        )
    if is_money:
        render_notice(
            "货币类/短期理财债不计算净值回撤与夏普比率，改按 7 日年化收益率展示（优先采用 AkShare 官方每日 7 日年化，历史缺口由 Tushare 复利净值无缝衔接）。",
            kind="info",
        )

    # Load M5 10-window metrics
    mdf = cached_fund_metrics_all_windows(cur_code, snap_date)
    by_w = {r["window"]: r for _, r in mdf.iterrows()} if not mdf.empty else {}
    focus_w = active_window if active_window in by_w else "1y"
    r_focus = by_w.get(focus_w)
    r_inc = by_w.get("inception")
    r_1y = by_w.get("1y")
    r_3y = by_w.get("3y")

    scale_dt = r_inc["latest_scale_date"] if (r_inc is not None and pd.notna(r_inc["latest_scale_date"])) else None
    scale_sub = f"截至 {scale_dt}" if scale_dt else "暂无季报"
    if r_inc is not None and pd.notna(r_inc.get("scale_change_yoy")):
        scale_sub = f"同比 {format_pct(r_inc['scale_change_yoy'], 1, signed=True)} · {scale_dt}"

    fee_known = bool(r_inc is not None and r_inc.get("sales_fee_known"))
    fee_sub = "管理+托管+销售费" if fee_known else "管理+托管（未含销售费）"

    if is_money:
        sec_m_lbl = "近3年 7日年化均值" if focus_w != "3y" else "近1年 7日年化均值"
        sec_m_row = r_3y if focus_w != "3y" else r_1y
        kpi_items = [
            {
                "label": f"{WINDOW_LABELS.get(focus_w, focus_w)} 7日年化均值",
                "value": format_pct(r_focus["money_7d_yield_mean"], 3) if r_focus is not None else "—",
                "sub": format_rank(r_focus["peer_rank"], r_focus["peer_count"], r_focus["peer_percentile"]) if r_focus is not None else "—",
                "tone": "accent" if (r_focus is not None and pd.notna(r_focus["money_7d_yield_mean"])) else "muted",
                "title": "选定窗口内每日复利7日年化收益率的算术均值",
            },
            {
                "label": "最新 7日年化",
                "value": format_pct(r_inc["money_7d_yield_latest"], 3) if r_inc is not None else "—",
                "sub": f"截至 {r_inc['as_of_nav_date']}" if (r_inc is not None and pd.notna(r_inc["as_of_nav_date"])) else "—",
                "tone": "pos" if (r_inc is not None and pd.notna(r_inc["money_7d_yield_latest"]) and r_inc["money_7d_yield_latest"] > 0) else "muted",
                "title": "最近一个有效观测日的复利7日年化收益率",
            },
            {
                "label": "成立来 7日年化均值",
                "value": format_pct(r_inc["money_7d_yield_mean"], 3) if r_inc is not None else "—",
                "sub": format_rank(r_inc["peer_rank"], r_inc["peer_count"]) if r_inc is not None else "—",
                "tone": "",
                "title": "基金成立以来全历史7日年化均值",
            },
            {
                "label": sec_m_lbl,
                "value": format_pct(sec_m_row["money_7d_yield_mean"], 3) if sec_m_row is not None else "—",
                "sub": format_rank(sec_m_row["peer_rank"], sec_m_row["peer_count"], sec_m_row["peer_percentile"]) if sec_m_row is not None else "不足窗口期",
                "tone": "",
            },
            {
                "label": "全基金合并规模",
                "value": format_yi(r_inc["latest_net_asset"]) if r_inc is not None else "—",
                "sub": scale_sub,
                "tone": "",
                "title": "同主代码全部份额合并资产净值（亿元）",
            },
            {
                "label": "综合年费率",
                "value": format_pct(r_inc["total_fee_rate_pct"], 2, already_pct=True) if r_inc is not None else "—",
                "sub": fee_sub,
                "tone": "",
            },
        ]
    else:
        sec_w_label = "近3年年化" if focus_w != "3y" else "近1年收益"
        sec_val = (r_3y["ann_return"] if r_3y is not None else None) if focus_w != "3y" else (r_1y["total_return"] if r_1y is not None else None)
        sec_sub = (
            f"夏普 {format_ratio(r_3y['sharpe'], 2)}" if (focus_w != "3y" and r_3y is not None and pd.notna(r_3y["sharpe"]))
            else (format_rank(r_1y["peer_rank"], r_1y["peer_count"]) if (focus_w == "3y" and r_1y is not None) else "不足窗口期")
        )
        mdd_src = r_focus if (r_focus is not None and pd.notna(r_focus["max_drawdown"])) else r_inc
        mdd_lbl = f"{WINDOW_LABELS.get(focus_w, focus_w)}最大回撤" if (r_focus is not None and pd.notna(r_focus["max_drawdown"])) else "成立来最大回撤"
        mdd_sub = (
            f"成立来 {format_pct(r_inc['max_drawdown'], 2)}"
            if (mdd_src is r_focus and r_inc is not None and focus_w != "inception" and pd.notna(r_inc["max_drawdown"]))
            else (f"谷底 {mdd_src['mdd_trough_date']}" if (mdd_src is not None and pd.notna(mdd_src.get("mdd_trough_date"))) else "—")
        )
        kpi_items = [
            {
                "label": f"{WINDOW_LABELS.get(focus_w, focus_w)}收益",
                "value": format_pct(r_focus["total_return"], 2, signed=True) if r_focus is not None else "—",
                "sub": format_rank(r_focus["peer_rank"], r_focus["peer_count"], r_focus["peer_percentile"]) if r_focus is not None else "未满窗口期",
                "tone": value_tone(r_focus["total_return"] if r_focus is not None else None),
                "title": "复权净值区间涨跌幅（红涨绿跌）及同类竞赛排名",
            },
            {
                "label": sec_w_label,
                "value": format_pct(sec_val, 2, signed=True),
                "sub": sec_sub,
                "tone": value_tone(sec_val),
                "title": "复利年化收益（不足1年不年化）",
            },
            {
                "label": "成立来累计收益",
                "value": format_pct(r_inc["total_return"], 2, signed=True) if r_inc is not None else "—",
                "sub": f"年化 {format_pct(r_inc['ann_return'], 2, signed=True)}" if (r_inc is not None and pd.notna(r_inc["ann_return"])) else "成立不足1年",
                "tone": value_tone(r_inc["total_return"] if r_inc is not None else None),
                "title": "自首个有效复权净值日以来的累计收益率",
            },
            {
                "label": mdd_lbl,
                "value": format_pct(mdd_src["max_drawdown"], 2) if mdd_src is not None else "—",
                "sub": mdd_sub,
                "tone": "neg" if (mdd_src is not None and pd.notna(mdd_src["max_drawdown"]) and mdd_src["max_drawdown"] < -0.001) else "muted",
                "title": "区间内从最高点到最低点的最大历史回撤幅度",
            },
            {
                "label": "全基金合并规模",
                "value": format_yi(r_inc["latest_net_asset"]) if r_inc is not None else "—",
                "sub": scale_sub,
                "tone": "",
                "title": "经 resolve_merged_net_asset 统一的全基金合并资产净值",
            },
            {
                "label": "综合年费率",
                "value": format_pct(r_inc["total_fee_rate_pct"], 2, already_pct=True) if r_inc is not None else "—",
                "sub": fee_sub,
                "tone": "",
                "title": "管理费 + 托管费 + 销售服务费（%/年）",
            },
        ]
    render_kpi_grid(kpi_items, cols=3 if compact else 6)

    # Inline tabs — clean, zero emoji clutter
    t_nav, t_hold, t_scale, t_meta, t_win = st.tabs([
        "走势与风险", "持仓与配置", "规模与经理", "费率与体检", "全窗口指标",
    ])

    # -----------------------------------------------------------------
    # Tab 1: NAV Curve, Index Overlay, Drawdown, Rolling 1Y, Yearly, ETF Prem
    # -----------------------------------------------------------------
    with t_nav:
        nav_df = cached_fund_nav_series(cur_code)
        divs_df, splits_df = cached_fund_events(cur_code)
        yr_df = cached_fund_yearly_returns((cur_code,))

        my_df = cached_money_yield_series(cur_code) if is_money else pd.DataFrame()
        if nav_df.empty and my_df.empty:
            render_notice("该基金在 fund_nav 与 fund_money_yield 中暂无净值/收益记录。", kind="info")
        elif is_money:
            der_y7 = compute_money_7d_frame(nav_df["nav_date"].tolist(), nav_df["adj_nav_src"].tolist()) if not nav_df.empty else None
            y7_df = merge_money_7d_frames(der_y7, my_df)
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                m_mode = st.segmented_control(
                    "曲线视图", ["7日年化收益率", "复利累计净值"], default="7日年化收益率",
                    label_visibility="collapsed", key="dtl_mmode",
                ) or "7日年化收益率"
                preset = st.pills(
                    "区间", ["近6月", "近1年", "近3年", "近5年", "全部"], default="近3年",
                    label_visibility="collapsed", key="dtl_mpreset",
                ) or "全部"
            if m_mode.startswith("7日") and not y7_df.empty:
                sd = date_range_preset(y7_df["nav_date"].max(), preset)
                plot_y = y7_df[y7_df["nav_date"] >= sd] if sd else y7_df
                st.plotly_chart(fig_money_7d_curve(plot_y, fund_label=cur_code), width="stretch", config=PLOTLY_CONFIG)
            else:
                raw_m = nav_df[["nav_date", "adj_nav_src"]].dropna().rename(columns={"adj_nav_src": "nav"})
                if not raw_m.empty:
                    sd = date_range_preset(raw_m["nav_date"].max(), preset)
                    raw_m = raw_m[raw_m["nav_date"] >= sd] if sd else raw_m
                    st.plotly_chart(
                        fig_nav_curve(raw_m, fund_label=cur_code, nav_col_label="adj_nav_src"),
                        width="stretch", config=PLOTLY_CONFIG,
                    )
                else:
                    render_notice("暂无有效 adj_nav_src 序列。", kind="info")
        else:
            has_adj = nav_df["adj_nav"].notna().any()
            nav_choices = ["复权净值 (v2)", "单位净值", "累计净值"] if has_adj else ["单位净值", "累计净值"]
            if st.session_state.get("dtl_nav_type") not in nav_choices:
                st.session_state["dtl_nav_type"] = nav_choices[0]

            idx_cat = cached_index_catalog()
            idx_opts = ["不叠加"] + idx_cat["ts_code"].tolist()
            idx_names = {r["ts_code"]: f"{r['ts_code']} · {r['name']}" for _, r in idx_cat.iterrows()}
            default_bmk = (
                r_inc["benchmark_code"]
                if (r_inc is not None and pd.notna(r_inc.get("benchmark_code")) and r_inc["benchmark_code"] in idx_names)
                else "不叠加"
            )
            if st.session_state.get("dtl_bmk") not in idx_opts:
                st.session_state["dtl_bmk"] = default_bmk

            c_type, c_bmk = st.columns([1.35, 1.45], vertical_alignment="bottom")
            with c_type:
                nav_choice = st.radio(
                    "净值口径", options=nav_choices, horizontal=True, key="dtl_nav_type",
                )
            with c_bmk:
                bmk_pick = st.selectbox(
                    "叠加参考指数（自动归一化起点=1.0）",
                    options=idx_opts,
                    format_func=lambda x: "不叠加参考指数" if x == "不叠加" else idx_names.get(x, x),
                    key="dtl_bmk",
                )

            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", wrap=True):
                preset = st.pills(
                    "时间区间",
                    options=["近6月", "今年以来", "近1年", "近3年", "近5年", "近10年", "全部"],
                    default="近3年",
                    label_visibility="collapsed",
                    key="dtl_preset",
                ) or "全部"
                with st.container(horizontal=True, gap="medium", vertical_alignment="center"):
                    log_scale = st.checkbox("对数坐标", value=False, key="dtl_log")
                    show_divs = st.checkbox("分红日标记", value=False, key="dtl_divs")

            col_map = {"复权净值 (v2)": "adj_nav", "单位净值": "unit_nav", "累计净值": "accum_nav"}
            sel_col = col_map[nav_choice]
            sub_nav = nav_df[["nav_date", sel_col]].dropna().rename(columns={sel_col: "nav"})
            sub_nav = sub_nav[sub_nav["nav"] > 0].reset_index(drop=True)

            if sub_nav.empty:
                render_notice(f"当前口径 {nav_choice} 无有效净值点。", kind="info")
            else:
                max_d = sub_nav["nav_date"].max()
                min_cut = date_range_preset(max_d, preset)
                sliced = sub_nav[sub_nav["nav_date"] >= min_cut].reset_index(drop=True) if min_cut else sub_nav

                div_dates: list[date] | None = None
                if show_divs and not divs_df.empty:
                    ex_s = divs_df["ex_date"].dropna().tolist()
                    s0, s1 = sliced["nav_date"].iloc[0], sliced["nav_date"].iloc[-1]
                    div_dates = sorted({d for d in ex_s if s0 <= d <= s1}, reverse=True)

                nav_h = 340 if compact else 420
                if bmk_pick != "不叠加":
                    bdf_raw = cached_index_series(bmk_pick).rename(columns={"close": "nav"})
                    norm_map, eff_s, eff_e = normalize_nav_series(
                        {"fund": sliced, "bmk": bdf_raw}, common_start=True, base=1.0,
                    )
                    if "fund" in norm_map:
                        f_ret = float(norm_map["fund"]["cum_return"].iloc[-1]) * 100.0
                        b_ret = float(norm_map["bmk"]["cum_return"].iloc[-1]) * 100.0 if "bmk" in norm_map else None
                        hint = f"{eff_s} ~ {eff_e} · 基金 {f_ret:+.2f}%" + (f" vs 指数 {b_ret:+.2f}%" if b_ret is not None else "")
                        render_section_title("净值走势（归一化对比）", hint)
                        st.plotly_chart(
                            fig_nav_curve(
                                norm_map["fund"],
                                fund_label=cur_code,
                                nav_col_label=nav_choice,
                                bmk_df=norm_map.get("bmk"),
                                bmk_label=idx_names.get(bmk_pick, bmk_pick),
                                normalized=True,
                                log_scale=log_scale,
                                div_dates=div_dates,
                                height=nav_h,
                            ),
                            width="stretch", config=PLOTLY_CONFIG,
                        )
                else:
                    s0, s1 = sliced["nav_date"].iloc[0], sliced["nav_date"].iloc[-1]
                    last_v = float(sliced["nav"].iloc[-1])
                    render_section_title(f"{nav_choice}走势", f"{s0} ~ {s1} · 最新 {last_v:.4f}")
                    st.plotly_chart(
                        fig_nav_curve(
                            sliced,
                            fund_label=cur_code,
                            nav_col_label=nav_choice,
                            normalized=False,
                            log_scale=log_scale,
                            div_dates=div_dates,
                            height=nav_h,
                        ),
                        width="stretch", config=PLOTLY_CONFIG,
                    )

                # Drawdown & Rolling 1Y (stacked cleanly in compact split-view, side-by-side in full-width!)
                dd_col_df, dd_sum = compute_drawdown_curve(sliced["nav_date"].tolist(), sliced["nav"].tolist())
                roll_base = nav_df[["nav_date", "adj_nav" if has_adj else "unit_nav"]].dropna()
                roll_df = compute_rolling_1y_return(roll_base["nav_date"].tolist(), roll_base.iloc[:, 1].tolist())
                if not roll_df.empty and min_cut is not None:
                    r_slice = roll_df[roll_df["nav_date"] >= min_cut]
                    if not r_slice.empty:
                        roll_df = r_slice

                def _draw_dd() -> None:
                    if dd_sum:
                        rec_txt = f"修复 {dd_sum['recovery_date']}" if dd_sum["recovery_date"] else "未修复"
                        dd_hint = f"最大 {dd_sum['max_drawdown']*100:.2f}% · 当前 {dd_sum['current_drawdown']*100:.2f}% · {rec_txt}"
                    else:
                        dd_hint = ""
                    render_section_title("动态回撤曲线", dd_hint)
                    if not dd_col_df.empty:
                        st.plotly_chart(fig_drawdown_curve(dd_col_df, dd_sum, height=250 if compact else 285), width="stretch", config=PLOTLY_CONFIG)

                def _draw_roll() -> None:
                    if not roll_df.empty:
                        pos_r = float((roll_df["rolling_return"] > 0).mean()) * 100.0
                        r_hint = f"正收益占比 {pos_r:.1f}% · 最高 {roll_df['rolling_return'].max()*100:+.1f}% · 最低 {roll_df['rolling_return'].min()*100:+.1f}%"
                        render_section_title("滚动 1 年收益率（365日）", r_hint)
                        st.plotly_chart(fig_rolling_1y_return(roll_df, height=250 if compact else 285), width="stretch", config=PLOTLY_CONFIG)
                    else:
                        render_section_title("滚动 1 年收益率（365日）", "历史不足1年或存在>45天断档")
                        render_notice("有效连续历史不足 1 年，暂无滚动 1 年收益曲线。", kind="info")

                if compact:
                    _draw_dd()
                    _draw_roll()
                else:
                    col_dd, col_r1 = st.columns(2)
                    with col_dd:
                        _draw_dd()
                    with col_r1:
                        _draw_roll()

        # Yearly returns bar chart (both regular & money funds)
        render_section_title("逐年收益表现", "* 表示非完整自然年，不参与当年同类排名 · 红正绿负")
        if not yr_df.empty:
            st.plotly_chart(
                fig_yearly_return_bar(yr_df, is_money=is_money, height=280 if compact else 320),
                width="stretch", config=PLOTLY_CONFIG,
            )
            with st.expander("查看逐年收益明细表", expanded=False):
                ydisp = pd.DataFrame({
                    "年份": yr_df["year"],
                    "完整年": yr_df["is_full_year"].map(lambda x: "是" if x else "否"),
                    "起日": yr_df["start_date"],
                    "止日": yr_df["end_date"],
                    "观测日": yr_df["obs_days"],
                    "收益率(%)": yr_df["total_return"] * 100.0 if not is_money else None,
                    "7日年化均值(%)": yr_df["money_7d_yield_mean"] * 100.0 if is_money else None,
                    "波动率(%)": yr_df["volatility"] * 100.0 if not is_money else None,
                    "最大回撤(%)": yr_df["max_drawdown"] * 100.0 if not is_money else None,
                    "同类排名": [format_rank(r, c, p) for r, c, p in zip(yr_df["peer_rank"], yr_df["peer_count"], yr_df["peer_percentile"])],
                })
                ydisp = ydisp.drop(columns=["收益率(%)", "波动率(%)", "最大回撤(%)"]) if is_money else ydisp.drop(columns=["7日年化均值(%)"])
                st.dataframe(ydisp.sort_values("年份", ascending=False), width="stretch", hide_index=True)
        else:
            render_notice("暂无逐年收益记录。", kind="info")

        # Exchange-traded ETF/LOF/REITs premium/discount curve (M4)
        if profile.get("market") == "E":
            prem_df = cached_etf_premium_series(cur_code)
            if not prem_df.empty:
                last_p = prem_df.iloc[-1]
                render_section_title(
                    "场内折溢价率走势",
                    f"最新 {last_p['trade_date']} · {last_p['premium_rate']*100:+.2f}%（收盘 {last_p['close']:.4f} / 净值 {last_p['unit_nav']:.4f}）",
                )
                st.plotly_chart(fig_etf_premium_discount(prem_df), width="stretch", config=PLOTLY_CONFIG)

    # -----------------------------------------------------------------
    # Tab 2: Asset allocation, Industry allocation, Top-10 holdings
    # -----------------------------------------------------------------
    with t_hold:
        adf, a_src_code = cached_asset_allocation(cur_code, main_code)
        idf, i_src_code = cached_industry_allocation(cur_code, main_code)

        def _draw_asset() -> None:
            hint = f"已关联主份额 {a_src_code}" if (not adf.empty and a_src_code != cur_code) else "PIT 定期报告"
            if not compact and not idf.empty:
                ah1, ah2 = st.columns([3.0, 1.2], vertical_alignment="center")
                with ah1:
                    render_section_title("资产配置随时间变化", hint)
                with ah2:
                    st.markdown('<div style="height:38px;"></div>', unsafe_allow_html=True)
            else:
                render_section_title("资产配置随时间变化", hint)
            if not adf.empty:
                adf_dedup = deduplicate_allocation_sources(adf)
                st.plotly_chart(fig_asset_allocation(adf_dedup), width="stretch", config=PLOTLY_CONFIG)
                if pd.to_numeric(adf_dedup["ratio"], errors="coerce").max() > 100.0:
                    st.caption("注：债券型基金因正回购杠杆，资产占净资产比可超过 100%。")
                with st.expander("展开资产配置明细", expanded=False):
                    st.dataframe(adf_dedup.sort_values(["end_date", "asset_type"], ascending=[False, True]), width="stretch", hide_index=True)
            else:
                render_notice("暂无资产配置数据（AkShare 近 3 年全市场补全正在后台持续推进）。", kind="info")

        def _draw_industry() -> None:
            hint = f"已关联主份额 {i_src_code}" if (not idf.empty and i_src_code != cur_code) else "按平均权重聚合"
            ih1, ih2 = st.columns([3.0, 1.2], vertical_alignment="center")
            with ih1:
                render_section_title("行业配置随时间变化", hint)
            top_n_ind = 8
            if not idf.empty:
                with ih2:
                    top_n_ind = st.selectbox(
                        "展示行业数",
                        options=[5, 6, 8, 10, 12],
                        index=2,
                        format_func=lambda n: f"前 {n} 大行业",
                        label_visibility="collapsed",
                        key="dtl_ind_n",
                    )
                ind_area = prepare_industry_area_frame(idf, top_n=top_n_ind)
                st.plotly_chart(fig_industry_allocation(ind_area), width="stretch", config=PLOTLY_CONFIG)
                with st.expander("展开行业配置明细", expanded=False):
                    st.dataframe(idf.sort_values(["end_date", "nav_ratio"], ascending=[False, False]), width="stretch", hide_index=True)
            else:
                render_notice("暂无行业配置数据（纯债/货基或待后台补全）。", kind="info")

        if compact:
            _draw_asset()
            _draw_industry()
        else:
            ac, ic = st.columns(2)
            with ac:
                _draw_asset()
            with ic:
                _draw_industry()

        periods_df = cached_stock_holding_periods(cur_code)
        if periods_df.empty and main_code and main_code != cur_code:
            periods_df = cached_stock_holding_periods(main_code)
            hold_query_code = main_code
        else:
            hold_query_code = cur_code

        render_section_title(
            "前十大股票持仓",
            f"已关联主份额 {hold_query_code}" if hold_query_code != cur_code else "以全基金合并净资产作分母",
        )
        if not periods_df.empty:
            p_opts = list(range(len(periods_df)))
            p_labels = {
                i: (
                    f"{r['end_date']} · {r['source']} · 公告日 "
                    f"{r['ann_date'] if pd.notna(r['ann_date']) else str(r['ann_date_est']) + '(估)'}"
                )
                for i, r in periods_df.iterrows()
            }
            if st.session_state.get("dtl_hp") not in p_opts:
                st.session_state["dtl_hp"] = 0
            p_idx = st.selectbox("报告期", options=p_opts, format_func=lambda i: p_labels[i], key="dtl_hp")
            pr = periods_df.iloc[p_idx]
            ann_d = pr["ann_date"] if pd.notna(pr["ann_date"]) else None
            hdf, mna = cached_top10_stock_holding(hold_query_code, pr["end_date"], pr["source"], ann_d, main_code)
            disp_h, tot_pct, h_note = compute_top10_display_table(
                hdf, merged_net_asset=mna, fund_name=profile.get("name"),
            )
            if h_note:
                render_notice(h_note, kind="info")
            elif tot_pct is not None:
                st.caption(
                    f"前十大合计占合并净资产 **{tot_pct:.2f}%**"
                    + (f"（分母合并净资产 {mna/1e8:,.2f} 亿元）" if mna else "")
                )
            if not disp_h.empty:
                max_w = float(disp_h["calc_nav_pct"].max()) if disp_h["calc_nav_pct"].notna().any() else 10.0
                show_h = pd.DataFrame({
                    "#": disp_h["rank"],
                    "股票代码": disp_h["symbol"],
                    "股票名称": disp_h["stock_name"].fillna("—"),
                    "占净值比(%)": disp_h["calc_nav_pct"],
                    "市值(万元)": disp_h["mkv_wan"],
                    "持股数": disp_h["amount"],
                    "单位": disp_h["amount_unit"].fillna("—"),
                })
                st.dataframe(
                    show_h,
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "#": st.column_config.NumberColumn(width="small", format="%d"),
                        "占净值比(%)": st.column_config.ProgressColumn(
                            min_value=0.0, max_value=max(10.0, max_w * 1.15), format="%.2f%%",
                        ),
                        "市值(万元)": st.column_config.NumberColumn(format="%,.1f"),
                        "持股数": st.column_config.NumberColumn(format="%,.0f"),
                    },
                )
        else:
            render_notice("暂无股票前十大持仓记录（纯债/货基/新发基金属正常情况）。", kind="info")

        bdf, b_src = cached_latest_bond_holdings(cur_code, main_code)
        if not bdf.empty:
            b_hint = f"报告期 {bdf['end_date'].iloc[0]}" + (f" · 关联主份额 {b_src}" if b_src != cur_code else "")
            render_section_title("最新债券持仓", b_hint)
            bshow = pd.DataFrame({
                "#": bdf["rank"],
                "债券代码": bdf["bond_code"],
                "债券名称": bdf["bond_name"].fillna("—"),
                "占净值比(%)": bdf["nav_ratio"],
                "市值": bdf["mkv"],
                "单位": bdf["mkv_unit"].fillna("—"),
            })
            st.dataframe(
                bshow,
                width="stretch",
                hide_index=True,
                column_config={
                    "占净值比(%)": st.column_config.NumberColumn(format="%.2f%%"),
                    "市值": st.column_config.NumberColumn(format="%,.2f"),
                },
            )

    # -----------------------------------------------------------------
    # Tab 3: Scale & Share trend, Manager timeline
    # -----------------------------------------------------------------
    with t_scale:
        g_scale = cached_group_scale_series(cur_code, main_code)
        sc_df = compute_merged_scale_series(g_scale, self_ts_code=cur_code)
        is_q = bool(sc_df["is_quarterly"].iloc[0]) if (not sc_df.empty and "is_quarterly" in sc_df.columns) else True
        render_section_title(
            "规模与份额走势",
            "柱=全基金合并净资产(亿) · 线=本份额(亿份)" if is_q else "非季末实际披露日回退走势",
        )
        if not sc_df.empty:
            st.plotly_chart(fig_scale_and_share(sc_df), width="stretch", config=PLOTLY_CONFIG)
            if is_q:
                st.caption("已通过 resolve_merged_net_asset 平滑衔接 Tushare 2026-03-31 分份额 → 2026-06-30 合并净资产切换。")
            else:
                st.caption("该基金暂无季末定期报告规模（如新发场内 ETF），已自动展示实际披露日走势（超 120 日按月末抽样）。")
            with st.expander("展开规模与份额明细表", expanded=False):
                disp_sc = sc_df.drop(columns=["is_quarterly"], errors="ignore").sort_values("end_date", ascending=False)
                st.dataframe(disp_sc, width="stretch", hide_index=True)
        else:
            render_notice("暂无规模与份额数据。", kind="info")

        mgr_df = cached_fund_managers(cur_code)
        render_section_title("基金经理任职时间线", f"共 {len(mgr_df)} 条任职记录 · 蓝=在任 · 灰=离任")
        if not mgr_df.empty:
            close_candidates = [d for d in (profile.get("delist_date"), profile.get("due_date")) if d is not None]
            close_d = min(close_candidates) if (profile.get("status") == "D" and close_candidates) else None
            tl_df, null_begin_cnt = prepare_manager_timeline(mgr_df, as_of_date=snap_date, fund_close_date=close_d)
            if null_begin_cnt > 0:
                render_notice(f"有 {null_begin_cnt} 条记录缺失 begin_date（未画入甘特图，不虚构日期，见下方明细表）。", kind="warn")
            if not tl_df.empty:
                st.plotly_chart(fig_manager_timeline(tl_df), width="stretch", config=PLOTLY_CONFIG)
            m_show = pd.DataFrame({
                "姓名": mgr_df["name"],
                "性别": mgr_df["gender"].fillna("—"),
                "学历": mgr_df["edu"].fillna("—"),
                "任职日": mgr_df["begin_date"],
                "离任日": mgr_df["end_date"],
                "推断标识": mgr_df["person_key"].fillna("—"),
            })
            st.dataframe(m_show, width="stretch", hide_index=True)
            resumes = mgr_df[mgr_df["resume"].notna()][["name", "resume"]].drop_duplicates("name")
            if not resumes.empty:
                with st.expander("展开基金经理简历", expanded=False):
                    for _, rr in resumes.iterrows():
                        st.markdown(f"**{rr['name']}**：{rr['resume']}")
        else:
            render_notice("fund_manager 表暂无该基金经理记录。", kind="info")

    # -----------------------------------------------------------------
    # Tab 4: Fee schedule, Dividends/Splits, Data quality issues
    # -----------------------------------------------------------------
    with t_meta:
        render_section_title("运作费率与认申赎阶梯费率", "年化百分点 (%/年)")
        render_kpi_grid([
            {"label": "管理费 (%/年)", "value": format_pct(r_inc["mgmt_fee_pct"] if r_inc is not None else profile.get("m_fee"), 2, already_pct=True)},
            {"label": "托管费 (%/年)", "value": format_pct(r_inc["cust_fee_pct"] if r_inc is not None else profile.get("c_fee"), 2, already_pct=True)},
            {"label": "销售服务费 (%/年)", "value": format_pct(r_inc["sales_fee_pct"], 2, already_pct=True) if r_inc is not None else "—"},
            {"label": "综合年费率", "value": format_pct(r_inc["total_fee_rate_pct"], 2, already_pct=True) if r_inc is not None else "—", "sub": "含销售费" if fee_known else "未含销售费"},
        ], cols=4)

        fee_df = cached_fund_fees(cur_code)
        if not fee_df.empty:
            fshow = pd.DataFrame({
                "费用类型": fee_df["fee_type"],
                "适用条件": fee_df["cond_raw"].fillna("—"),
                "费率(%)": fee_df["rate"],
                "固定费用(元)": fee_df["fixed_fee"],
                "原始文本": fee_df["raw_rate"].fillna("—"),
                "来源": fee_df["source"],
            })
            st.dataframe(fshow, width="stretch", hide_index=True)
        else:
            render_notice("fund_fee_schedule 暂无该基金明细记录。", kind="info")

        dc1, dc2 = st.columns(2)
        with dc1:
            render_section_title("分红记录", f"共 {len(divs_df)} 条（含全进度）")
            if not divs_df.empty:
                st.dataframe(divs_df, width="stretch", hide_index=True, height=220)
            else:
                st.caption("无分红记录。")
        with dc2:
            render_section_title("拆分/折算记录", f"共 {len(splits_df)} 条")
            if not splits_df.empty:
                st.dataframe(splits_df, width="stretch", hide_index=True, height=220)
            else:
                st.caption("无拆分/折算记录。")

        dq_df, dq_rule_sum, dq_total = cached_fund_dq_issues(cur_code)
        dq_hint = f"全量精确 {dq_total:,d} 条 · 明细展示最新 {len(dq_df):,d} 条" if dq_total > len(dq_df) else f"共 {dq_total:,d} 条"
        render_section_title("数据质量体检 (data_quality_issue)", dq_hint)
        if dq_total > 0:
            rule_disp = dq_rule_sum.rename(columns={
                "table_name": "表名", "rule": "规则", "resolved": "已解决", "issue_count": "精确行数",
            })
            st.dataframe(
                rule_disp, width="stretch", hide_index=True,
                column_config={"精确行数": st.column_config.NumberColumn(format="%,d")},
            )
            with st.expander(f"展开问题明细（最新 {len(dq_df):,d} / {dq_total:,d} 条）", expanded=dq_total <= 20):
                st.dataframe(dq_df, width="stretch", hide_index=True, height=260)
        else:
            render_notice("该基金在 data_quality_issue 中无任何异常记录。", kind="info")

    # -----------------------------------------------------------------
    # Tab 5: Full 10-window M5 deterministic metrics table
    # -----------------------------------------------------------------
    with t_win:
        render_section_title("M5 全窗口确定性指标矩阵", f"快照日 {snap_date} · calc_version='v1'")
        if not mdf.empty:
            w_rows = []
            for _, r in mdf.iterrows():
                base = {
                    "窗口": f"{WINDOW_LABELS.get(r['window'], r['window'])} ({r['window']})",
                    "完整": "✓" if r["is_complete"] else "—",
                    "起日": r["start_date"],
                    "止日": r["as_of_nav_date"],
                    "观测日": r["obs_days"],
                }
                if is_money:
                    base.update({
                        "7日年化均值": format_pct(r["money_7d_yield_mean"], 3),
                        "最新7日年化": format_pct(r["money_7d_yield_latest"], 3),
                        "同类排名": format_rank(r["peer_rank"], r["peer_count"], r["peer_percentile"]),
                    })
                else:
                    base.update({
                        "区间收益": format_pct(r["total_return"], 2, signed=True),
                        "年化收益": format_pct(r["ann_return"], 2, signed=True),
                        "波动率": format_pct(r["volatility"], 2),
                        "下行波动": format_pct(r["downside_vol"], 2),
                        "最大回撤": format_pct(r["max_drawdown"], 2),
                        "夏普": format_ratio(r["sharpe"]),
                        "索提诺": format_ratio(r["sortino"]),
                        "卡玛": format_ratio(r["calmar"]),
                        "基准": r["benchmark_code"] or "—",
                        "Beta": format_ratio(r["beta"]),
                        "Alpha": format_pct(r["alpha"], 2, signed=True),
                        "跟踪误差": format_pct(r["tracking_error"], 2),
                        "信息比率": format_ratio(r["info_ratio"]),
                        "月胜率": format_pct(r["monthly_win_rate"], 1),
                        "同类排名": format_rank(r["peer_rank"], r["peer_count"], r["peer_percentile"]),
                    })
                w_rows.append(base)
            st.dataframe(pd.DataFrame(w_rows), width="stretch", hide_index=True, height=395)
        else:
            render_notice("暂无 M5 指标快照（可能为无净值或被隔离基金）。", kind="info")

        if profile.get("benchmark"):
            st.caption(f"招募说明书原始业绩基准（仅供阅读展示，M5 严格未解析）：{profile['benchmark']}")


def render() -> None:
    """Standalone detail entry (no sidebar) for deep links & backward-compatible AppTest."""
    meta = cached_snapshot_meta()
    snap_date: date | None = meta["latest_snapshot"]
    if snap_date is None:
        st.error("`fund_metrics` 暂无快照数据，请先运行 M5 指标计算。")
        return

    qp_code = st.query_params.get("code")
    if isinstance(qp_code, str) and qp_code.strip() and st.session_state.get("_last_qp") != qp_code.strip().upper():
        code_up = qp_code.strip().upper()
        st.session_state["selected_fund"] = code_up
        st.session_state["_dtl_sync"] = code_up
        st.session_state["_last_qp"] = code_up

    picker_df = cached_fund_picker_options(include_delisted=True)
    all_codes = picker_df["ts_code"].tolist()
    label_lookup = {
        tc: f"{tc} · {nm}（{ft}｜{STATUS_LABELS.get(st_, st_)}）"
        for tc, nm, ft, st_ in zip(
            picker_df["ts_code"], picker_df["name"], picker_df["fund_type"], picker_df["status"],
        )
    }
    sync_code = st.session_state.pop("_dtl_sync", None)
    if sync_code and sync_code in label_lookup:
        st.session_state["dtl_picker"] = sync_code
        st.session_state["selected_fund"] = sync_code

    cur_code = st.session_state.get("selected_fund", "000001.OF")
    if cur_code not in label_lookup and all_codes:
        cur_code = all_codes[0]
        st.session_state["selected_fund"] = cur_code
    if "dtl_picker" not in st.session_state or st.session_state["dtl_picker"] not in label_lookup:
        st.session_state["dtl_picker"] = cur_code

    with st.container(border=True):
        pc1, pc2 = st.columns([2.6, 3.0], vertical_alignment="bottom")
        with pc1:
            chosen = st.selectbox(
                "搜索切换基金",
                options=all_codes,
                format_func=lambda c: label_lookup.get(c, c),
                key="dtl_picker",
            )
            if chosen != cur_code:
                st.session_state["selected_fund"] = chosen
                st.query_params["code"] = chosen
                cur_code = chosen
        with pc2:
            with st.container(horizontal=True, gap="small", horizontal_alignment="right", wrap=True):
                for scode, slabel in QUICK_SAMPLES:
                    if scode in label_lookup:
                        if st.button(slabel, key=f"qs_{scode}", type="secondary"):
                            _default_switch_fund(scode)
                            st.rerun()

    with st.container(border=True):
        render_detail_panel(cur_code, snap_date, compact=False)

    render_stage1_footnote(str(snap_date))
