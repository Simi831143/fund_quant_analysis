"""Read-only PostgreSQL engine, shared SQL helpers & table catalog for dashboard repositories.

Every connection enforces `default_transaction_read_only=on` at the PostgreSQL server level.
Zero collector/network/Streamlit imports live anywhere in `fund_quant.dashboard.repo`.
"""
from __future__ import annotations

from functools import lru_cache

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from ...db import db_url
from ...domain import DEFAULT_CALC_VERSION

# Estimate counts for wide relations as well as tables with many rows.
DYNAMIC_GIANT_ROW_THRESHOLD = 100_000
DYNAMIC_GIANT_BYTES_THRESHOLD = 32 * 1024 * 1024

# Metadata for all 30 M1-M7 business tables shown on the Data Status page
# (table_name, milestone, cn_desc, date_col_indexed, ts_col_small, is_giant, fetch_log_apis)
TABLE_REGISTRY: tuple[tuple[str, str, str, str | None, str | None, bool, tuple[str, ...]], ...] = (
    ("trade_calendar", "M1", "上交所/深交所交易日历", "cal_date", None, False, ("trade_cal",)),
    ("fund_company", "M1", "公募基金管理人", "setup_date", "fetched_at", False, ("fund_company",)),
    ("fund", "M1", "基金主表（含 main_code）", "found_date", "fetched_at", False, ("fund_basic",)),
    ("fund_manager", "M1", "基金经理任职（含 person_key）", "begin_date", "fetched_at", False, ("fund_manager",)),
    ("fetch_log", "M1", "接口原始采集审计日志", "fetched_at", "fetched_at", False, ()),
    ("collect_task", "M2", "断点续跑任务进度表", "finished_at", "finished_at", False, ()),
    ("fund_nav", "M2", "原始每日净值（Tushare/AkShare降级）", "nav_date", None, True, ("fund_nav", "fund_open_nav_em", "fund_exchange_nav_em")),
    ("fund_dividend", "M2", "基金分红进度表", "ex_date", "fetched_at", False, ("fund_div",)),
    ("fund_split", "M2", "基金份额拆分/折算", "split_date", "fetched_at", False, ("fund_open_fund_info_em", "fund_cf_em")),
    ("fund_nav_adj", "M2", "派生复权净值（v2）", "nav_date", None, True, ()),
    ("data_quality_issue", "M2", "数据质量校验问题表", "date", "detected_at", False, ()),
    ("fund_share_scale", "M3", "基金份额与资产净值（PIT）", "end_date", None, True, ("fund_share", "fund_scale_change_em")),
    ("fund_stock_holding", "M3", "股票持仓明细（PIT）", "end_date", None, True, ("fund_portfolio", "fund_portfolio_hold_em")),
    ("fund_bond_holding", "M3", "债券持仓明细（PIT）", "end_date", "fetched_at", False, ("fund_portfolio_bond_hold_em",)),
    ("fund_industry_allocation", "M3", "行业配置（PIT）", "end_date", "fetched_at", False, ("fund_portfolio_industry_allocation_em", "fund_industry_allocation_cninfo")),
    ("fund_asset_allocation", "M3", "资产配置（PIT）", "end_date", "fetched_at", False, ("fund_individual_detail_hold_xq", "fund_asset_allocation_cninfo")),
    ("fund_holder_structure", "M3", "全市场及已覆盖单基金持有人结构", "end_date", "fetched_at", False, ("fund_hold_structure_em", "fund_holder_structure_individual_em")),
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
    ("fund_money_yield", "M7", "货币基金7日年化与万份收益（AkShare）", "yield_date", None, True, ("fund_open_fund_info_em", "fund_money_yield_em")),
    ("stock_basic", "M7", "A股/港股股票名称字典（持仓映射）", "list_date", "fetched_at", False, ("stock_basic", "hk_basic")),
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


def query_df(eng: Engine, sql: str, params: dict | None = None) -> pd.DataFrame:
    with eng.connect() as conn:
        res = conn.execute(text(sql), params or {})
        rows = res.fetchall()
        cols = list(res.keys())
    return pd.DataFrame(rows, columns=cols)


# Backward-compatible alias
_df = query_df


def stock_name_join_sql(symbol_expr: str, raw_name_expr: str) -> str:
    """Shared SQL JOIN fragment resolving stock names via `stock_basic` (exact ts_code + bare symbol fallback)."""
    return f"""
        LEFT JOIN stock_basic sb ON sb.ts_code = UPPER({symbol_expr})
        LEFT JOIN LATERAL (
            SELECT name FROM stock_basic
            WHERE symbol = split_part(UPPER({symbol_expr}), '.', 1)
            ORDER BY (list_status = 'L') DESC, ts_code
            LIMIT 1
        ) sb2 ON sb.name IS NULL AND {raw_name_expr} IS NULL
    """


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


def fetch_db_size_pretty(eng: Engine | None = None) -> str:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        return str(c.execute(text("SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar_one())


def fetch_index_catalog(eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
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
    return query_df(e, f"""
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
