"""Streamlit `@st.cache_data` wrappers over `fund_quant.dashboard.repo`.

Isolating Streamlit caching here keeps `fund_quant.dashboard.repo` and `fund_quant.web`
completely decoupled from Streamlit.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from .repo import (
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
    fetch_fund_picker_options,
    fetch_fund_profile,
    fetch_fund_yearly_returns,
    fetch_group_scale_series,
    fetch_index_catalog,
    fetch_index_series,
    fetch_industry_allocation,
    fetch_latest_bond_holdings,
    fetch_log_summary,
    fetch_money_yield_series,
    fetch_screener_page,
    fetch_snapshot_meta,
    fetch_stock_holding_periods,
    fetch_system_health,
    fetch_table_status,
    fetch_top10_stock_holding,
)


@st.cache_data(ttl=600, show_spinner=False)
def cached_snapshot_meta() -> dict:
    return fetch_snapshot_meta()


@st.cache_data(ttl=1800, show_spinner=False)
def cached_index_catalog() -> pd.DataFrame:
    return fetch_index_catalog()


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_picker_options(include_delisted: bool = True) -> pd.DataFrame:
    return fetch_fund_picker_options(include_delisted=include_delisted)


@st.cache_data(ttl=300, show_spinner="正在筛选基金…")
def cached_screener_page(**kwargs) -> tuple[pd.DataFrame, int]:
    return fetch_screener_page(**kwargs)


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_profile(ts_code: str) -> dict | None:
    return fetch_fund_profile(ts_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_metrics_all_windows(ts_code: str, snapshot_date: date) -> pd.DataFrame:
    return fetch_fund_metrics_all_windows(ts_code, snapshot_date)


@st.cache_data(ttl=600, show_spinner="加载净值序列…")
def cached_fund_nav_series(ts_code: str) -> pd.DataFrame:
    return fetch_fund_nav_series(ts_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_money_yield_series(ts_code: str) -> pd.DataFrame:
    return fetch_money_yield_series(ts_code)


@st.cache_data(ttl=1800, show_spinner=False)
def cached_index_series(ts_code: str) -> pd.DataFrame:
    return fetch_index_series(ts_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_yearly_returns(ts_codes: tuple[str, ...]) -> pd.DataFrame:
    return fetch_fund_yearly_returns(ts_codes)


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_events(ts_code: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    return fetch_fund_events(ts_code)


@st.cache_data(ttl=300, show_spinner=False)
def cached_asset_allocation(ts_code: str, main_code: str | None) -> tuple[pd.DataFrame, str]:
    return fetch_asset_allocation(ts_code, main_code=main_code)


@st.cache_data(ttl=300, show_spinner=False)
def cached_industry_allocation(ts_code: str, main_code: str | None) -> tuple[pd.DataFrame, str]:
    return fetch_industry_allocation(ts_code, main_code=main_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_stock_holding_periods(ts_code: str) -> pd.DataFrame:
    return fetch_stock_holding_periods(ts_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_top10_stock_holding(
    ts_code: str, report_date: date, source: str, ann_date: date | None, main_code: str | None,
) -> tuple[pd.DataFrame, float | None]:
    return fetch_top10_stock_holding(ts_code, report_date, source, ann_date, main_code=main_code)


@st.cache_data(ttl=300, show_spinner=False)
def cached_latest_bond_holdings(ts_code: str, main_code: str | None) -> tuple[pd.DataFrame, str]:
    return fetch_latest_bond_holdings(ts_code, main_code=main_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_group_scale_series(ts_code: str, main_code: str | None) -> pd.DataFrame:
    return fetch_group_scale_series(ts_code, main_code=main_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_fund_managers(ts_code: str) -> pd.DataFrame:
    return fetch_fund_managers(ts_code)


@st.cache_data(ttl=300, show_spinner=False)
def cached_fund_fees(ts_code: str) -> pd.DataFrame:
    return fetch_fund_fees(ts_code)


@st.cache_data(ttl=300, show_spinner=False)
def cached_fund_dq_issues(ts_code: str) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    return fetch_fund_dq_issues(ts_code)


@st.cache_data(ttl=600, show_spinner=False)
def cached_etf_premium_series(ts_code: str) -> pd.DataFrame:
    return fetch_etf_premium_series(ts_code)


@st.cache_data(ttl=300, show_spinner="加载对比数据…")
def cached_compare_bundle(
    ts_codes: tuple[str, ...], snapshot_date: date, window: str, nav_type: str,
) -> dict:
    return fetch_compare_bundle(ts_codes, snapshot_date, window, nav_type=nav_type)


@st.cache_data(ttl=120, show_spinner="加载全库表状态…")
def cached_table_status(exact_giant: bool = False) -> pd.DataFrame:
    return fetch_table_status(exact_giant=exact_giant)


@st.cache_data(ttl=120, show_spinner=False)
def cached_coverage_summary(snapshot_date: date | None) -> dict:
    return fetch_coverage_summary(snapshot_date)


@st.cache_data(ttl=60, show_spinner=False)
def cached_collect_task_summary() -> tuple[pd.DataFrame, pd.DataFrame]:
    return fetch_collect_task_summary()


@st.cache_data(ttl=300, show_spinner=False)
def cached_dq_summary() -> pd.DataFrame:
    return fetch_dq_summary()


@st.cache_data(ttl=180, show_spinner=False)
def cached_dq_samples(table_name: str, rule: str, only_unresolved: bool) -> pd.DataFrame:
    return fetch_dq_samples(table_name=table_name, rule=rule, only_unresolved=only_unresolved)


@st.cache_data(ttl=60, show_spinner=False)
def cached_log_summary() -> pd.DataFrame:
    return fetch_log_summary()


@st.cache_data(ttl=60, show_spinner=False)
def cached_system_health() -> dict:
    return fetch_system_health()
