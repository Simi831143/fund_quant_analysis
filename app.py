"""Streamlit entrypoint for the Milestone 6 Unified Fund Research Workbench.

Run locally:
    streamlit run app.py
    # or: python -X utf8 scripts/run_m6.py --port 8501

Docker-ready (M7):
    streamlit run app.py --server.address=0.0.0.0 --server.port=8501
"""
from __future__ import annotations

import streamlit as st

from fund_quant.dashboard.pages import data_status, workbench
from fund_quant.dashboard.queries import cached_snapshot_meta
from fund_quant.dashboard.style import (
    inject_css,
    render_brand_mark,
    render_glossary_popover,
    render_snapshot_pill,
    render_stage1_footnote,
)

st.set_page_config(
    page_title="FinBase · 公募基金研究工作台",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

inject_css()

meta = cached_snapshot_meta()
snap_str = str(meta["latest_snapshot"]) if meta.get("latest_snapshot") else None

# Support optional deep-link query params (?view=status | detail | compare, ?code=510300.SH)
qp_view = str(st.query_params.get("view", "") or "").strip().lower()
if qp_view and st.session_state.get("_app_last_qp_view") != qp_view:
    st.session_state["_app_last_qp_view"] = qp_view
    if qp_view == "status":
        st.session_state["app_view"] = "数据状态"
    elif qp_view == "compare":
        st.session_state["app_view"] = "研究工作台"
        st.session_state["wb_right_mode"] = "compare"
    elif qp_view == "detail":
        st.session_state["app_view"] = "研究工作台"
        st.session_state["wb_right_mode"] = "detail"
        st.session_state["wb_layout"] = "wide_detail"

st.session_state.setdefault("app_view", "研究工作台")

# Sleek Top Studio Bar (zero bulky default sidebar!)
tb_brand, tb_nav, tb_right = st.columns([2.5, 2.2, 2.1], vertical_alignment="center")
with tb_brand:
    render_brand_mark()

with tb_nav:
    with st.container(horizontal=True, horizontal_alignment="center", vertical_alignment="center"):
        active_view = st.segmented_control(
            "主视图",
            options=["研究工作台", "数据状态"],
            required=True,
            label_visibility="collapsed",
            key="app_view",
        ) or "研究工作台"

with tb_right:
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
        render_glossary_popover()
        render_snapshot_pill(snap_str)

# Render active top-level view
if active_view == "数据状态":
    data_status.render()
else:
    workbench.render()

render_stage1_footnote(snap_str)
