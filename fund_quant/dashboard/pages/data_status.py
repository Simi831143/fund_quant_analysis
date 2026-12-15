"""Database & Pipeline Data Status view (`HANDOFF.md` §7 M6).

Matches the refined editorial design system (no sidebar, inline action bar, responsive
HTML KPI cards with zero truncation, 28 business tables, coverage, collect_task,
data_quality_issue, and fetch_log).
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from ..charts import PLOTLY_CONFIG, fig_dq_summary_bar
from ..queries import (
    TABLE_REGISTRY,
    cached_collect_task_summary,
    cached_coverage_summary,
    cached_dq_samples,
    cached_dq_summary,
    cached_log_summary,
    cached_snapshot_meta,
    cached_system_health,
    cached_table_status,
)
from ..style import (
    render_kpi_grid,
    render_notice,
    render_page_header,
    render_section_title,
)


def render() -> None:
    meta = cached_snapshot_meta()
    snap_date = meta["latest_snapshot"]

    # Header + inline refresh controls (no sidebar!)
    hc1, hc2 = st.columns([3.8, 1.8], vertical_alignment="center")
    with hc1:
        render_page_header(
            "数据状态与质量总览",
            f"全库 {len(TABLE_REGISTRY)} 张业务表行数、存储占用、最近更新时间、核心覆盖率、<code>collect_task</code> 断点续跑状态与 <code>data_quality_issue</code> 汇总。",
            badges=[
                (f"全库 {meta['db_size']}", "navy"),
                (f"最新净值日 {meta['max_nav_date']}", "green"),
                ("PostgreSQL READ ONLY", "blue"),
            ],
            subtitle_html=True,
        )
    with hc2:
        with st.container(border=True):
            exact_giant = st.checkbox(
                "大表精确 COUNT(*)",
                value=False,
                help="大表默认使用 PostgreSQL 行数估算。勾选后读取精确行数和更新时间。",
                key="ds_exact",
            )
            if st.button("刷新缓存快照", type="primary", width="stretch", key="ds_refresh"):
                st.cache_data.clear()
                st.rerun()

    health = cached_system_health()
    if health.get("degraded"):
        fb_dates_txt = ", ".join(health.get("fallback_dates") or []) or "待下次调度"
        fb_part = (
            f"AkShare 净值降级已接管（最近入库 {health.get('fallback_last_rows', 0):,d} 行 / "
            f"{health.get('fallback_last_funds', 0):,d} 只基金，覆盖日期：{fb_dates_txt}）。"
            if health.get("fallback_active")
            else "下次 22:00 每日调度将自动改用 AkShare 补齐日频净值。"
        )
        render_notice(
            f"【Tushare 降级告警】当前主源不可用（类别：{health.get('category') or 'unknown'}，"
            f"原因：{health.get('reason') or '未知'}；始于 {health.get('degraded_since') or '—'}）。"
            f"{fb_part} {health.get('remediation') or ''}",
            kind="warn",
        )

    cov = cached_coverage_summary(snap_date)
    ct_tot = cov["collect_task"]
    dq_tot = cov["dq"]
    cov_pct = cov.get("metrics_funds", 0) / max(1, cov["total_funds"]) * 100.0

    # Sleek uniform 6-card HTML KPI grid (zero truncation, equal height!)
    render_kpi_grid([
        {
            "label": "全库占用空间",
            "value": str(meta["db_size"]),
            "sub": f"{len(TABLE_REGISTRY)} 张业务表 + 索引",
            "tone": "",
        },
        {
            "label": "基金主表总数",
            "value": f"{cov['total_funds']:,d}",
            "sub": f"存续 {cov['live_funds']:,d} · 清盘 {cov['delisted_funds']:,d} · 空 {cov['null_status_funds']:,d}",
            "tone": "",
        },
        {
            "label": "M5 指标覆盖基金",
            "value": f"{cov.get('metrics_funds', 0):,d}",
            "sub": f"占主表 {cov_pct:.1f}%（非货基 {cov.get('nav_metrics_funds', 0):,d}）",
            "tone": "accent",
        },
        {
            "label": "复权隔离基金",
            "value": f"{dq_tot['adj_unreliable_funds']:,d}",
            "sub": "adj_unreliable · v2 已置空",
            "tone": "",
        },
        {
            "label": "collect_task 失败键",
            "value": f"{ct_tot['failed_keys']:,d}",
            "sub": f"成功 {ct_tot['ok_keys']:,d} / 共 {ct_tot['total_keys']:,d} 键",
            "tone": "pos" if ct_tot["failed_keys"] > 0 else "neg",
        },
        {
            "label": "未解决质量问题",
            "value": f"{dq_tot['unresolved_issues']:,d}",
            "sub": f"data_quality_issue 总计 {dq_tot['total_issues']:,d} 行",
            "tone": "",
        },
    ], cols=6, white_card=True)

    # M7 scheduler jobs & data-source health card
    with st.container(border=True):
        st_lbl = {
            "ok": "正常 (Tushare 主源)",
            "degraded": "已降级至 AkShare",
            "failed": "主备源均异常",
            "unknown": "待首次巡检",
        }.get(str(health.get("tushare_status") or "unknown"), "未知")
        render_section_title(
            "M7 定时调度与数据源状态",
            f"主源状态：{st_lbl} · 最新净值日 {health.get('latest_nav_date') or '—'} · AkShare 降级累计 {health.get('fallback_total_rows', 0):,d} 行",
        )
        j_rows = [
            {
                "任务": j["label"],
                "计划 (Asia/Shanghai)": j["schedule"],
                "最近批次": j["last_key"] or "—",
                "状态": j["last_status"],
                "最近行数": j["last_rows"],
                "最近完成": j["last_finished"] or "—",
                "历史次数 (成功/降级/失败)": f"{j['total_runs']} ({j['ok_runs']}/{j['degraded_runs']}/{j['failed_runs']})",
            }
            for j in (health.get("scheduler_jobs") or [])
        ]
        if j_rows:
            st.dataframe(pd.DataFrame(j_rows), width="stretch", hide_index=True)

    with st.container(border=True):
        t_tbl, t_cov, t_task, t_dq, t_log = st.tabs([
            f"{len(TABLE_REGISTRY)} 张业务表",
            "覆盖率统计",
            "collect_task 进度",
            "data_quality_issue",
            "fetch_log 汇总",
        ])

        # 1. All 28 tables
        with t_tbl:
            tdf = cached_table_status(exact_giant=exact_giant)
            ms_filter = st.pills(
                "按里程碑筛选", options=["M1", "M2", "M3", "M4", "M5", "M7"],
                selection_mode="multi", label_visibility="collapsed", key="ds_ms",
            ) or []
            show_t = tdf[tdf["milestone"].isin(ms_filter)] if ms_filter else tdf
            disp_t = pd.DataFrame({
                "阶段": show_t["milestone"],
                "表名": show_t["table_name"],
                "说明": show_t["description"],
                "行数": show_t["row_count"],
                "口径": show_t["count_mode"],
                "占用空间": show_t["size_pretty"],
                "空间(MB)": show_t["size_mb"],
                "最新业务日": show_t["latest_biz_date"],
                "最近更新": show_t["last_updated"],
            })
            st.dataframe(
                disp_t,
                width="stretch",
                height=580,
                row_height=36,
                hide_index=True,
                column_config={
                    "阶段": st.column_config.TextColumn(width="small"),
                    "表名": st.column_config.TextColumn(width="medium"),
                    "说明": st.column_config.TextColumn(width="medium"),
                    "行数": st.column_config.NumberColumn(format="%,d"),
                    "空间(MB)": st.column_config.NumberColumn(format="%,.1f"),
                },
            )
            st.caption("PG估算行数取自 PostgreSQL 统计。大表更新时间取对应采集记录或最新业务日计算记录。")

        # 2. Key coverage breakdown
        with t_cov:
            total_f = max(1, cov["total_funds"])
            c_rows = [
                ("M1 存续基金 (status='L')", cov["live_funds"], cov["live_funds"] / total_f * 100),
                ("M1 已清盘基金 (status='D', 保留防幸存者偏差)", cov["delisted_funds"], cov["delisted_funds"] / total_f * 100),
                ("M1 状态为空基金 (status IS NULL)", cov["null_status_funds"], cov["null_status_funds"] / total_f * 100),
                ("M1 场外基金 (market='O')", cov["otc_funds"], cov["otc_funds"] / total_f * 100),
                ("M1 场内基金 (market='E')", cov["exchange_funds"], cov["exchange_funds"] / total_f * 100),
                ("M1 含基金经理记录", cov["mgr_funds"], cov["mgr_funds"] / total_f * 100),
                ("M3 已归属 main_code 份额谱系", cov["with_main_code"], cov["with_main_code"] / total_f * 100),
                ("M3 主份额数量 (main_code = ts_code)", cov["main_share_funds"], cov["main_share_funds"] / total_f * 100),
                ("M3 AkShare 销售服务费（实时库内）", cov["fee_sales_funds"], cov["fee_sales_funds"] / total_f * 100),
                ("M3 AkShare 债券持仓覆盖基金", cov["bond_hold_funds"], cov["bond_hold_funds"] / total_f * 100),
                ("M3 AkShare 行业配置覆盖基金", cov["ind_alloc_funds"], cov["ind_alloc_funds"] / total_f * 100),
                ("M3 AkShare 资产配置覆盖基金", cov["asset_alloc_funds"], cov["asset_alloc_funds"] / total_f * 100),
                ("M5 fund_metrics 覆盖（总计）", cov.get("metrics_funds", 0), cov.get("metrics_funds", 0) / total_f * 100),
                ("M5 含综合年费率", cov.get("m5_fee_funds", 0), cov.get("m5_fee_funds", 0) / total_f * 100),
                ("M5 快照含已知销售服务费", cov.get("m5_sales_known", 0), cov.get("m5_sales_known", 0) / total_f * 100),
                ("M5 含前十大持仓占比 (≤100%, 排除TS联接)", cov.get("m5_top10_funds", 0), cov.get("m5_top10_funds", 0) / total_f * 100),
                ("M5 含在任经理任期 (已排除清盘幽灵)", cov.get("m5_mgr_funds", 0), cov.get("m5_mgr_funds", 0) / total_f * 100),
                ("M5 含合并规模 (latest_net_asset)", cov.get("m5_scale_funds", 0), cov.get("m5_scale_funds", 0) / total_f * 100),
            ]
            cdf = pd.DataFrame(c_rows, columns=["覆盖维度", "基金数", "占总基金(%)"])
            col_l, col_r = st.columns([1.45, 1.0], gap="medium")
            with col_l:
                render_section_title("核心维度覆盖率", f"分母 = {cov['total_funds']:,d} 只")
                st.dataframe(
                    cdf, width="stretch", hide_index=True, height=520,
                    column_config={
                        "基金数": st.column_config.NumberColumn(format="%,d"),
                        "占总基金(%)": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
                    },
                )
            with col_r:
                render_section_title("基金类型 × 存续状态分布")
                ftdf = cov["fund_type_df"].rename(columns={
                    "fund_type": "类型", "live": "存续(L)", "delisted": "已清盘(D)", "unknown": "空状态", "total": "合计",
                })
                st.dataframe(ftdf, width="stretch", hide_index=True)
                render_notice(
                    f"M4 index_daily 共收录 {cov['index_cnt']} 只参考指数（A股宽基 / 中债财富 / 恒生 / 恒生科技 / 标普500 / 纳斯达克100 等）。",
                    kind="info",
                )

        # 3. collect_task progress & failed details
        with t_task:
            ct_sum, ct_fail = cached_collect_task_summary()
            if not ct_sum.empty:
                ct_disp = pd.DataFrame({
                    "任务名 (task)": ct_sum["task"],
                    "总键数": ct_sum["total"],
                    "成功 (ok)": ct_sum["ok"],
                    "失败": ct_sum["failed"],
                    "其他": ct_sum["other"],
                    "成功率(%)": (ct_sum["ok"] / ct_sum["total"].clip(lower=1)) * 100.0,
                    "累计写入行": ct_sum["total_rows"],
                    "最近完成": ct_sum["last_finished"].map(lambda x: x.strftime("%Y-%m-%d %H:%M") if pd.notna(x) else "—"),
                })
                st.dataframe(
                    ct_disp, width="stretch", height=420, hide_index=True,
                    column_config={
                        "任务名 (task)": st.column_config.TextColumn(width="medium"),
                        "总键数": st.column_config.NumberColumn(format="%,d"),
                        "成功 (ok)": st.column_config.NumberColumn(format="%,d"),
                        "失败": st.column_config.NumberColumn(format="%,d"),
                        "累计写入行": st.column_config.NumberColumn(format="%,d"),
                        "成功率(%)": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
                    },
                )
            render_section_title("失败键明细", f"共 {ct_tot['failed_keys']:,d} 条，展示最新 200 条")
            if not ct_fail.empty:
                st.dataframe(ct_fail, width="stretch", hide_index=True, height=250)
            else:
                render_notice("collect_task 当前 0 失败键。", kind="info")

        # 4. data_quality_issue summary & filterable drill-down
        with t_dq:
            dq_sum = cached_dq_summary()
            if not dq_sum.empty:
                render_section_title("高频质量规则分布（Top 16）")
                st.plotly_chart(fig_dq_summary_bar(dq_sum, top_n=16), width="stretch", config=PLOTLY_CONFIG)
                st.dataframe(
                    dq_sum.rename(columns={
                        "table_name": "表名", "rule": "规则", "resolved": "已解决",
                        "issue_count": "问题行数", "fund_count": "涉及基金",
                        "min_date": "最早日期", "max_date": "最晚日期", "last_detected": "最近检测",
                    }),
                    width="stretch", hide_index=True, height=320,
                    column_config={
                        "问题行数": st.column_config.NumberColumn(format="%,d"),
                        "涉及基金": st.column_config.NumberColumn(format="%,d"),
                    },
                )
                render_section_title("问题明细抽查", "最多展示 200 条")
                fc1, fc2, fc3 = st.columns([1.4, 1.8, 1.0], vertical_alignment="bottom")
                tbl_opts = ["全部"] + sorted(dq_sum["table_name"].unique().tolist())
                with fc1:
                    sel_tbl = st.selectbox("表名", options=tbl_opts, key="ds_dq_tbl")
                sub_rules = dq_sum if sel_tbl == "全部" else dq_sum[dq_sum["table_name"] == sel_tbl]
                rule_opts = ["全部"] + sorted(sub_rules["rule"].unique().tolist())
                with fc2:
                    if st.session_state.get("ds_dq_rule") not in rule_opts:
                        st.session_state["ds_dq_rule"] = "全部"
                    sel_rule = st.selectbox("规则", options=rule_opts, key="ds_dq_rule")
                with fc3:
                    only_unres = st.checkbox("仅看未解决", value=True, key="ds_dq_unres")
                samp = cached_dq_samples(sel_tbl, sel_rule, only_unres)
                st.dataframe(samp, width="stretch", hide_index=True, height=260)

        # 5. fetch_log API call summary
        with t_log:
            ldf = cached_log_summary()
            if not ldf.empty:
                ldisp = pd.DataFrame({
                    "来源": ldf["source"],
                    "接口 (api)": ldf["api"],
                    "总调用": ldf["calls"],
                    "成功": ldf["ok_calls"],
                    "失败": ldf["fail_calls"],
                    "成功率(%)": (ldf["ok_calls"] / ldf["calls"].clip(lower=1)) * 100.0,
                    "累计返回行": ldf["total_rows"],
                    "平均耗时(ms)": ldf["avg_ms"],
                    "最近调用": ldf["last_fetched"].map(lambda x: x.strftime("%Y-%m-%d %H:%M") if pd.notna(x) else "—"),
                })
                st.dataframe(
                    ldisp, width="stretch", height=460, hide_index=True,
                    column_config={
                        "接口 (api)": st.column_config.TextColumn(width="medium"),
                        "总调用": st.column_config.NumberColumn(format="%,d"),
                        "成功": st.column_config.NumberColumn(format="%,d"),
                        "失败": st.column_config.NumberColumn(format="%,d"),
                        "累计返回行": st.column_config.NumberColumn(format="%,d"),
                        "平均耗时(ms)": st.column_config.NumberColumn(format="%,d"),
                        "成功率(%)": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
                    },
                )
                st.caption("已接入 M7 Tushare 降级 AkShare 实时告警横幅与调度任务健康面板。")
