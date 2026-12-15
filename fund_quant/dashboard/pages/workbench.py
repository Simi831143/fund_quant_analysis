"""Unified 3-in-1 Research Workbench (`HANDOFF.md` §7 M6).

Seamlessly fuses:
  1. Screening & discovery (top filter deck + plain-language objective quick lenses + advanced popover)
  2. Live single-fund inspection (click any row on the left -> right pane updates in-place, zero page jump)
  3. Docked comparison tray & side-by-side multi-fund comparison (up to 5 funds, live add/remove)

Supports smooth layout expansion (`split` | `wide_table` | `wide_detail` | `wide_compare`)
without losing filter, scroll, or comparison context. Strictly read-only, zero scoring/picking.
"""
from __future__ import annotations

import html
import math
from datetime import date

import pandas as pd
import streamlit as st

from ...domain import MONEY_FUND_TYPES
from ..queries import cached_fund_picker_options, cached_screener_page, cached_snapshot_meta
from ..style import NEG_COLOR, PALETTE, POS_COLOR, render_notice
from ..transforms import (
    MARKET_LABELS,
    MAX_COMPARE_FUNDS,
    QUICK_LENSES,
    SORT_FIELD_LABELS,
    STATUS_LABELS,
    WINDOW_LABELS,
    clamp_compare_codes,
    truncate_fund_name,
)
from .compare import COMPARE_PRESETS, render_compare_panel
from .detail import render_detail_panel

QUICK_WINDOWS: tuple[str, ...] = ("1m", "3m", "6m", "ytd", "1y", "3y", "5y", "inception")
SHORT_WIN_LABELS: dict[str, str] = {
    "1w": "1周", "1m": "1月", "3m": "3月", "6m": "6月",
    "ytd": "今年", "1y": "1年", "2y": "2年", "3y": "3年",
    "5y": "5年", "inception": "成立来",
}

_SCR_NUM_KEYS = (
    "scr_smin", "scr_smax", "scr_amin", "scr_amax",
    "scr_rmin", "scr_rmax", "scr_annmin", "scr_mdd",
    "scr_shmin", "scr_fee", "scr_tmin", "scr_pp",
)


def _parse_opt_num(key: str) -> float | None:
    raw = str(st.session_state.get(key, "") or "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _opt_num_input(label: str, *, key: str, placeholder: str = "不限") -> float | None:
    raw = st.text_input(label, key=key, placeholder=placeholder).strip()
    if not raw:
        return None
    try:
        v = float(raw)
        return v if math.isfinite(v) else None
    except ValueError:
        st.caption(f"请输入有效数字：{label}")
        return None


def _style_signed_cell(val) -> str:
    try:
        if val is None or pd.isna(val):
            return "color: #94A3B8;"
        fv = float(val)
    except (TypeError, ValueError):
        return ""
    if fv > 1e-9:
        return f"color: {POS_COLOR}; font-weight: 600;"
    if fv < -1e-9:
        return f"color: {NEG_COLOR}; font-weight: 600;"
    return "color: #475569;"


def _style_mdd_cell(val) -> str:
    try:
        if val is None or pd.isna(val):
            return "color: #94A3B8;"
        fv = float(val)
    except (TypeError, ValueError):
        return ""
    if fv < -1e-9:
        return f"color: {NEG_COLOR};"
    return "color: #64748B;"


def _apply_lens_to_state(lens_name: str) -> None:
    """Apply an objective quick-lens shortcut cleanly into filter session_state."""
    cfg = QUICK_LENSES.get(lens_name, {})
    st.session_state["scr_ft"] = list(cfg.get("fund_types", ()))
    st.session_state["scr_mkt"] = list(cfg.get("markets", ()))
    st.session_state["scr_smin"] = str(int(cfg["min_scale_yi"])) if "min_scale_yi" in cfg else ""
    st.session_state["scr_fee"] = str(cfg["max_fee_pct"]) if "max_fee_pct" in cfg else ""
    st.session_state["scr_amin"] = str(int(cfg["min_age_years"])) if "min_age_years" in cfg else ""
    # Adjust sort intelligently when entering/leaving money-market lens
    if lens_name == "低费率 ≤0.5%":
        st.session_state["scr_sort_by"] = "latest_net_asset"
        st.session_state["_scr_prev_sort"] = "latest_net_asset"
        st.session_state["scr_sort_dir"] = "降序"
    elif lens_name == "货币现金":
        st.session_state["scr_sort_by"] = "money_7d_yield_mean"
        st.session_state["_scr_prev_sort"] = "money_7d_yield_mean"
        st.session_state["scr_sort_dir"] = "降序"
    elif st.session_state.get("scr_sort_by") in ("money_7d_yield_mean", "money_7d_yield_latest"):
        st.session_state["scr_sort_by"] = "latest_net_asset"
        st.session_state["_scr_prev_sort"] = "latest_net_asset"
        st.session_state["scr_sort_dir"] = "降序"
    st.session_state["scr_page"] = 1
    st.session_state["scr_page_inp"] = 1


def _init_defaults(snap_dates: list[date]) -> None:
    st.session_state.setdefault("selected_fund", "000001.OF")
    st.session_state.setdefault("compare_codes", ["000001.OF", "110011.OF", "510300.SH"])
    st.session_state.setdefault("wb_right_mode", "detail")   # detail | compare
    st.session_state.setdefault("wb_layout", "split")        # split | wide_table | wide_detail | wide_compare
    st.session_state.setdefault("wb_lens", "全部")
    st.session_state.setdefault("_wb_prev_lens", "全部")
    st.session_state.setdefault("scr_snap", snap_dates[0])
    st.session_state.setdefault("scr_win", "1y")
    st.session_state.setdefault("scr_q", "")
    st.session_state.setdefault("scr_ft", [])
    st.session_state.setdefault("scr_mkt", [])
    st.session_state.setdefault("scr_del", False)
    st.session_state.setdefault("scr_unk", False)
    st.session_state.setdefault("scr_main", False)
    st.session_state.setdefault("scr_comp", False)
    st.session_state.setdefault("scr_unrel", True)
    st.session_state.setdefault("scr_sort_by", "latest_net_asset")
    st.session_state.setdefault("scr_sort_dir", "降序")
    st.session_state.setdefault("_scr_prev_sort", "latest_net_asset")
    st.session_state.setdefault("scr_psize", 50)
    st.session_state.setdefault("scr_page", 1)
    for k in _SCR_NUM_KEYS:
        st.session_state.setdefault(k, "")


def _render_compare_dock(name_map: dict[str, str], all_codes: list[str], picker_labels: dict[str, str]) -> None:
    """Render slim, persistent docked comparison tray with colored dots & inline mode toggle."""
    compare_codes = clamp_compare_codes(st.session_state.get("compare_codes", []), max_funds=MAX_COMPARE_FUNDS)
    st.session_state["compare_codes"] = compare_codes
    right_mode = st.session_state.get("wb_right_mode", "detail")
    layout = st.session_state.get("wb_layout", "split")
    is_cmp_active = (right_mode == "compare" and layout == "split") or layout == "wide_compare"

    with st.container(border=True):
        # Inject exact Plotly palette color dots directly INSIDE each comparison chip button
        if compare_codes:
            dot_rules = []
            for idx, tc in enumerate(compare_codes):
                safe_k = f"dock_rm_{tc.replace('.', '_')}"
                dot_hex = PALETTE[idx % 5]
                dot_rules.append(
                    f".st-key-{safe_k} button {{ padding-left: 0.56rem !important; padding-right: 0.56rem !important; "
                    f"font-size: 0.76rem !important; background: #F8FAFC !important; }}"
                    f".st-key-{safe_k} button::before {{ content: ''; display: inline-block; width: 7px; height: 7px; "
                    f"border-radius: 50%; background: {dot_hex}; margin-right: 6px; flex-shrink: 0; }}"
                )
            st.markdown(f"<style>{''.join(dot_rules)}</style>", unsafe_allow_html=True)

        c_left, c_right = st.columns([5.3, 1.55], vertical_alignment="center")
        with c_left:
            with st.container(horizontal=True, vertical_alignment="center", gap="small", wrap=True):
                # Subtle navy count tag
                st.markdown(
                    f'<span style="display:inline-flex;align-items:center;gap:5px;white-space:nowrap;'
                    f'background:#0B1F3A;color:#FFFFFF;font-size:0.73rem;font-weight:700;'
                    f'padding:0.26rem 0.60rem;border-radius:7px;font-variant-numeric:tabular-nums;">'
                    f'对比栏 {len(compare_codes)}/{MAX_COMPARE_FUNDS}</span>',
                    unsafe_allow_html=True,
                )
                if compare_codes:
                    for tc in compare_codes:
                        safe_k = f"dock_rm_{tc.replace('.', '_')}"
                        short_nm = truncate_fund_name(name_map.get(tc, ""), 5)
                        if st.button(
                            f"{tc.split('.')[0]} {short_nm} ×".strip(),
                            key=safe_k,
                            help=f"点击移出 {tc} {name_map.get(tc, '')}",
                            type="secondary",
                        ):
                            nxt = [x for x in compare_codes if x != tc]
                            st.session_state["compare_codes"] = nxt
                            st.rerun()
                else:
                    st.caption("勾选左侧基金后点击“＋ 加入对比”，最多叠加 5 只基金同屏对比。")

                # Add / Presets popover right in the tray
                with st.popover("＋ 添加", help="快速套用示例组合或搜索添加任意基金"):
                    st.caption("一键示例组合")
                    code_set = set(all_codes)
                    for plabel, pcodes in COMPARE_PRESETS.items():
                        valid_p = [c for c in pcodes if c in code_set][:MAX_COMPARE_FUNDS]
                        if valid_p and st.button(plabel, key=f"dock_pre_{plabel}", width="stretch"):
                            st.session_state["compare_codes"] = valid_p
                            st.session_state["wb_right_mode"] = "compare"
                            if st.session_state.get("wb_layout") in ("wide_table", "wide_detail"):
                                st.session_state["wb_layout"] = "split"
                            st.rerun()
                    st.divider()
                    st.caption(f"按代码/名称添加（当前 {len(compare_codes)}/{MAX_COMPARE_FUNDS}）")
                    add_pick = st.selectbox(
                        "选择基金",
                        options=all_codes,
                        index=None,
                        placeholder="输入代码或简称搜索…",
                        format_func=lambda c: picker_labels.get(c, c),
                        label_visibility="collapsed",
                        key="dock_add_pick",
                    )
                    if st.button(
                        "添加到对比栏",
                        type="primary",
                        disabled=(not add_pick) or (len(compare_codes) >= MAX_COMPARE_FUNDS and add_pick not in compare_codes),
                        width="stretch",
                        key="dock_add_go",
                    ):
                        if add_pick:
                            st.session_state["compare_codes"] = clamp_compare_codes(
                                compare_codes + [add_pick], max_funds=MAX_COMPARE_FUNDS,
                            )
                            st.rerun()

                if compare_codes:
                    if st.button("清空", key="dock_clr", type="tertiary"):
                        st.session_state["compare_codes"] = []
                        st.rerun()

        with c_right:
            with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
                if st.button(
                    "单基详情",
                    key="dock_mode_det",
                    type="primary" if not is_cmp_active else "secondary",
                ):
                    st.session_state["wb_right_mode"] = "detail"
                    st.session_state["wb_layout"] = "wide_detail" if layout == "wide_compare" else "split"
                    st.rerun()
                if st.button(
                    f"多基对比 ({len(compare_codes)})",
                    key="dock_mode_cmp",
                    type="primary" if is_cmp_active else "secondary",
                ):
                    st.session_state["wb_right_mode"] = "compare"
                    st.session_state["wb_layout"] = "wide_compare" if layout == "wide_detail" else "split"
                    st.rerun()


def render(*, default_layout: str | None = None) -> None:
    """Render the unified 3-in-1 Research Workbench."""
    if st.session_state.pop("_scr_reset", False):
        for k in list(st.session_state.keys()):
            if k.startswith("scr_") or k in (
                "_scr_filter_sig", "_scr_prev_sort", "wb_lens", "_wb_prev_lens",
                "wb_lens_widget", "wb_win_seg", "wb_win_adv",
            ):
                del st.session_state[k]

    meta = cached_snapshot_meta()
    snap_dates: list[date] = meta["snapshot_dates"]
    if not snap_dates:
        st.error("`fund_metrics` 暂无快照数据，请先运行 M5 指标计算。")
        return

    _init_defaults(snap_dates)
    if default_layout and "_wb_layout_init" not in st.session_state:
        st.session_state["wb_layout"] = default_layout
        st.session_state["_wb_layout_init"] = True

    # Apply deferred sort-dir toggle before rendering widgets
    if st.session_state.pop("_wb_flip_dir", False):
        cur_d = st.session_state.get("scr_sort_dir", "降序")
        st.session_state["scr_sort_dir"] = "升序" if cur_d == "降序" else "降序"

    # Support deep-link ?code=510300.SH
    qp_code = st.query_params.get("code")
    if isinstance(qp_code, str) and qp_code.strip():
        cu = qp_code.strip().upper()
        if st.session_state.get("_wb_last_qp_code") != cu:
            st.session_state["selected_fund"] = cu
            st.session_state["_wb_last_qp_code"] = cu

    # Apply quick lens change cleanly before popover widgets mount
    pending_lens = st.session_state.pop("_wb_apply_lens", None)
    if pending_lens is not None and pending_lens in QUICK_LENSES:
        _apply_lens_to_state(pending_lens)
        st.session_state["wb_lens"] = pending_lens
        st.session_state["_wb_prev_lens"] = pending_lens
        st.session_state["wb_lens_widget"] = pending_lens

    picker_df = cached_fund_picker_options(include_delisted=True)
    all_codes = picker_df["ts_code"].tolist()
    name_map = dict(zip(picker_df["ts_code"], picker_df["name"]))
    picker_labels = {
        tc: f"{tc} · {nm}（{ft}｜{STATUS_LABELS.get(st_, st_)}）"
        for tc, nm, ft, st_ in zip(
            picker_df["ts_code"], picker_df["name"], picker_df["fund_type"], picker_df["status"],
        )
    }

    layout = st.session_state.get("wb_layout", "split")
    snap_date: date = st.session_state.get("scr_snap", snap_dates[0])
    if snap_date not in snap_dates:
        snap_date = snap_dates[0]
        st.session_state["scr_snap"] = snap_date

    # =================================================================
    # ROW 1: Compact Command & Filter Deck (hidden only when expanded full detail/compare)
    # =================================================================
    if layout in ("split", "wide_table"):
        with st.container(border=True):
            # Line 1: Search | Window pills | Sort + dir | Advanced popover | Reset
            r1_search, r1_win, r1_sort, r1_adv = st.columns([1.85, 3.35, 1.50, 1.15], vertical_alignment="center")
            with r1_search:
                search = st.text_input(
                    "搜索基金",
                    placeholder="搜索代码 / 简称 / 基金公司，如 510300、易方达…",
                    label_visibility="collapsed",
                    key="scr_q",
                )
            with r1_win:
                cur_win = st.session_state.get("scr_win", "1y")
                if "wb_win_seg" not in st.session_state:
                    st.session_state["wb_win_seg"] = cur_win if cur_win in QUICK_WINDOWS else None
                picked_w = st.segmented_control(
                    "统计窗口",
                    options=list(QUICK_WINDOWS),
                    format_func=lambda w: SHORT_WIN_LABELS[w],
                    label_visibility="collapsed",
                    key="wb_win_seg",
                )
                if picked_w and picked_w != cur_win:
                    st.session_state["scr_win"] = picked_w
                window = st.session_state.get("scr_win", "1y")

            with r1_sort:
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    sort_by = st.selectbox(
                        "排序指标",
                        options=list(SORT_FIELD_LABELS.keys()),
                        format_func=lambda k: SORT_FIELD_LABELS[k],
                        label_visibility="collapsed",
                        key="scr_sort_by",
                    )
                    default_asc = sort_by in ("peer_percentile", "total_fee_rate_pct", "volatility", "tracking_error", "ts_code")
                    if st.session_state.get("_scr_prev_sort") != sort_by:
                        st.session_state["scr_sort_dir"] = "升序" if default_asc else "降序"
                        st.session_state["_scr_prev_sort"] = sort_by
                    ascending = st.session_state.get("scr_sort_dir", "降序") == "升序"
                    dir_icon = "↑" if ascending else "↓"
                    if st.button(dir_icon, key="wb_dir_btn", help="当前：" + ("升序（低→高）" if ascending else "降序（高→低）") + "，点击切换"):
                        st.session_state["_wb_flip_dir"] = True
                        st.rerun()

            # Count active advanced filters for subtle badge number
            adv_count = sum(1 for k in _SCR_NUM_KEYS if _parse_opt_num(k) is not None)
            adv_count += (1 if st.session_state.get("scr_ft") else 0)
            adv_count += (1 if st.session_state.get("scr_mkt") else 0)
            adv_count += (1 if st.session_state.get("scr_comp") else 0)
            adv_count += (1 if st.session_state.get("scr_unk") else 0)
            adv_lbl = f"筛选 ({adv_count})" if adv_count > 0 else "高级筛选"

            with r1_adv:
                with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
                    with st.popover(adv_lbl, help="展开精细指标、类型、规模、年限与快照日筛选"):
                        st.markdown("**基础范围**")
                        pa1, pa2 = st.columns(2)
                        with pa1:
                            snap_date = st.selectbox(
                                "指标快照日", options=snap_dates,
                                format_func=lambda d: str(d), key="scr_snap",
                            )
                        with pa2:
                            win_full = st.selectbox(
                                "全部 10 窗口（含 1w/2y）",
                                options=list(WINDOW_LABELS.keys()),
                                index=list(WINDOW_LABELS.keys()).index(window),
                                format_func=lambda w: f"{WINDOW_LABELS[w]} ({w})",
                                key="wb_win_adv",
                            )
                            if win_full != window:
                                st.session_state["scr_win"] = win_full
                                window = win_full
                        fund_types = st.multiselect("基金类型", options=meta["fund_types"], key="scr_ft")
                        markets = st.multiselect(
                            "交易市场", options=["O", "E"],
                            format_func=lambda m: f"{MARKET_LABELS[m]} ({m})", key="scr_mkt",
                        )
                        cb1, cb2, cb3 = st.columns(3)
                        with cb1:
                            only_complete = st.checkbox("仅完整窗口", key="scr_comp")
                        with cb2:
                            exclude_unreliable = st.checkbox("排除复权不可靠", key="scr_unrel", help="排除 M2 隔离的 adj_unreliable 基金")
                        with cb3:
                            include_unknown = st.checkbox("含状态为空", key="scr_unk")

                        st.divider()
                        st.markdown("**规模与成立年限**")
                        g1, g2 = st.columns(2)
                        with g1:
                            min_scale_yi = _opt_num_input("最小规模 (亿)", key="scr_smin")
                            min_age = _opt_num_input("最短年限 (年)", key="scr_amin")
                        with g2:
                            max_scale_yi = _opt_num_input("最大规模 (亿)", key="scr_smax")
                            max_age = _opt_num_input("最长年限 (年)", key="scr_amax")

                        st.markdown("**收益、风险与费率阈值**")
                        m1, m2 = st.columns(2)
                        with m1:
                            min_ret = _opt_num_input("区间收益 ≥ (%)", key="scr_rmin")
                            min_ann = _opt_num_input("年化收益 ≥ (%)", key="scr_annmin")
                            min_sharpe = _opt_num_input("夏普比率 ≥", key="scr_shmin")
                            min_tenure = _opt_num_input("经理任期 ≥ (年)", key="scr_tmin")
                        with m2:
                            max_ret = _opt_num_input("区间收益 ≤ (%)", key="scr_rmax")
                            max_mdd = _opt_num_input("最大回撤幅度 ≤ (%)", key="scr_mdd", placeholder="如 20 表示 ≥ -20%")
                            max_fee = _opt_num_input("综合年费率 ≤ (%)", key="scr_fee")
                            max_peer_pct = _opt_num_input("同类排名前 ≤ (%)", key="scr_pp", placeholder="如 25 表示前25%")

                    if st.button("重置", key="wb_reset_btn", type="secondary", help="重置全部筛选与排序"):
                        st.session_state["_scr_reset"] = True
                        st.rerun()

            # Line 2: Plain-language objective Quick Lens Pills + inline main-share / delisted checkboxes
            l_pills, l_toggles = st.columns([4.6, 1.4], vertical_alignment="center")
            with l_pills:
                if "wb_lens_widget" not in st.session_state:
                    st.session_state["wb_lens_widget"] = st.session_state.get("wb_lens", "全部")
                picked_lens = st.pills(
                    "快捷视图",
                    options=list(QUICK_LENSES.keys()),
                    label_visibility="collapsed",
                    key="wb_lens_widget",
                )
                if picked_lens and picked_lens != st.session_state.get("_wb_prev_lens"):
                    st.session_state["_wb_apply_lens"] = picked_lens
                    st.rerun()
            with l_toggles:
                with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="medium"):
                    main_share_only = st.checkbox("仅主份额", key="scr_main", help="去重 C/E/I/Y 子份额")
                    include_delisted = st.checkbox("含已清盘", key="scr_del", help="默认隐藏 status='D' 已清盘基金")
    else:
        # Read existing filter state when expanded in full-width detail/compare
        search = st.session_state.get("scr_q", "")
        window = st.session_state.get("scr_win", "1y")
        sort_by = st.session_state.get("scr_sort_by", "latest_net_asset")
        ascending = st.session_state.get("scr_sort_dir", "降序") == "升序"
        fund_types = list(st.session_state.get("scr_ft", []))
        markets = list(st.session_state.get("scr_mkt", []))
        include_delisted = bool(st.session_state.get("scr_del", False))
        include_unknown = bool(st.session_state.get("scr_unk", False))
        main_share_only = bool(st.session_state.get("scr_main", False))
        only_complete = bool(st.session_state.get("scr_comp", False))
        exclude_unreliable = bool(st.session_state.get("scr_unrel", True))
        min_scale_yi = _parse_opt_num("scr_smin")
        max_scale_yi = _parse_opt_num("scr_smax")
        min_age = _parse_opt_num("scr_amin")
        max_age = _parse_opt_num("scr_amax")
        min_ret = _parse_opt_num("scr_rmin")
        max_ret = _parse_opt_num("scr_rmax")
        min_ann = _parse_opt_num("scr_annmin")
        max_mdd = _parse_opt_num("scr_mdd")
        min_sharpe = _parse_opt_num("scr_shmin")
        max_fee = _parse_opt_num("scr_fee")
        min_tenure = _parse_opt_num("scr_tmin")
        max_peer_pct = _parse_opt_num("scr_pp")

    # =================================================================
    # ROW 2: Persistent Docked Comparison Tray (always within 1 click!)
    # =================================================================
    _render_compare_dock(name_map, all_codes, picker_labels)

    # =================================================================
    # ROW 3: Fluid Stage (`split` | `wide_table` | `wide_detail` | `wide_compare`)
    # =================================================================
    if layout == "wide_detail":
        cur_code = st.session_state.get("selected_fund", "000001.OF")
        with st.container(border=True):
            render_detail_panel(
                cur_code,
                snap_date,
                active_window=window,
                compact=False,
                on_collapse=lambda: st.session_state.__setitem__("wb_layout", "split"),
                on_switch_fund=lambda c: (
                    st.session_state.__setitem__("selected_fund", c),
                    st.query_params.__setitem__("code", c),
                ),
            )
        return

    if layout == "wide_compare":
        with st.container(border=True):
            render_compare_panel(
                list(st.session_state.get("compare_codes", [])),
                snap_date,
                short_labels=name_map,
                active_window=window,
                compact=False,
                on_collapse=lambda: (
                    st.session_state.__setitem__("wb_layout", "split"),
                    st.session_state.__setitem__("wb_right_mode", "compare"),
                ),
                on_back_detail=lambda: (
                    st.session_state.__setitem__("wb_right_mode", "detail"),
                    st.session_state.__setitem__("wb_layout", "wide_detail"),
                ),
            )
        return

    # Query screener rows for `split` and `wide_table`
    page_size = int(st.session_state.get("scr_psize", 50))
    filter_sig = (
        snap_date, window, search.strip(), tuple(fund_types), tuple(markets),
        include_delisted, include_unknown, main_share_only, only_complete, exclude_unreliable,
        min_scale_yi, max_scale_yi, min_age, max_age, min_ret, max_ret, min_ann,
        max_mdd, min_sharpe, max_fee, min_tenure, max_peer_pct, sort_by, ascending, page_size,
    )
    if st.session_state.get("_scr_filter_sig") != filter_sig:
        st.session_state["_scr_filter_sig"] = filter_sig
        st.session_state["scr_page"] = 1
        st.session_state["_wb_tbl_ver"] = int(st.session_state.get("_wb_tbl_ver", 0)) + 1
        st.session_state["_wb_last_tbl_pick"] = None

    req_page = max(1, int(st.session_state.get("scr_page", 1)))
    if st.session_state.get("_wb_prev_page") != req_page:
        st.session_state["_wb_prev_page"] = req_page
        st.session_state["_wb_tbl_ver"] = int(st.session_state.get("_wb_tbl_ver", 0)) + 1
        st.session_state["_wb_last_tbl_pick"] = None
    query_kwargs = dict(
        snapshot_date=snap_date,
        window=window,
        search=search,
        fund_types=tuple(fund_types),
        markets=tuple(markets),
        include_delisted=include_delisted,
        include_unknown_status=include_unknown,
        main_share_only=main_share_only,
        only_complete=only_complete,
        exclude_unreliable=exclude_unreliable,
        min_scale_yi=min_scale_yi,
        max_scale_yi=max_scale_yi,
        min_age_years=min_age,
        max_age_years=max_age,
        min_return_pct=min_ret,
        max_return_pct=max_ret,
        min_ann_return_pct=min_ann,
        max_drawdown_pct=max_mdd,
        min_sharpe=min_sharpe,
        max_fee_pct=max_fee,
        min_mgr_tenure=min_tenure,
        max_peer_pct=max_peer_pct,
        sort_by=sort_by,
        ascending=ascending,
        limit=page_size,
        offset=(req_page - 1) * page_size,
    )
    df, total = cached_screener_page(**query_kwargs)
    max_page = max(1, math.ceil(total / page_size))
    if req_page > max_page:
        req_page = 1
        st.session_state["scr_page"] = 1
        df, total = cached_screener_page(**{**query_kwargs, "offset": 0})

    is_money_only = bool(fund_types) and set(fund_types).issubset(MONEY_FUND_TYPES)
    win_short = SHORT_WIN_LABELS.get(window, window)

    def _render_list_pane(*, wide: bool) -> None:
        with st.container(border=True):
            # Clean list header bar
            lh1, lh2 = st.columns([2.6, 1.8], vertical_alignment="center")
            with lh1:
                status_txt = "含已清盘" if include_delisted else "仅存续"
                st.markdown(
                    f'<div style="display:flex;align-items:baseline;gap:0.45rem;flex-wrap:wrap;">'
                    f'<span style="font-size:0.95rem;font-weight:750;color:#0B1F3A;font-variant-numeric:tabular-nums;">'
                    f'命中 {total:,d} 只</span>'
                    f'<span style="font-size:0.72rem;color:#7B8798;">{html.escape(status_txt)} · 窗口 {html.escape(WINDOW_LABELS[window])}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with lh2:
                with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
                    if wide:
                        if st.button("⤡ 返回分栏", key="wb_tbl_col", type="primary"):
                            st.session_state["wb_layout"] = "split"
                            st.rerun()
                    else:
                        if st.button("⤢ 全表", key="wb_tbl_exp", help="展开 18 列完整筛选表"):
                            st.session_state["wb_layout"] = "wide_table"
                            st.rerun()

            if df.empty:
                render_notice("当前筛选条件下未命中任何基金，可点击右上角“重置”或放宽阈值。", kind="info")
                return

            full_disp = pd.DataFrame({
                "代码": df["ts_code"],
                "基金简称": df["name"],
                "类型": df["fund_type"].fillna("未知").map(lambda x: str(x).replace("短期理财债券型", "理财债")),
                "市场": df["market"].map(lambda x: MARKET_LABELS.get(str(x), "—")),
                "状态": df["status"].map(lambda x: STATUS_LABELS.get(str(x) if pd.notna(x) else "UNKNOWN", "—")),
                "管理人": df["management"].fillna("—"),
                "年限": pd.to_numeric(df["age_years"], errors="coerce"),
                "规模(亿)": pd.to_numeric(df["latest_net_asset"], errors="coerce") / 1e8,
                f"{win_short}收益": pd.to_numeric(df["total_return"], errors="coerce") * 100.0,
                "年化收益": pd.to_numeric(df["ann_return"], errors="coerce") * 100.0,
                "最大回撤": pd.to_numeric(df["max_drawdown"], errors="coerce") * 100.0,
                "波动率": pd.to_numeric(df["volatility"], errors="coerce") * 100.0,
                "夏普": pd.to_numeric(df["sharpe"], errors="coerce"),
                "卡玛": pd.to_numeric(df["calmar"], errors="coerce"),
                "7日年化": pd.to_numeric(df["money_7d_yield_mean"], errors="coerce") * 100.0,
                "同类前%": pd.to_numeric(df["peer_percentile"], errors="coerce") * 100.0,
                "同类排名": [
                    f"{int(r)}/{int(c)}" if pd.notna(r) and pd.notna(c) else "—"
                    for r, c in zip(df["peer_rank"], df["peer_count"])
                ],
                "年费率": pd.to_numeric(df["total_fee_rate_pct"], errors="coerce"),
                "前十大": pd.to_numeric(df["top10_holding_ratio"], errors="coerce") * 100.0,
                "任期(年)": pd.to_numeric(df["mgr_tenure_years"], errors="coerce"),
                "规模同比": pd.to_numeric(df["scale_change_yoy"], errors="coerce") * 100.0,
            })

            ret_col = f"{win_short}收益"
            if wide:
                col_order = (
                    ["代码", "基金简称", "类型", "状态", "管理人", "规模(亿)", "7日年化", "同类排名", "同类前%", "年费率", "任期(年)", "规模同比"]
                    if is_money_only
                    else ["代码", "基金简称", "类型", "市场", "状态", "管理人", "规模(亿)", "年限",
                          ret_col, "年化收益", "最大回撤", "波动率", "夏普", "卡玛", "同类排名", "年费率", "前十大", "任期(年)", "规模同比"]
                )
            else:
                # 5 crisp, zero-horizontal-scroll scannable columns for split view (all 19 cols in ⤢ 全表)
                col_order = (
                    ["代码", "基金简称", "规模(亿)", "7日年化", "年费率"]
                    if is_money_only
                    else ["代码", "基金简称", "规模(亿)", ret_col, "最大回撤"]
                )

            view_df = full_disp[col_order].copy()
            fmt_all: dict[str, str] = {
                "规模(亿)": "{:.1f}",
                "年限": "{:.1f}",
                ret_col: "{:+.2f}%",
                "年化收益": "{:+.2f}%",
                "最大回撤": "{:.2f}%",
                "波动率": "{:.2f}%",
                "夏普": "{:.2f}",
                "卡玛": "{:.2f}",
                "7日年化": "{:.3f}%",
                "同类前%": "{:.1f}%",
                "年费率": "{:.2f}%",
                "前十大": "{:.1f}%",
                "任期(年)": "{:.1f}",
                "规模同比": "{:+.1f}%",
            }
            fmt_active = {k: v for k, v in fmt_all.items() if k in view_df.columns}
            signed_cols = [c for c in (ret_col, "年化收益", "规模同比") if c in view_df.columns]
            styler = view_df.style.format(fmt_active, na_rep="—")
            if signed_cols:
                styler = styler.map(_style_signed_cell, subset=signed_cols)
            if "最大回撤" in view_df.columns:
                styler = styler.map(_style_mdd_cell, subset=["最大回撤"])

            # Helpful inline hint strip depending on right-pane mode
            right_mode = st.session_state.get("wb_right_mode", "detail")
            cur_sel = st.session_state.get("selected_fund")
            cmp_list = list(st.session_state.get("compare_codes", []))
            if not wide and right_mode == "compare" and cur_sel:
                in_c = cur_sel in cmp_list
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    st.caption(f"选中：`{cur_sel}` {truncate_fund_name(name_map.get(cur_sel, ''), 10)}")
                    if in_c:
                        if st.button("移出对比", key="wb_quick_rm", type="secondary"):
                            st.session_state["compare_codes"] = [x for x in cmp_list if x != cur_sel]
                            st.rerun()
                    else:
                        if st.button("＋ 加入对比", key="wb_quick_add", type="primary", disabled=len(cmp_list) >= MAX_COMPARE_FUNDS):
                            st.session_state["compare_codes"] = clamp_compare_codes(cmp_list + [cur_sel], max_funds=MAX_COMPARE_FUNDS)
                            st.rerun()
            elif not wide:
                st.caption("勾选左侧行首方框，右侧即时联动展示详情与走势")

            tbl_ver = int(st.session_state.get("_wb_tbl_ver", 0))
            col_cfg = (
                {
                    "代码": st.column_config.TextColumn(width=86),
                    "基金简称": st.column_config.TextColumn(width=146),
                    "规模(亿)": st.column_config.NumberColumn(width=74),
                    ret_col: st.column_config.NumberColumn(width=80),
                    "最大回撤": st.column_config.NumberColumn(width=78),
                    "7日年化": st.column_config.NumberColumn(width=80),
                    "年费率": st.column_config.NumberColumn(width=72),
                }
                if not wide
                else {
                    "代码": st.column_config.TextColumn(width="small"),
                    "基金简称": st.column_config.TextColumn(width="medium"),
                }
            )
            sel_state = st.dataframe(
                styler,
                width="stretch",
                height=640 if not wide else 560,
                row_height=37,
                hide_index=True,
                on_select="rerun",
                selection_mode="multi-row" if wide else "single-row",
                key=f"wb_tbl_wide_{tbl_ver}" if wide else f"wb_tbl_split_{tbl_ver}",
                column_config=col_cfg,
            )

            sel_rows = sel_state.selection.rows if sel_state and hasattr(sel_state, "selection") else []
            if not wide and sel_rows:
                idx0 = sel_rows[0]
                if idx0 < len(df):
                    picked = str(df.iloc[idx0]["ts_code"])
                    if picked != st.session_state.get("_wb_last_tbl_pick"):
                        st.session_state["_wb_last_tbl_pick"] = picked
                        st.session_state["selected_fund"] = picked
                        st.query_params["code"] = picked
                        st.rerun()

            if wide:
                sel_codes = [str(df.iloc[i]["ts_code"]) for i in sel_rows if i < len(df)]
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", wrap=True):
                    with st.container(horizontal=True, gap="small"):
                        if st.button("查看首只详情", type="primary", disabled=not sel_codes, key="wb_w_det"):
                            st.session_state["selected_fund"] = sel_codes[0]
                            st.session_state["wb_right_mode"] = "detail"
                            st.session_state["wb_layout"] = "split"
                            st.rerun()
                        if st.button(f"加入对比 ({len(sel_codes)})", disabled=not sel_codes, key="wb_w_cmp"):
                            st.session_state["compare_codes"] = clamp_compare_codes(
                                cmp_list + sel_codes, max_funds=MAX_COMPARE_FUNDS,
                            )
                            st.session_state["wb_right_mode"] = "compare"
                            st.session_state["wb_layout"] = "split"
                            st.rerun()
                    st.download_button(
                        "导出当前页 CSV",
                        data=full_disp.to_csv(index=False).encode("utf-8-sig"),
                        file_name=f"fund_screener_{snap_date}_{window}_p{req_page}.csv",
                        mime="text/csv",
                        key="wb_w_csv",
                    )

            # Compact pagination footer
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    if st.button("‹", key=f"pg_prev_{wide}", disabled=req_page <= 1, help="上一页"):
                        st.session_state["scr_page"] = req_page - 1
                        st.rerun()
                    st.caption(f"第 **{req_page}** / {max_page:,d} 页")
                    if st.button("›", key=f"pg_next_{wide}", disabled=req_page >= max_page, help="下一页"):
                        st.session_state["scr_page"] = req_page + 1
                        st.rerun()
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    if not wide:
                        st.download_button(
                            "CSV",
                            data=full_disp.to_csv(index=False).encode("utf-8-sig"),
                            file_name=f"fund_screener_{snap_date}_{window}_p{req_page}.csv",
                            mime="text/csv",
                            help="导出当前页完整 21 列 CSV",
                            key="wb_s_csv",
                        )
                    st.selectbox(
                        "每页", options=[50, 100, 200], label_visibility="collapsed",
                        key="scr_psize", width=78,
                    )
            if exclude_unreliable:
                st.caption("已排除 M2 隔离的复权不可靠基金（可在“高级筛选”中关闭）· 规模为合并净资产")

    if layout == "wide_table":
        _render_list_pane(wide=True)
        return

    # Default golden Master-Detail split view: Left list (44%) | Right live inspector (56%)
    col_list, col_stage = st.columns([4.40, 5.60], gap="medium", vertical_alignment="top")
    with col_list:
        _render_list_pane(wide=False)

    with col_stage:
        with st.container(border=True):
            if st.session_state.get("wb_right_mode") == "compare":
                render_compare_panel(
                    list(st.session_state.get("compare_codes", [])),
                    snap_date,
                    short_labels=name_map,
                    active_window=window,
                    compact=True,
                    on_expand=lambda: st.session_state.__setitem__("wb_layout", "wide_compare"),
                    on_back_detail=lambda: st.session_state.__setitem__("wb_right_mode", "detail"),
                )
            else:
                cur_code = st.session_state.get("selected_fund", "000001.OF")
                if not df.empty and cur_code not in name_map:
                    cur_code = str(df.iloc[0]["ts_code"])
                    st.session_state["selected_fund"] = cur_code
                render_detail_panel(
                    cur_code,
                    snap_date,
                    active_window=window,
                    compact=True,
                    on_expand=lambda: st.session_state.__setitem__("wb_layout", "wide_detail"),
                    on_switch_fund=lambda c: (
                        st.session_state.__setitem__("selected_fund", c),
                        st.query_params.__setitem__("code", c),
                    ),
                    on_open_compare=lambda: st.session_state.__setitem__("wb_right_mode", "compare"),
                )
