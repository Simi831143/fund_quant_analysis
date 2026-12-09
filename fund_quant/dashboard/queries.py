"""Strictly read-only PostgreSQL query layer for the M6 Streamlit dashboard.

Every connection enforces `default_transaction_read_only=on` at the PostgreSQL server level.
Zero data-collection clients (`tushare`, `akshare`, `fund_quant.collect`, `fund_quant.sources`)
are imported anywhere in `fund_quant.dashboard`.

Design:
- All database logic lives in plain `fetch_*` functions (callable headlessly in scripts/tests).
- Streamlit pages call the `@st.cache_data` wrappers (`cached_*`) to avoid redundant DB round-trips.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Sequence

import pandas as pd
import streamlit as st
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from ..calc.metrics import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION, resolve_merged_net_asset
from ..db import db_url
from .transforms import (
    ACTIVE_AGE_DAYS_SQL,
    MAX_COMPARE_FUNDS,
    build_screener_where_sql,
    clamp_compare_codes,
    resolve_sort_sql,
)

# Tables with >= 1M estimated rows automatically use fast PG stats unless exact_giant=True
DYNAMIC_GIANT_ROW_THRESHOLD = 1_000_000

# Metadata for all 28 M1-M5 business tables shown on the Data Status page
# (table_name, milestone, cn_desc, date_col_indexed, ts_col_small, is_giant, fetch_log_apis)
TABLE_REGISTRY: tuple[tuple[str, str, str, str | None, str | None, bool, tuple[str, ...]], ...] = (
    ("trade_calendar", "M1", "上交所/深交所交易日历", "cal_date", None, False, ("trade_cal",)),
    ("fund_company", "M1", "公募基金管理人", "setup_date", "fetched_at", False, ("fund_company",)),
    ("fund", "M1", "基金主表（含 main_code）", "found_date", "fetched_at", False, ("fund_basic",)),
    ("fund_manager", "M1", "基金经理任职（含 person_key）", "begin_date", "fetched_at", False, ("fund_manager",)),
    ("fetch_log", "M1", "接口原始采集审计日志", "fetched_at", "fetched_at", False, ()),
    ("collect_task", "M2", "断点续跑任务进度表", "finished_at", "finished_at", False, ()),
    ("fund_nav", "M2", "原始每日净值（Tushare）", "nav_date", None, True, ("fund_nav",)),
    ("fund_dividend", "M2", "基金分红进度表", "ex_date", "fetched_at", False, ("fund_div",)),
    ("fund_split", "M2", "基金份额拆分/折算", "split_date", "fetched_at", False, ("fund_open_fund_info_em", "fund_cf_em")),
    ("fund_nav_adj", "M2", "派生复权净值（v2）", "nav_date", None, True, ()),
    ("data_quality_issue", "M2", "数据质量校验问题表", "date", "detected_at", False, ()),
    ("fund_share_scale", "M3", "基金份额与资产净值（PIT）", "end_date", None, True, ("fund_share", "fund_scale_change_em")),
    ("fund_stock_holding", "M3", "股票持仓明细（PIT）", "end_date", None, True, ("fund_portfolio", "fund_portfolio_hold_em")),
    ("fund_bond_holding", "M3", "债券持仓明细（PIT）", "end_date", "fetched_at", False, ("fund_portfolio_bond_hold_em",)),
    ("fund_industry_allocation", "M3", "行业配置（PIT）", "end_date", "fetched_at", False, ("fund_portfolio_industry_allocation_em", "fund_industry_allocation_cninfo")),
    ("fund_asset_allocation", "M3", "资产配置（PIT）", "end_date", "fetched_at", False, ("fund_individual_detail_hold_xq", "fund_asset_allocation_cninfo")),
    ("fund_holder_structure", "M3", "持有人结构（市场汇总）", "end_date", "fetched_at", False, ("fund_hold_structure_em",)),
    ("fund_fee_schedule", "M3", "阶梯费率与运作费", None, "fetched_at", False, ("fund_fee_em", "fund_overview_em")),
    ("fund_history", "M3", "基金主表缓慢变化维（SCD2）", "valid_from", "recorded_at", False, ()),
    ("fund_meta_supplement", "M3", "空状态基金元数据补充", "found_date", "fetched_at", False, ("fund_individual_basic_info_xq",)),
    ("fund_code_lineage", "M3", "基金代码变更/转型谱系", "effective_date", "created_at", False, ()),
    ("index_basic", "M4", "参考指数基础信息", "list_date", "fetched_at", False, ("index_basic",)),
    ("index_daily", "M4", "参考指数日线行情（32只）", "trade_date", "fetched_at", False, ("index_daily", "index_global", "index_us_daily_sina", "bond_new_composite_index_cbond")),
    ("risk_free_rate", "M4", "无风险利率与国债收益率曲线", "rate_date", "fetched_at", False, ("shibor", "shibor_lpr", "bond_zh_us_yield_em")),
    ("etf_daily", "M4", "场内基金日线与复权因子", "trade_date", None, True, ("fund_daily", "fund_adj")),
    ("etf_premium_discount", "M4", "派生场内折溢价率（v1）", "trade_date", None, True, ()),
    ("fund_metrics", "M5", "派生滚动窗口指标（v1）", "end_date", "calculated_at", False, ()),
    ("fund_yearly_return", "M5", "派生逐年收益与排名（v1）", "end_date", "calculated_at", False, ()),
)


@lru_cache(maxsize=1)
def get_readonly_engine() -> Engine:
    """Return a PostgreSQL engine with server-enforced `default_transaction_read_only=on`."""
    return create_engine(
        db_url(),
        pool_size=6,
        max_overflow=4,
        pool_pre_ping=True,
        future=True,
        connect_args={"options": "-c default_transaction_read_only=on"},
    )


def _df(eng: Engine, sql: str, params: dict | None = None) -> pd.DataFrame:
    with eng.connect() as conn:
        res = conn.execute(text(sql), params or {})
        rows = res.fetchall()
        cols = list(res.keys())
    return pd.DataFrame(rows, columns=cols)


# ---------------------------------------------------------------------
# Shared metadata queries
# ---------------------------------------------------------------------


def fetch_snapshot_meta(eng: Engine | None = None) -> dict:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        snap_dates = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT end_date FROM fund_metrics
                WHERE calc_version = :v ORDER BY end_date DESC
            """), {"v": DEFAULT_CALC_VERSION}).fetchall()
        ]
        fund_types = [
            r[0] for r in c.execute(text("""
                SELECT fund_type FROM fund
                WHERE fund_type IS NOT NULL
                GROUP BY fund_type ORDER BY count(*) DESC
            """)).fetchall()
        ]
        max_nav_date = c.execute(text("SELECT max(nav_date) FROM fund_nav")).scalar()
        db_size = c.execute(text("SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar()
    return {
        "snapshot_dates": snap_dates,
        "latest_snapshot": snap_dates[0] if snap_dates else None,
        "fund_types": fund_types,
        "max_nav_date": max_nav_date,
        "db_size": db_size,
        "calc_version": DEFAULT_CALC_VERSION,
    }


def fetch_index_catalog(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT d.ts_code,
               COALESCE(b.name, d.ts_code) AS name,
               b.market,
               count(*)::int AS obs_count,
               min(d.trade_date) AS min_date,
               max(d.trade_date) AS max_date
        FROM index_daily d
        LEFT JOIN index_basic b ON b.ts_code = d.ts_code
        GROUP BY d.ts_code, b.name, b.market
        ORDER BY d.ts_code
    """)


def fetch_fund_picker_options(
    eng: Engine | None = None,
    *,
    include_delisted: bool = True,
) -> pd.DataFrame:
    """Compact fund catalog `(ts_code, name, fund_type, status, market)` for fast search/select widgets."""
    e = eng or get_readonly_engine()
    where = "" if include_delisted else "WHERE status = 'L'"
    return _df(e, f"""
        SELECT ts_code,
               COALESCE(name, ts_code) AS name,
               COALESCE(fund_type, '未知') AS fund_type,
               COALESCE(status, 'UNKNOWN') AS status,
               COALESCE(market, '') AS market,
               main_code
        FROM fund
        {where}
        ORDER BY CASE WHEN status = 'L' THEN 0 WHEN status = 'D' THEN 1 ELSE 2 END, ts_code
    """)


# ---------------------------------------------------------------------
# Page 1: Screener
# ---------------------------------------------------------------------


def fetch_screener_page(
    *,
    snapshot_date: date,
    window: str = "1y",
    calc_version: str = DEFAULT_CALC_VERSION,
    search: str = "",
    ts_codes: Sequence[str] = (),
    fund_types: Sequence[str] = (),
    markets: Sequence[str] = (),
    include_delisted: bool = False,
    include_unknown_status: bool = False,
    main_share_only: bool = False,
    only_complete: bool = False,
    exclude_unreliable: bool = False,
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
    sort_by: str = "latest_net_asset",
    ascending: bool = False,
    limit: int = 100,
    offset: int = 0,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, int]:
    e = eng or get_readonly_engine()
    where_sql, params = build_screener_where_sql(
        search=search,
        fund_types=fund_types,
        markets=markets,
        include_delisted=include_delisted,
        include_unknown_status=include_unknown_status,
        main_share_only=main_share_only,
        only_complete=only_complete,
        min_scale_yi=min_scale_yi,
        max_scale_yi=max_scale_yi,
        min_age_years=min_age_years,
        max_age_years=max_age_years,
        min_return_pct=min_return_pct,
        max_return_pct=max_return_pct,
        min_ann_return_pct=min_ann_return_pct,
        max_drawdown_pct=max_drawdown_pct,
        min_sharpe=min_sharpe,
        max_fee_pct=max_fee_pct,
        min_mgr_tenure=min_mgr_tenure,
        max_peer_pct=max_peer_pct,
        snapshot_date=snapshot_date,
    )
    if exclude_unreliable:
        where_sql = f"({where_sql}) AND NOT EXISTS (SELECT 1 FROM data_quality_issue q WHERE q.ts_code = f.ts_code AND q.rule = 'adj_unreliable')"
    if ts_codes:
        where_sql = f"({where_sql}) AND f.ts_code = ANY(:ts_codes)"

    order_sql = resolve_sort_sql(sort_by, ascending=ascending)
    base_params = {
        **params,
        "ed": snapshot_date,
        "snap_d": snapshot_date,
        "win": window,
        "ver": calc_version,
    }
    if ts_codes:
        base_params["ts_codes"] = list(ts_codes)[:200]
    count_sql = f"""
        SELECT count(*)::bigint
        FROM fund f
        LEFT JOIN fund_metrics m
          ON m.ts_code = f.ts_code
         AND m.end_date = :ed
         AND m."window" = :win
         AND m.calc_version = :ver
        WHERE {where_sql}
    """
    data_sql = f"""
        SELECT f.ts_code,
               f.name,
               f.fund_type,
               f.invest_type,
               f.market,
               f.status,
               f.management,
               f.found_date,
               f.main_code,
               CASE WHEN f.found_date IS NOT NULL
                    THEN round(({ACTIVE_AGE_DAYS_SQL})::numeric / 365.25, 2)::float8
               END AS age_years,
               m.is_money_fund,
               m.is_complete,
               m.is_stale,
               m.as_of_nav_date,
               m.latest_net_asset::float8 AS latest_net_asset,
               m.latest_scale_date,
               m.total_return::float8 AS total_return,
               m.ann_return::float8 AS ann_return,
               m.volatility::float8 AS volatility,
               m.downside_vol::float8 AS downside_vol,
               m.max_drawdown::float8 AS max_drawdown,
               m.current_drawdown::float8 AS current_drawdown,
               m.sharpe::float8 AS sharpe,
               m.sortino::float8 AS sortino,
               m.calmar::float8 AS calmar,
               m.benchmark_code,
               m.beta::float8 AS beta,
               m.alpha::float8 AS alpha,
               m.tracking_error::float8 AS tracking_error,
               m.info_ratio::float8 AS info_ratio,
               m.monthly_win_rate::float8 AS monthly_win_rate,
               m.money_7d_yield_mean::float8 AS money_7d_yield_mean,
               m.money_7d_yield_latest::float8 AS money_7d_yield_latest,
               m.peer_rank,
               m.peer_count,
               m.peer_percentile::float8 AS peer_percentile,
               m.total_fee_rate_pct::float8 AS total_fee_rate_pct,
               m.sales_fee_known,
               m.top10_holding_ratio::float8 AS top10_holding_ratio,
               m.mgr_tenure_years::float8 AS mgr_tenure_years,
               m.scale_change_qoq::float8 AS scale_change_qoq,
               m.scale_change_yoy::float8 AS scale_change_yoy
        FROM fund f
        LEFT JOIN fund_metrics m
          ON m.ts_code = f.ts_code
         AND m.end_date = :ed
         AND m."window" = :win
         AND m.calc_version = :ver
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT :lim OFFSET :off
    """
    with e.connect() as c:
        total = int(c.execute(text(count_sql), base_params).scalar() or 0)
        res = c.execute(text(data_sql), {**base_params, "lim": int(limit), "off": int(offset)})
        df = pd.DataFrame(res.fetchall(), columns=list(res.keys()))
    return df, total


# ---------------------------------------------------------------------
# Page 2: Fund Detail
# ---------------------------------------------------------------------


def fetch_fund_profile(ts_code: str, eng: Engine | None = None) -> dict | None:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        row = c.execute(text("""
            SELECT f.ts_code, f.name, f.management, f.custodian, f.fund_type, f.invest_type,
                   f.type, f.market, f.status, f.found_date, f.due_date, f.list_date, f.delist_date,
                   f.m_fee::float8 AS m_fee, f.c_fee::float8 AS c_fee, f.benchmark,
                   f.main_code, f.main_code_rule,
                   EXISTS (
                       SELECT 1 FROM data_quality_issue q
                       WHERE q.ts_code = f.ts_code AND q.rule = 'adj_unreliable'
                   ) AS is_adj_unreliable
            FROM fund f
            WHERE f.ts_code = :tc
        """), {"tc": ts_code}).mappings().first()
        if not row:
            return None
        info = dict(row)
        mc = info.get("main_code")
        if mc:
            sibs = c.execute(text("""
                SELECT ts_code, name, status, market, found_date
                FROM fund WHERE main_code = :mc ORDER BY ts_code
            """), {"mc": mc}).mappings().all()
            info["siblings"] = [dict(s) for s in sibs]
        else:
            info["siblings"] = []
    return info


def fetch_fund_metrics_all_windows(
    ts_code: str,
    snapshot_date: date,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT "window", is_money_fund, is_complete, is_stale,
               start_date, as_of_nav_date, cal_days, obs_days,
               total_return::float8 AS total_return,
               ann_return::float8 AS ann_return,
               volatility::float8 AS volatility,
               downside_vol::float8 AS downside_vol,
               max_drawdown::float8 AS max_drawdown,
               mdd_peak_date, mdd_trough_date, mdd_recovery_date,
               current_drawdown::float8 AS current_drawdown,
               rf_ann_mean::float8 AS rf_ann_mean,
               sharpe::float8 AS sharpe,
               sortino::float8 AS sortino,
               calmar::float8 AS calmar,
               benchmark_code, benchmark_name, bmk_obs_days,
               bmk_return::float8 AS bmk_return,
               beta::float8 AS beta,
               alpha::float8 AS alpha,
               tracking_error::float8 AS tracking_error,
               info_ratio::float8 AS info_ratio,
               monthly_win_rate::float8 AS monthly_win_rate,
               monthly_win_months,
               money_7d_yield_mean::float8 AS money_7d_yield_mean,
               money_7d_yield_latest::float8 AS money_7d_yield_latest,
               peer_group, peer_rank, peer_count,
               peer_percentile::float8 AS peer_percentile,
               mgmt_fee_pct::float8 AS mgmt_fee_pct,
               cust_fee_pct::float8 AS cust_fee_pct,
               sales_fee_pct::float8 AS sales_fee_pct,
               total_fee_rate_pct::float8 AS total_fee_rate_pct,
               sales_fee_known,
               top10_holding_ratio::float8 AS top10_holding_ratio,
               top10_report_date,
               mgr_tenure_years::float8 AS mgr_tenure_years,
               mgr_count, mgr_has_null_begin,
               latest_net_asset::float8 AS latest_net_asset,
               latest_scale_date,
               scale_change_qoq::float8 AS scale_change_qoq,
               scale_change_yoy::float8 AS scale_change_yoy,
               calc_params
        FROM fund_metrics
        WHERE ts_code = :tc AND end_date = :ed AND calc_version = :ver
        ORDER BY array_position(
            ARRAY['1w','1m','3m','6m','ytd','1y','2y','3y','5y','inception'], "window"
        )
    """, {"tc": ts_code, "ed": snapshot_date, "ver": calc_version})


def fetch_fund_nav_series(
    ts_code: str,
    *,
    nav_adj_version: str = DEFAULT_NAV_ADJ_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT n.nav_date,
               n.unit_nav::float8 AS unit_nav,
               n.accum_nav::float8 AS accum_nav,
               n.adj_nav_src::float8 AS adj_nav_src,
               a.adj_nav::float8 AS adj_nav
        FROM fund_nav n
        LEFT JOIN fund_nav_adj a
          ON a.ts_code = n.ts_code
         AND a.nav_date = n.nav_date
         AND a.calc_version = :nver
        WHERE n.ts_code = :tc
        ORDER BY n.nav_date
    """, {"tc": ts_code, "nver": nav_adj_version})


def fetch_index_series(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT trade_date AS nav_date, close::float8 AS close
        FROM index_daily
        WHERE ts_code = :tc AND close IS NOT NULL AND close > 0
        ORDER BY trade_date
    """, {"tc": ts_code})


def fetch_fund_yearly_returns(
    ts_codes: Sequence[str],
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    codes = list(ts_codes)
    if not codes:
        return pd.DataFrame()
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT ts_code, year, is_money_fund, is_full_year,
               start_date, end_date, cal_days, obs_days,
               total_return::float8 AS total_return,
               volatility::float8 AS volatility,
               max_drawdown::float8 AS max_drawdown,
               money_7d_yield_mean::float8 AS money_7d_yield_mean,
               peer_group, peer_rank, peer_count,
               peer_percentile::float8 AS peer_percentile
        FROM fund_yearly_return
        WHERE ts_code = ANY(:codes) AND calc_version = :ver
        ORDER BY year, ts_code
    """, {"codes": codes, "ver": calc_version})


def fetch_fund_events(ts_code: str, eng: Engine | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    e = eng or get_readonly_engine()
    divs = _df(e, """
        SELECT ex_date, ann_date, record_date, pay_date, div_proc,
               div_cash::float8 AS div_cash, base_date, source
        FROM fund_dividend
        WHERE ts_code = :tc
        ORDER BY COALESCE(ex_date, ann_date) DESC
    """, {"tc": ts_code})
    splits = _df(e, """
        SELECT split_date, split_type, split_ratio::float8 AS split_ratio, raw_ratio, source
        FROM fund_split
        WHERE ts_code = :tc
        ORDER BY split_date DESC
    """, {"tc": ts_code})
    return divs, splits


def fetch_asset_allocation(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
    """Fetch asset allocation; falls back to `main_code` if sub-share has no direct rows."""
    e = eng or get_readonly_engine()
    sql = """
        SELECT end_date, ann_date, ann_date_est, ann_date_is_est,
               asset_type, ratio::float8 AS ratio, mkv::float8 AS mkv, mkv_unit, source
        FROM fund_asset_allocation
        WHERE ts_code = :tc
        ORDER BY end_date, asset_type
    """
    df = _df(e, sql, {"tc": ts_code})
    if df.empty and main_code and main_code != ts_code:
        df = _df(e, sql, {"tc": main_code})
        if not df.empty:
            return df, main_code
    return df, ts_code


def fetch_industry_allocation(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
    """Fetch industry allocation; falls back to `main_code` if sub-share has no direct rows."""
    e = eng or get_readonly_engine()
    sql = """
        SELECT end_date, ann_date, ann_date_est, ann_date_is_est,
               industry, nav_ratio::float8 AS nav_ratio, mkv::float8 AS mkv, mkv_unit, rank, source
        FROM fund_industry_allocation
        WHERE ts_code = :tc
        ORDER BY end_date, rank NULLS LAST, nav_ratio DESC NULLS LAST
    """
    df = _df(e, sql, {"tc": ts_code})
    if df.empty and main_code and main_code != ts_code:
        df = _df(e, sql, {"tc": main_code})
        if not df.empty:
            return df, main_code
    return df, ts_code


def fetch_stock_holding_periods(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT end_date, ann_date, max(ann_date_est) AS ann_date_est, source, count(*)::int AS cnt
        FROM fund_stock_holding
        WHERE ts_code = :tc AND is_top10 = true
        GROUP BY end_date, ann_date, source
        ORDER BY end_date DESC, (CASE WHEN source = 'tushare' THEN 1 ELSE 0 END) DESC, ann_date DESC NULLS LAST
        LIMIT 40
    """, {"tc": ts_code})


def fetch_top10_stock_holding(
    ts_code: str,
    report_date: date,
    source: str,
    ann_date: date | None,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, float | None]:
    """Fetch top-10 stock holdings for one report + unified whole-fund `merged_net_asset` at `report_date`."""
    e = eng or get_readonly_engine()
    if ann_date is None:
        df = _df(e, """
            SELECT rank, symbol, stock_name, mkv::float8 AS mkv, mkv_unit,
                   amount::float8 AS amount, amount_unit,
                   stk_mkv_ratio::float8 AS stk_mkv_ratio, source, ann_date, ann_date_est
            FROM fund_stock_holding
            WHERE ts_code = :tc AND end_date = :rd AND source = :src AND ann_date IS NULL AND is_top10 = true
            ORDER BY rank NULLS LAST, mkv DESC NULLS LAST
        """, {"tc": ts_code, "rd": report_date, "src": source})
    else:
        df = _df(e, """
            SELECT rank, symbol, stock_name, mkv::float8 AS mkv, mkv_unit,
                   amount::float8 AS amount, amount_unit,
                   stk_mkv_ratio::float8 AS stk_mkv_ratio, source, ann_date, ann_date_est
            FROM fund_stock_holding
            WHERE ts_code = :tc AND end_date = :rd AND source = :src AND ann_date = :ad AND is_top10 = true
            ORDER BY rank NULLS LAST, mkv DESC NULLS LAST
        """, {"tc": ts_code, "rd": report_date, "src": source, "ad": ann_date})

    # Enrich missing stock_name from same-fund akshare rows if available (indexed lookup <1ms)
    if not df.empty and df["stock_name"].isna().any() and source == "tushare":
        ak_names = _df(e, """
            SELECT DISTINCT ON (symbol) symbol, stock_name
            FROM fund_stock_holding
            WHERE ts_code = :tc AND source = 'akshare' AND stock_name IS NOT NULL
            ORDER BY symbol, end_date DESC
        """, {"tc": main_code or ts_code})
        if not ak_names.empty:
            nmap = {str(s).split(".")[0]: str(n) for s, n in zip(ak_names["symbol"], ak_names["stock_name"])}
            df["stock_name"] = [
                nm if pd.notna(nm) and str(nm).strip() else nmap.get(str(sym).split(".")[0])
                for sym, nm in zip(df["symbol"], df["stock_name"])
            ]

    # Compute whole-fund merged_net_asset at report_date across all sibling shares
    gk = main_code or ts_code
    with e.connect() as c:
        if main_code:
            vals = [
                float(r[0]) for r in c.execute(text("""
                    SELECT s.net_asset::float8
                    FROM fund_share_scale s
                    JOIN fund f ON f.ts_code = s.ts_code
                    WHERE f.main_code = :mc AND s.end_date = :rd
                      AND s.source = 'tushare' AND s.net_asset IS NOT NULL AND s.net_asset > 0
                """), {"mc": gk, "rd": report_date}).fetchall()
            ]
        else:
            vals = [
                float(r[0]) for r in c.execute(text("""
                    SELECT net_asset::float8 FROM fund_share_scale
                    WHERE ts_code = :tc AND end_date = :rd
                      AND source = 'tushare' AND net_asset IS NOT NULL AND net_asset > 0
                """), {"tc": ts_code, "rd": report_date}).fetchall()
            ]
    return df, resolve_merged_net_asset(vals)


def fetch_latest_bond_holdings(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
    e = eng or get_readonly_engine()
    sql = """
        WITH latest AS (
            SELECT end_date, source, ann_date
            FROM fund_bond_holding
            WHERE ts_code = :tc
            ORDER BY end_date DESC, ann_date DESC NULLS LAST
            LIMIT 1
        )
        SELECT b.end_date, b.ann_date, b.ann_date_est, b.rank, b.bond_code, b.bond_name,
               b.nav_ratio::float8 AS nav_ratio, b.mkv::float8 AS mkv, b.mkv_unit, b.source
        FROM fund_bond_holding b
        JOIN latest l
          ON b.end_date = l.end_date AND b.source = l.source
         AND (b.ann_date IS NOT DISTINCT FROM l.ann_date)
        WHERE b.ts_code = :tc
        ORDER BY b.rank NULLS LAST, b.nav_ratio DESC NULLS LAST
        LIMIT 20
    """
    df = _df(e, sql, {"tc": ts_code})
    if df.empty and main_code and main_code != ts_code:
        df = _df(e, sql, {"tc": main_code})
        if not df.empty:
            return df, main_code
    return df, ts_code


def fetch_group_scale_series(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> pd.DataFrame:
    """Fetch `fund_share_scale` (source='tushare') for the fund and all its `main_code` siblings."""
    e = eng or get_readonly_engine()
    if main_code:
        return _df(e, """
            SELECT s.ts_code, s.end_date, s.ann_date, s.ann_date_est,
                   s.fd_share::float8 AS fd_share, s.share_unit,
                   s.net_asset::float8 AS net_asset, s.asset_unit
            FROM fund_share_scale s
            JOIN fund f ON f.ts_code = s.ts_code
            WHERE f.main_code = :mc AND s.source = 'tushare'
            ORDER BY s.end_date, s.ts_code
        """, {"mc": main_code})
    return _df(e, """
        SELECT ts_code, end_date, ann_date, ann_date_est,
               fd_share::float8 AS fd_share, share_unit,
               net_asset::float8 AS net_asset, asset_unit
        FROM fund_share_scale
        WHERE ts_code = :tc AND source = 'tushare'
        ORDER BY end_date
    """, {"tc": ts_code})


def fetch_fund_managers(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT name, person_key, person_key_inferred, gender, birth_year, edu,
               begin_date, end_date, ann_date, resume
        FROM fund_manager
        WHERE ts_code = :tc
        ORDER BY (CASE WHEN end_date IS NULL THEN 0 ELSE 1 END), begin_date DESC NULLS LAST, name
    """, {"tc": ts_code})


def fetch_fund_fees(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT fee_type, cond_raw, cond_min::float8 AS cond_min, cond_max::float8 AS cond_max,
               cond_unit, rate::float8 AS rate, fixed_fee::float8 AS fixed_fee,
               raw_rate, source, fetched_at
        FROM fund_fee_schedule
        WHERE ts_code = :tc
        ORDER BY array_position(
            ARRAY['管理费','托管费','销售服务费','认购费','申购费_前端','申购费_后端','赎回费'], fee_type
        ) NULLS LAST, fee_type, source, cond_min NULLS FIRST, cond_raw
    """, {"tc": ts_code})


def fetch_fund_dq_issues(
    ts_code: str, *, limit: int = 500, eng: Engine | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Return `(detail_rows_df, exact_rule_summary_df, exact_total_count)` for one fund.

    Aggregates `rule_summary_df` & `total_count` in SQL across ALL rows of `ts_code` so funds
    with > 500 issues (e.g. 511010.SH with 3,043 rows) never show truncated rule counts.
    """
    e = eng or get_readonly_engine()
    summary = _df(e, """
        SELECT table_name, rule, resolved, count(*)::int AS issue_count
        FROM data_quality_issue
        WHERE ts_code = :tc
        GROUP BY table_name, rule, resolved
        ORDER BY issue_count DESC, table_name, rule
    """, {"tc": ts_code})
    total = int(summary["issue_count"].sum()) if not summary.empty else 0
    detail = _df(e, """
        SELECT table_name, date, rule, resolved, detail, detected_at
        FROM data_quality_issue
        WHERE ts_code = :tc
        ORDER BY resolved ASC, date DESC NULLS LAST, id DESC
        LIMIT :lim
    """, {"tc": ts_code, "lim": int(limit)})
    return detail, summary, total


def fetch_etf_premium_series(
    ts_code: str,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT p.trade_date,
               p.close::float8 AS close,
               p.unit_nav::float8 AS unit_nav,
               p.premium_rate::float8 AS premium_rate,
               p.is_outlier,
               d.amount::float8 AS amount_k_yuan,
               d.vol::float8 AS vol_hands
        FROM etf_premium_discount p
        LEFT JOIN etf_daily d ON d.ts_code = p.ts_code AND d.trade_date = p.trade_date
        WHERE p.ts_code = :tc AND p.calc_version = :ver
        ORDER BY p.trade_date
    """, {"tc": ts_code, "ver": calc_version})


# ---------------------------------------------------------------------
# Page 3: Multi-fund comparison (max 5 funds)
# ---------------------------------------------------------------------


def fetch_compare_bundle(
    ts_codes: Sequence[str],
    snapshot_date: date,
    window: str,
    *,
    nav_type: str = "adj_nav",
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> dict:
    codes = clamp_compare_codes(ts_codes, max_funds=MAX_COMPARE_FUNDS)
    if not codes:
        return {
            "profiles": pd.DataFrame(),
            "metrics": pd.DataFrame(),
            "nav_map": {},
            "money_src_map": {},
            "yearly": pd.DataFrame(),
        }
    e = eng or get_readonly_engine()

    profiles = _df(e, """
        SELECT f.ts_code, f.name, f.fund_type, f.invest_type, f.market, f.status,
               f.management, f.found_date,
               EXISTS (
                   SELECT 1 FROM data_quality_issue q
                   WHERE q.ts_code = f.ts_code AND q.rule = 'adj_unreliable'
               ) AS is_adj_unreliable
        FROM fund f
        WHERE f.ts_code = ANY(:codes)
    """, {"codes": codes})

    metrics = _df(e, """
        SELECT f.ts_code, f.name, f.fund_type, f.status, f.found_date,
               m.is_money_fund, m.is_complete, m.is_stale,
               m.start_date, m.as_of_nav_date, m.cal_days, m.obs_days,
               m.total_return::float8 AS total_return,
               m.ann_return::float8 AS ann_return,
               m.volatility::float8 AS volatility,
               m.downside_vol::float8 AS downside_vol,
               m.max_drawdown::float8 AS max_drawdown,
               m.mdd_peak_date, m.mdd_trough_date, m.mdd_recovery_date,
               m.current_drawdown::float8 AS current_drawdown,
               m.sharpe::float8 AS sharpe,
               m.sortino::float8 AS sortino,
               m.calmar::float8 AS calmar,
               m.benchmark_code, m.benchmark_name,
               m.beta::float8 AS beta,
               m.alpha::float8 AS alpha,
               m.tracking_error::float8 AS tracking_error,
               m.info_ratio::float8 AS info_ratio,
               m.monthly_win_rate::float8 AS monthly_win_rate,
               m.money_7d_yield_mean::float8 AS money_7d_yield_mean,
               m.money_7d_yield_latest::float8 AS money_7d_yield_latest,
               m.peer_rank, m.peer_count, m.peer_percentile::float8 AS peer_percentile,
               m.total_fee_rate_pct::float8 AS total_fee_rate_pct,
               m.sales_fee_known,
               m.top10_holding_ratio::float8 AS top10_holding_ratio,
               m.mgr_tenure_years::float8 AS mgr_tenure_years,
               m.latest_net_asset::float8 AS latest_net_asset,
               m.scale_change_qoq::float8 AS scale_change_qoq,
               m.scale_change_yoy::float8 AS scale_change_yoy
        FROM fund f
        LEFT JOIN fund_metrics m
          ON m.ts_code = f.ts_code AND m.end_date = :ed AND m."window" = :win AND m.calc_version = :ver
        WHERE f.ts_code = ANY(:codes)
    """, {"codes": codes, "ed": snapshot_date, "win": window, "ver": calc_version})

    nav_col = nav_type if nav_type in ("adj_nav", "unit_nav", "accum_nav") else "adj_nav"
    nav_map: dict[str, pd.DataFrame] = {}
    money_src_map: dict[str, pd.DataFrame] = {}
    ft_lookup = dict(zip(profiles["ts_code"], profiles["fund_type"])) if not profiles.empty else {}
    for tc in codes:
        if nav_col == "adj_nav":
            ndf = _df(e, """
                SELECT nav_date, adj_nav::float8 AS nav
                FROM fund_nav_adj
                WHERE ts_code = :tc AND calc_version = :nver AND adj_nav IS NOT NULL AND adj_nav > 0
                ORDER BY nav_date
            """, {"tc": tc, "nver": DEFAULT_NAV_ADJ_VERSION})
        else:
            ndf = _df(e, f"""
                SELECT nav_date, {nav_col}::float8 AS nav
                FROM fund_nav
                WHERE ts_code = :tc AND {nav_col} IS NOT NULL AND {nav_col} > 0
                ORDER BY nav_date
            """, {"tc": tc})
        nav_map[tc] = ndf
        ft = ft_lookup.get(tc)
        if ft in ("货币型", "短期理财债券型") or tc == "001041.OF":
            money_src_map[tc] = _df(e, """
                SELECT nav_date, adj_nav_src::float8 AS adj_nav_src
                FROM fund_nav
                WHERE ts_code = :tc AND adj_nav_src IS NOT NULL AND adj_nav_src > 0
                ORDER BY nav_date
            """, {"tc": tc})

    yearly = fetch_fund_yearly_returns(codes, calc_version=calc_version, eng=e)
    return {
        "profiles": profiles,
        "metrics": metrics,
        "nav_map": nav_map,
        "money_src_map": money_src_map,
        "yearly": yearly,
    }


# ---------------------------------------------------------------------
# Page 4: Data Status (fast by default, optional exact count)
# ---------------------------------------------------------------------


def fetch_table_status(*, exact_giant: bool = False, eng: Engine | None = None) -> pd.DataFrame:
    """Return row count, storage size, latest business date & last updated time for all 28 tables.

    By default (`exact_giant=False`), uses exact `COUNT(*)` for tables <= 500k rows and instant
    PostgreSQL `n_live_tup` / `reltuples` for the 6 multi-million-row tables (<100ms total load).
    """
    e = eng or get_readonly_engine()
    with e.connect() as c:
        pg_stats = {
            r[0]: (int(r[1]), int(r[2]), str(r[3]))
            for r in c.execute(text("""
                SELECT c.relname,
                       GREATEST(COALESCE(s.n_live_tup, 0), COALESCE(c.reltuples::bigint, 0)) AS est_rows,
                       pg_total_relation_size(c.oid) AS size_bytes,
                       pg_size_pretty(pg_total_relation_size(c.oid)) AS size_pretty
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
                WHERE n.nspname = 'public' AND c.relkind = 'r'
            """)).fetchall()
        }
        api_last = {
            r[0]: r[1]
            for r in c.execute(text("""
                SELECT api, max(fetched_at) FROM fetch_log GROUP BY api
            """)).fetchall()
        }

        records = []
        for tbl, ms, desc, dcol, tcol, is_giant, apis in TABLE_REGISTRY:
            est_rows, sz_bytes, sz_pretty = pg_stats.get(tbl, (0, 0, "0 bytes"))
            latest_biz = None
            last_upd = None

            use_fast_est = (is_giant or est_rows >= DYNAMIC_GIANT_ROW_THRESHOLD) and (not exact_giant)
            if not use_fast_est:
                # Single-pass scan for count + max(date) + max(ts) instead of 3 separate scans
                sel_parts = ["count(*)::bigint"]
                sel_parts.append(f'max("{dcol}")' if dcol else "NULL")
                sel_parts.append(f'max("{tcol}")' if tcol else "NULL")
                r_cnt, latest_biz, last_upd = c.execute(
                    text(f'SELECT {", ".join(sel_parts)} FROM "{tbl}"')
                ).one()
                row_cnt = int(r_cnt or 0)
                cnt_mode = "精确"
            else:
                row_cnt = est_rows
                cnt_mode = "PG估算"
                if tbl == "fund_nav_adj":
                    # Uses leading composite index ix_fund_nav_adj_ver_date(calc_version, nav_date)
                    latest_biz = c.execute(text(
                        "SELECT max(nav_date) FROM fund_nav_adj WHERE calc_version = 'v2'"
                    )).scalar()
                elif dcol:
                    latest_biz = c.execute(text(f'SELECT max("{dcol}") FROM "{tbl}"')).scalar()

            if last_upd is None:
                if apis:
                    hits = [api_last[a] for a in apis if a in api_last and api_last[a] is not None]
                    if hits:
                        last_upd = max(hits)
                elif tbl == "fund_nav_adj":
                    last_upd = c.execute(text(
                        "SELECT calculated_at FROM fund_nav_adj WHERE calc_version='v2' LIMIT 1"
                    )).scalar()
                elif tbl == "etf_premium_discount":
                    last_upd = c.execute(text(
                        "SELECT calculated_at FROM etf_premium_discount WHERE calc_version='v1' LIMIT 1"
                    )).scalar()

            records.append({
                "milestone": ms,
                "table_name": tbl,
                "description": desc,
                "row_count": row_cnt,
                "count_mode": cnt_mode,
                "size_mb": round(sz_bytes / (1024 * 1024), 2),
                "size_pretty": sz_pretty,
                "latest_biz_date": str(latest_biz)[:10] if latest_biz is not None else "—",
                "last_updated": last_upd.strftime("%Y-%m-%d %H:%M") if hasattr(last_upd, "strftime") else "—",
            })
    return pd.DataFrame(records)


def fetch_coverage_summary(snapshot_date: date | None, eng: Engine | None = None) -> dict:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        f_stat = dict(c.execute(text("""
            SELECT count(*)::int AS total_funds,
                   count(*) FILTER (WHERE status = 'L')::int AS live_funds,
                   count(*) FILTER (WHERE status = 'D')::int AS delisted_funds,
                   count(*) FILTER (WHERE status IS NULL)::int AS null_status_funds,
                   count(*) FILTER (WHERE market = 'E')::int AS exchange_funds,
                   count(*) FILTER (WHERE market = 'O')::int AS otc_funds,
                   count(*) FILTER (WHERE main_code IS NOT NULL)::int AS with_main_code,
                   count(*) FILTER (WHERE main_code = ts_code)::int AS main_share_funds
            FROM fund
        """)).mappings().one())

        ak_stat = dict(c.execute(text("""
            SELECT (SELECT count(DISTINCT ts_code)::int FROM fund_fee_schedule WHERE source='akshare' AND fee_type='销售服务费' AND rate IS NOT NULL) AS fee_sales_funds,
                   (SELECT count(DISTINCT ts_code)::int FROM fund_bond_holding) AS bond_hold_funds,
                   (SELECT count(DISTINCT ts_code)::int FROM fund_industry_allocation) AS ind_alloc_funds,
                   (SELECT count(DISTINCT ts_code)::int FROM fund_asset_allocation) AS asset_alloc_funds,
                   (SELECT count(DISTINCT ts_code)::int FROM fund_manager) AS mgr_funds,
                   (SELECT count(DISTINCT ts_code)::int FROM index_daily) AS index_cnt
        """)).mappings().one())

        m5_stat: dict = {}
        if snapshot_date is not None:
            m5_stat = dict(c.execute(text("""
                SELECT count(DISTINCT ts_code)::int AS metrics_funds,
                       count(DISTINCT ts_code) FILTER (WHERE is_money_fund = false)::int AS nav_metrics_funds,
                       count(DISTINCT ts_code) FILTER (WHERE is_money_fund = true)::int AS money_metrics_funds,
                       count(DISTINCT ts_code) FILTER (WHERE total_fee_rate_pct IS NOT NULL)::int AS m5_fee_funds,
                       count(DISTINCT ts_code) FILTER (WHERE sales_fee_known = true)::int AS m5_sales_known,
                       count(DISTINCT ts_code) FILTER (WHERE top10_holding_ratio IS NOT NULL)::int AS m5_top10_funds,
                       count(DISTINCT ts_code) FILTER (WHERE mgr_tenure_years IS NOT NULL)::int AS m5_mgr_funds,
                       count(DISTINCT ts_code) FILTER (WHERE latest_net_asset IS NOT NULL)::int AS m5_scale_funds
                FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
            """), {"v": DEFAULT_CALC_VERSION, "ed": snapshot_date}).mappings().one())

        ct_tot = dict(c.execute(text("""
            SELECT count(*)::int AS total_keys,
                   count(*) FILTER (WHERE status = 'ok')::int AS ok_keys,
                   count(*) FILTER (WHERE status = 'failed')::int AS failed_keys,
                   count(*) FILTER (WHERE status NOT IN ('ok', 'failed'))::int AS other_keys
            FROM collect_task
        """)).mappings().one())

        dq_tot = dict(c.execute(text("""
            SELECT count(*)::int AS total_issues,
                   count(*) FILTER (WHERE resolved = false)::int AS unresolved_issues,
                   count(DISTINCT ts_code) FILTER (WHERE rule = 'adj_unreliable')::int AS adj_unreliable_funds
            FROM data_quality_issue
        """)).mappings().one())

        fund_type_df = _df(e, """
            SELECT COALESCE(fund_type, '未知') AS fund_type,
                   count(*) FILTER (WHERE status = 'L')::int AS live,
                   count(*) FILTER (WHERE status = 'D')::int AS delisted,
                   count(*) FILTER (WHERE status IS NULL)::int AS unknown,
                   count(*)::int AS total
            FROM fund GROUP BY 1 ORDER BY total DESC
        """)
    return {
        **f_stat, **ak_stat, **m5_stat,
        "collect_task": ct_tot,
        "dq": dq_tot,
        "fund_type_df": fund_type_df,
    }


def fetch_collect_task_summary(eng: Engine | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    e = eng or get_readonly_engine()
    summary = _df(e, """
        SELECT task,
               count(*)::int AS total,
               count(*) FILTER (WHERE status = 'ok')::int AS ok,
               count(*) FILTER (WHERE status = 'failed')::int AS failed,
               count(*) FILTER (WHERE status NOT IN ('ok', 'failed'))::int AS other,
               COALESCE(sum(rows), 0)::bigint AS total_rows,
               max(finished_at) AS last_finished
        FROM collect_task
        GROUP BY task
        ORDER BY failed DESC, last_finished DESC NULLS LAST, task
    """)
    failed = _df(e, """
        SELECT task, key, status, rows, left(COALESCE(error, ''), 240) AS error,
               started_at, finished_at
        FROM collect_task
        WHERE status = 'failed'
        ORDER BY task, finished_at DESC NULLS LAST, key
        LIMIT 200
    """)
    return summary, failed


def fetch_dq_summary(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT table_name,
               rule,
               resolved,
               count(*)::int AS issue_count,
               count(DISTINCT ts_code)::int AS fund_count,
               min(date) AS min_date,
               max(date) AS max_date,
               max(detected_at) AS last_detected
        FROM data_quality_issue
        GROUP BY table_name, rule, resolved
        ORDER BY issue_count DESC
    """)


def fetch_dq_samples(
    *,
    table_name: str | None = None,
    rule: str | None = None,
    only_unresolved: bool = True,
    limit: int = 200,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    clauses = []
    params: dict = {"lim": int(limit)}
    if table_name and table_name != "全部":
        clauses.append("table_name = :tn")
        params["tn"] = table_name
    if rule and rule != "全部":
        clauses.append("rule = :rl")
        params["rl"] = rule
    if only_unresolved:
        clauses.append("resolved = false")
    where = " AND ".join(clauses) if clauses else "TRUE"
    return _df(e, f"""
        SELECT table_name, ts_code, date, rule, resolved, detail, detected_at
        FROM data_quality_issue
        WHERE {where}
        ORDER BY detected_at DESC, id DESC
        LIMIT :lim
    """, params)


def fetch_log_summary(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return _df(e, """
        SELECT source,
               api,
               count(*)::int AS calls,
               count(*) FILTER (WHERE ok = true)::int AS ok_calls,
               count(*) FILTER (WHERE ok = false)::int AS fail_calls,
               COALESCE(sum(rows), 0)::bigint AS total_rows,
               round(avg(elapsed_ms))::int AS avg_ms,
               max(fetched_at) AS last_fetched
        FROM fetch_log
        GROUP BY source, api
        ORDER BY last_fetched DESC NULLS LAST
    """)


# ---------------------------------------------------------------------
# Streamlit `st.cache_data` wrappers (HANDOFF §7 M6 requirement)
# ---------------------------------------------------------------------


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
