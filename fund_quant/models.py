"""ORM models.

Milestone 1: reference + fund master data + fetch metadata.
Milestone 2: collect_task (resume checkpoints), fund_nav, fund_dividend, fund_split,
             fund_nav_adj (derived), data_quality_issue.
Milestone 3: periodic reports & metadata history — fund_share_scale, fund_stock_holding,
             fund_bond_holding, fund_industry_allocation, fund_asset_allocation,
             fund_holder_structure, fund_fee_schedule, fund_history (SCD2),
             fund_code_lineage, fund_meta_supplement; plus derived fund.main_code
             and fund_manager.person_key.
Milestone 4: reference data & exchange-traded fund market data — index_basic, index_daily,
             risk_free_rate, etf_daily (fund_daily + fund_adj), and derived
             etf_premium_discount (with calc_version, per HANDOFF §0.9).
Milestone 5: deterministic versioned metrics — fund_metrics (10 trailing windows + peer ranks +
             PIT descriptive fields + calc_params) and fund_yearly_return (calendar-year returns).
Milestone 7: money-market fund official daily yields — fund_money_yield (raw AkShare/Eastmoney
             7-day annualized yield % and income per 10,000 units, separate from fund_nav per §0.9).

Conventions
- Dates from sources are stored as DATE; raw source strings kept where lossy.
- Every source row carries `source` and `fetched_at` so provenance is never lost.
- Computed/derived tables live separately and carry `calc_version`.
- Nullable unique keys use `postgresql_nulls_not_distinct=True` so reruns are idempotent.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Index, Integer, Numeric, String, Text, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class FetchedMixin:
    source: Mapped[str] = mapped_column(String(16), default="tushare")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TradeCalendar(Base):
    __tablename__ = "trade_calendar"
    exchange: Mapped[str] = mapped_column(String(8), primary_key=True)
    cal_date: Mapped[date] = mapped_column(Date, primary_key=True)
    is_open: Mapped[bool] = mapped_column(Boolean)
    pretrade_date: Mapped[date | None] = mapped_column(Date)


class FundCompany(FetchedMixin, Base):
    __tablename__ = "fund_company"
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    shortname: Mapped[str | None] = mapped_column(String(64))
    province: Mapped[str | None] = mapped_column(String(32))
    city: Mapped[str | None] = mapped_column(String(32))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(64))
    office: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(String(256))
    chairman: Mapped[str | None] = mapped_column(String(64))
    manager: Mapped[str | None] = mapped_column(String(64))
    reg_capital: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    setup_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    employees: Mapped[int | None] = mapped_column(Integer)
    main_business: Mapped[str | None] = mapped_column(Text)
    org_code: Mapped[str | None] = mapped_column(String(32))
    credit_code: Mapped[str | None] = mapped_column(String(32))


class Fund(FetchedMixin, Base):
    """Current master record, one row per share code (A/C/E share = own code)."""
    __tablename__ = "fund"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)  # e.g. 110011.OF
    name: Mapped[str | None] = mapped_column(String(128))
    management: Mapped[str | None] = mapped_column(String(128))  # fund company
    custodian: Mapped[str | None] = mapped_column(String(128))
    trustee: Mapped[str | None] = mapped_column(String(128))
    fund_type: Mapped[str | None] = mapped_column(String(32))     # 股票型/混合型/债券型/货币型/REITs/其他
    invest_type: Mapped[str | None] = mapped_column(String(32))   # 被动指数型/灵活配置型/...
    sub_type: Mapped[str | None] = mapped_column("type", String(32))  # tushare 'type' col
    market: Mapped[str | None] = mapped_column(String(4))          # E=exchange, O=OTC
    status: Mapped[str | None] = mapped_column(String(2))          # L=listed/live, D=delisted, I=issuing
    found_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    list_date: Mapped[date | None] = mapped_column(Date)
    issue_date: Mapped[date | None] = mapped_column(Date)
    delist_date: Mapped[date | None] = mapped_column(Date)
    issue_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))  # 亿元
    m_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))         # management fee %
    c_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))         # custodian fee %
    duration_year: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    p_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))       # par value
    min_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    exp_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    benchmark: Mapped[str | None] = mapped_column(Text)                 # performance benchmark text
    purc_startdate: Mapped[date | None] = mapped_column(Date)
    redm_startdate: Mapped[date | None] = mapped_column(Date)
    # Derived share-class linkage (HANDOFF §6.5): deterministic main share ts_code; NULL if unresolved
    main_code: Mapped[str | None] = mapped_column(String(16), index=True)
    main_code_rule: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        Index("ix_fund_mgmt", "management"),
        Index("ix_fund_type", "fund_type"),
        Index("ix_fund_status", "status"),
        Index("ix_fund_market", "market"),
    )


class FundManager(FetchedMixin, Base):
    """Manager tenure per fund; one row per (fund, manager, begin_date)."""
    __tablename__ = "fund_manager"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), index=True)
    name: Mapped[str | None] = mapped_column(String(64), index=True)
    ann_date: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(4))
    birth_year: Mapped[str | None] = mapped_column(String(8))
    edu: Mapped[str | None] = mapped_column(String(32))
    nationality: Mapped[str | None] = mapped_column(String(32))
    begin_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    resume: Mapped[str | None] = mapped_column(Text)
    # Derived inferred manager identity (HANDOFF §6.4): name + first fund company (no official ID in sources)
    person_key: Mapped[str | None] = mapped_column(String(192), index=True)
    person_key_inferred: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    # NULLS NOT DISTINCT: begin_date can be blank; without this, reruns would duplicate such rows
    __table_args__ = (Index("uq_mgr", "ts_code", "name", "begin_date", unique=True,
                            postgresql_nulls_not_distinct=True),)


class FetchLog(Base):
    """One row per API call: what was asked, how many rows came back, where the raw file is."""
    __tablename__ = "fetch_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(16))
    api: Mapped[str] = mapped_column(String(64), index=True)
    params: Mapped[dict] = mapped_column(JSONB)
    rows: Mapped[int | None] = mapped_column(Integer)
    ok: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
    raw_path: Mapped[str | None] = mapped_column(Text)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class CollectTask(Base):
    """Resumable checkpoint per (task, key). Reruns skip status='ok'; failed keys can be retried."""
    __tablename__ = "collect_task"
    task: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # ok / failed / running
    rows: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_collect_task_status", "task", "status"),
    )


class FundNav(FetchedMixin, Base):
    """Raw NAV records from data source; one row per (ts_code, nav_date)."""
    __tablename__ = "fund_nav"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    nav_date: Mapped[date] = mapped_column(Date, primary_key=True)
    ann_date: Mapped[date | None] = mapped_column(Date)
    unit_nav: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    accum_nav: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    accum_div: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    net_asset: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    adj_nav_src: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))  # Tushare original adj_nav
    update_flag: Mapped[str | None] = mapped_column(String(8))
    adj_input_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_fund_nav_nav_date", "nav_date"),
    )


class FundDividend(FetchedMixin, Base):
    """Fund dividend records; retains all div_proc stages (预案, 实施, etc.)."""
    __tablename__ = "fund_dividend"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), index=True)
    ann_date: Mapped[date | None] = mapped_column(Date)
    imp_anndate: Mapped[date | None] = mapped_column(Date)
    base_date: Mapped[date | None] = mapped_column(Date)
    div_proc: Mapped[str | None] = mapped_column(String(32))
    record_date: Mapped[date | None] = mapped_column(Date)
    ex_date: Mapped[date | None] = mapped_column(Date, index=True)
    pay_date: Mapped[date | None] = mapped_column(Date)
    earpay_date: Mapped[date | None] = mapped_column(Date)
    net_ex_date: Mapped[date | None] = mapped_column(Date)
    div_cash: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    base_unit: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    ear_distr: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    ear_amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    account_date: Mapped[date | None] = mapped_column(Date)
    base_year: Mapped[str | None] = mapped_column(String(16))

    __table_args__ = (
        Index(
            "uq_fund_dividend",
            "ts_code", "ann_date", "div_proc", "ex_date",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )


class FundSplit(FetchedMixin, Base):
    """Fund share splits and conversions (份额拆分 / 份额折算)."""
    __tablename__ = "fund_split"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), index=True)
    fund_code: Mapped[str | None] = mapped_column(String(16))  # raw 6-digit code from source
    split_date: Mapped[date] = mapped_column(Date, index=True)
    split_type: Mapped[str | None] = mapped_column(String(64))
    split_ratio: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    raw_ratio: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        Index(
            "uq_fund_split",
            "ts_code", "split_date", "split_type",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )


class FundNavAdj(Base):
    """Derived reinvestment-adjusted NAV series, versioned by calc_version."""
    __tablename__ = "fund_nav_adj"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    nav_date: Mapped[date] = mapped_column(Date, primary_key=True)
    calc_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    adj_factor: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    adj_nav: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_fund_nav_adj_ver_date", "calc_version", "nav_date"),
    )


class DataQualityIssue(Base):
    """Recorded data quality anomalies detected by validation rules."""
    __tablename__ = "data_quality_issue"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    table_name: Mapped[str] = mapped_column(String(64), nullable=False)
    ts_code: Mapped[str | None] = mapped_column(String(16), index=True)
    date: Mapped[date | None] = mapped_column(Date)
    rule: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)

    __table_args__ = (
        Index(
            "uq_dq_issue",
            "table_name", "ts_code", "date", "rule",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_dq_issue_rule_resolved", "rule", "resolved"),
    )


# ---------------------------------------------------------------------------
# Milestone 3: Periodic reports, fee schedule, SCD2 history, code lineage
# ---------------------------------------------------------------------------

class FundShareScale(FetchedMixin, Base):
    """Fund share count, net asset scale, and subscription/redemption flows.

    - Tushare `fund_share` (per-fund): `fd_share` in 万份 (`share_unit='万份'`), merged with
      `fund_nav.net_asset` in 元 (`asset_unit='元'`), `source='tushare'`.
    - AkShare `fund_scale_change_em` (market-wide aggregate, no per-fund param):
      `ts_code='MARKET'`, `fd_share`/`purchase_share`/`redeem_share` in 亿份,
      `net_asset` in 亿元, `source='akshare'`.
    """
    __tablename__ = "fund_share_scale"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    end_date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True, default="tushare")
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    fd_share: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    share_unit: Mapped[str | None] = mapped_column(String(16))
    net_asset: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    asset_unit: Mapped[str | None] = mapped_column(String(16))
    purchase_share: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    redeem_share: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    fund_count: Mapped[int | None] = mapped_column(Integer)
    fund_type: Mapped[str | None] = mapped_column(String(32))
    market: Mapped[str | None] = mapped_column(String(8))

    __table_args__ = (
        Index("ix_fund_share_scale_end_date", "end_date"),
    )


class FundStockHolding(FetchedMixin, Base):
    """Fund equity holdings (PIT: retains separate rows per ann_date for quarterly vs semi/annual reports).

    - Tushare `fund_portfolio`: `mkv` in 元 (`mkv_unit='元'`), `amount` in 股 (`amount_unit='股'`).
    - AkShare `fund_portfolio_hold_em` (cross-check / gap fill): `mkv` in 万元, `amount` in 万股,
      `ann_date=NULL` with `ann_date_est` populated.
    - Derived columns: `rank` (1-based within `(ts_code, end_date, ann_date, source)`) and `is_top10`.
    """
    __tablename__ = "fund_stock_holding"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    stock_name: Mapped[str | None] = mapped_column(String(128))
    mkv: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    mkv_unit: Mapped[str | None] = mapped_column(String(8))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    amount_unit: Mapped[str | None] = mapped_column(String(8))
    stk_mkv_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    stk_float_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    rank: Mapped[int | None] = mapped_column(Integer)
    is_top10: Mapped[bool | None] = mapped_column(Boolean)

    __table_args__ = (
        Index(
            "uq_fund_stock_holding",
            "ts_code", "end_date", "ann_date", "symbol", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_stock_holding_end_date", "end_date"),
        Index(
            "ix_fund_stock_holding_top10_end_sym",
            "end_date", "symbol",
            postgresql_where=text("is_top10 = true"),
        ),
    )


class FundBondHolding(FetchedMixin, Base):
    """Fund bond holdings (AkShare `fund_portfolio_bond_hold_em`; mkv in 万元)."""
    __tablename__ = "fund_bond_holding"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    bond_code: Mapped[str] = mapped_column(String(32), nullable=False)
    bond_name: Mapped[str | None] = mapped_column(String(128))
    nav_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    mkv: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    mkv_unit: Mapped[str | None] = mapped_column(String(8))
    rank: Mapped[int | None] = mapped_column(Integer)
    quarter_label: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        Index(
            "uq_fund_bond_holding",
            "ts_code", "end_date", "ann_date", "bond_code", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_bond_holding_end_date", "end_date"),
    )


class FundIndustryAllocation(FetchedMixin, Base):
    """Fund industry allocation (AkShare `fund_portfolio_industry_allocation_em` / CNINFO)."""
    __tablename__ = "fund_industry_allocation"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    industry: Mapped[str] = mapped_column(String(128), nullable=False)
    nav_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    mkv: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    mkv_unit: Mapped[str | None] = mapped_column(String(8))
    rank: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        Index(
            "uq_fund_industry_alloc",
            "ts_code", "end_date", "ann_date", "industry", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_industry_alloc_end_date", "end_date"),
    )


class FundAssetAllocation(FetchedMixin, Base):
    """Fund asset allocation (stock/bond/cash/etc. ratios from AkShare Xueqiu / CNINFO)."""
    __tablename__ = "fund_asset_allocation"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    asset_type: Mapped[str] = mapped_column(String(64), nullable=False)
    ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    mkv: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    mkv_unit: Mapped[str | None] = mapped_column(String(8))

    __table_args__ = (
        Index(
            "uq_fund_asset_alloc",
            "ts_code", "end_date", "ann_date", "asset_type", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_asset_alloc_end_date", "end_date"),
    )


class FundHolderStructure(FetchedMixin, Base):
    """Institutional / retail / internal holder ratios (`ts_code='MARKET'` for `fund_hold_structure_em`)."""
    __tablename__ = "fund_holder_structure"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    ann_date: Mapped[date | None] = mapped_column(Date)
    ann_date_est: Mapped[date | None] = mapped_column(Date)
    ann_date_is_est: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    inst_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    retail_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    internal_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    total_share: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    share_unit: Mapped[str | None] = mapped_column(String(16))
    fund_count: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (
        Index(
            "uq_fund_holder_struct",
            "ts_code", "end_date", "ann_date", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_holder_struct_end_date", "end_date"),
    )


class FundFeeSchedule(FetchedMixin, Base):
    """Tiered & operating fee schedule (`rate` in %, `fixed_fee` in CNY per transaction)."""
    __tablename__ = "fund_fee_schedule"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    fee_type: Mapped[str] = mapped_column(String(32), nullable=False)
    cond_min: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    cond_max: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    cond_unit: Mapped[str | None] = mapped_column(String(32))
    cond_raw: Mapped[str | None] = mapped_column(String(128))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    fixed_fee: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    raw_rate: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index(
            "uq_fund_fee_schedule",
            "ts_code", "fee_type", "cond_raw", "source",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_fund_fee_schedule_ts_type", "ts_code", "fee_type"),
    )


class FundHistory(Base):
    """Slowly Changing Dimension (SCD2) history of tracked `fund` master fields."""
    __tablename__ = "fund_history"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts_code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str | None] = mapped_column(String(128))
    management: Mapped[str | None] = mapped_column(String(128))
    custodian: Mapped[str | None] = mapped_column(String(128))
    fund_type: Mapped[str | None] = mapped_column(String(32))
    invest_type: Mapped[str | None] = mapped_column(String(32))
    sub_type: Mapped[str | None] = mapped_column("type", String(32))
    market: Mapped[str | None] = mapped_column(String(4))
    status: Mapped[str | None] = mapped_column(String(2))
    found_date: Mapped[date | None] = mapped_column(Date)
    delist_date: Mapped[date | None] = mapped_column(Date)
    m_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    c_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    benchmark: Mapped[str | None] = mapped_column(Text)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_current: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False,
    )
    change_fields: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="tushare", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        Index("uq_fund_history_ver", "ts_code", "valid_from", unique=True),
        Index(
            "uq_fund_history_current",
            "ts_code",
            unique=True,
            postgresql_where=text("is_current = true"),
        ),
        Index("ix_fund_history_ts_valid", "ts_code", "valid_from", "valid_to"),
    )


class FundCodeLineage(Base):
    """Deterministic mapping for orphan codes (`!1`, `.OF`↔`.SZ/.SH` migrations) & code reuse."""
    __tablename__ = "fund_code_lineage"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    old_code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    new_code: Mapped[str | None] = mapped_column(String(16), index=True)
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_date: Mapped[date | None] = mapped_column(Date)
    rule: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        Index(
            "uq_fund_code_lineage",
            "old_code", "new_code", "relation_type",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )


class FundMetaSupplement(FetchedMixin, Base):
    """Secondary-source metadata supplements (e.g. AkShare Xueqiu/EM for status-NULL funds)."""
    __tablename__ = "fund_meta_supplement"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(128))
    fund_type: Mapped[str | None] = mapped_column(String(64))
    management: Mapped[str | None] = mapped_column(String(128))
    found_date: Mapped[date | None] = mapped_column(Date)
    status_inferred: Mapped[str | None] = mapped_column(String(16))
    scale_text: Mapped[str | None] = mapped_column(String(64))
    raw_kv: Mapped[dict | None] = mapped_column(JSONB)


# =====================================================================
# Milestone 4: Reference indices, risk-free rates & exchange fund OHLCV
# =====================================================================


class IndexBasic(FetchedMixin, Base):
    """Reference index master metadata (Tushare index_basic + global/cbond entries)."""
    __tablename__ = "index_basic"
    ts_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(128), index=True)
    fullname: Mapped[str | None] = mapped_column(String(256))
    market: Mapped[str | None] = mapped_column(String(16), index=True)  # CSI/SSE/SZSE/CNI/SW/MSCI/CICC/OTH/GLOBAL/CBOND
    publisher: Mapped[str | None] = mapped_column(String(128))
    index_type: Mapped[str | None] = mapped_column(String(64))
    category: Mapped[str | None] = mapped_column(String(64))
    base_date: Mapped[date | None] = mapped_column(Date)
    base_point: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    list_date: Mapped[date | None] = mapped_column(Date)
    weight_rule: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    exp_date: Mapped[date | None] = mapped_column(Date)


class IndexDaily(FetchedMixin, Base):
    """Daily index series (domestic, global & ChinaBond; raw source values only)."""
    __tablename__ = "index_daily"
    ts_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    open: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    high: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    low: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    close: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    pre_close: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    change: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    pct_chg: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))   # %
    swing: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))     # % (from index_global)
    vol: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    vol_unit: Mapped[str | None] = mapped_column(String(16))          # 手 / 股 / None
    amount_unit: Mapped[str | None] = mapped_column(String(16))       # 千元 / 美元 / None
    api: Mapped[str | None] = mapped_column(String(32))               # exact upstream endpoint

    __table_args__ = (
        Index("ix_index_daily_trade_date", "trade_date"),
    )


class RiskFreeRate(Base):
    """Long-format interest-rate & sovereign yield curves (`rate` in annualized %; `10y_2y` spread may be < 0)."""
    __tablename__ = "risk_free_rate"
    rate_date: Mapped[date] = mapped_column(Date, primary_key=True)
    rate_type: Mapped[str] = mapped_column(String(24), primary_key=True)  # shibor / lpr / cn_gov_yield / us_gov_yield
    tenor: Mapped[str] = mapped_column(String(16), primary_key=True)      # on/1w/2w/1m/3m/6m/9m/1y/2y/5y/10y/30y/10y_2y
    source: Mapped[str] = mapped_column(String(16), primary_key=True, default="tushare")
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))          # annualized %
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_risk_free_type_tenor_date", "rate_type", "tenor", "rate_date"),
    )


class EtfDaily(FetchedMixin, Base):
    """Exchange-traded fund daily quotes (`fund_daily`) merged with `fund_adj` (`adj_factor`).

    Covers all `market='E'` funds (ETF / LOF / closed-end / REITs, incl. delisted).
    Suspended / zero-trade days where `fund_adj` exists without a quote bar are kept with `has_quote=False`.
    Units (Tushare `fund_daily`): `vol` in 手 (100 shares), `amount` in 千元.
    """
    __tablename__ = "etf_daily"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    pre_close: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    open: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    high: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    low: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    close: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    change: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    pct_chg: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))   # %
    vol: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))       # 手 (100 shares)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))    # 千元
    adj_factor: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    has_quote: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )

    __table_args__ = (
        Index("ix_etf_daily_trade_date", "trade_date"),
    )


class EtfPremiumDiscount(Base):
    """Derived exchange-fund premium/discount rate & adjusted close (separate from raw `etf_daily`, §0.9).

    Formula: `premium_rate = close / unit_nav - 1` (decimal ratio, e.g. 0.005 = +0.5% premium).
    `adj_close = close * adj_factor` when `adj_factor` is available.
    Extreme rows (`|premium_rate| > 0.30`) are retained verbatim and flagged via `is_outlier=True`.
    """
    __tablename__ = "etf_premium_discount"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    calc_version: Mapped[str] = mapped_column(String(32), primary_key=True)
    close: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    unit_nav: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    premium_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    adj_close: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    is_outlier: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        Index("ix_etf_prem_trade_date", "trade_date"),
    )


# =====================================================================
# Milestone 5: Deterministic versioned metrics (derived, HANDOFF §7 M5)
# =====================================================================


class FundMetrics(Base):
    """Derived rolling-window metrics per `(ts_code, end_date, window, calc_version)`.

    Ratios (returns, volatility, drawdowns, alpha, tracking_error, win_rate, money_7d_yield,
    top10_holding_ratio, scale_change_*) are decimal ratios (e.g. 0.1234 = +12.34%).
    Fee rates (`*_fee*_pct`) are annualized percentage points `%` (e.g. 1.20 = 1.20%/yr).
    Full specification: `docs/metrics.md`.
    """
    __tablename__ = "fund_metrics"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    end_date: Mapped[date] = mapped_column(Date, primary_key=True)
    window: Mapped[str] = mapped_column("window", String(16), primary_key=True)
    calc_version: Mapped[str] = mapped_column(String(32), primary_key=True)

    # Window status & actual aligned dates
    is_money_fund: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    is_complete: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    is_stale: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    as_of_nav_date: Mapped[date | None] = mapped_column(Date)
    cal_days: Mapped[int | None] = mapped_column(Integer)
    obs_days: Mapped[int | None] = mapped_column(Integer)

    # Return & risk metrics (decimal ratios; NULL for money funds or incomplete windows)
    total_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    ann_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    volatility: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    downside_vol: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    max_drawdown: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    mdd_peak_date: Mapped[date | None] = mapped_column(Date)
    mdd_trough_date: Mapped[date | None] = mapped_column(Date)
    mdd_recovery_date: Mapped[date | None] = mapped_column(Date)
    current_drawdown: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    rf_ann_mean: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    sharpe: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    sortino: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    calmar: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))

    # Fixed-benchmark relative metrics (NO benchmark text parsing)
    benchmark_code: Mapped[str | None] = mapped_column(String(32))
    benchmark_name: Mapped[str | None] = mapped_column(String(128))
    bmk_obs_days: Mapped[int | None] = mapped_column(Integer)
    bmk_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    beta: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    alpha: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    tracking_error: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    info_ratio: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    monthly_win_rate: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    monthly_win_months: Mapped[int | None] = mapped_column(Integer)

    # Money-market fund 7-day annualized yields (decimal ratios; NULL for non-money funds)
    money_7d_yield_mean: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    money_7d_yield_latest: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))

    # Peer ranking within same (end_date, window, calc_version, peer_group)
    # peer_percentile = peer_rank / peer_count (smaller = better; 0.01 = top 1%)
    peer_group: Mapped[str | None] = mapped_column(String(80))
    peer_rank: Mapped[int | None] = mapped_column(Integer)
    peer_count: Mapped[int | None] = mapped_column(Integer)
    peer_percentile: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))

    # PIT descriptive attributes (ann_date / ann_date_est <= end_date)
    mgmt_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    cust_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    sales_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    total_fee_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    sales_fee_known: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    top10_holding_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    top10_report_date: Mapped[date | None] = mapped_column(Date)
    mgr_tenure_years: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    mgr_count: Mapped[int | None] = mapped_column(Integer)
    mgr_has_null_begin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    latest_net_asset: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    latest_scale_date: Mapped[date | None] = mapped_column(Date)
    scale_change_qoq: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    scale_change_yoy: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))

    # Calculation parameters snapshot & timestamp
    calc_params: Mapped[dict | None] = mapped_column(JSONB)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        Index("ix_fund_metrics_end_win", "end_date", "window", "calc_version"),
        Index("ix_fund_metrics_peer", "end_date", "window", "calc_version", "peer_group"),
    )


class FundYearlyReturn(Base):
    """Derived calendar-year performance across all live & delisted funds (survivorship-bias free)."""
    __tablename__ = "fund_yearly_return"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    calc_version: Mapped[str] = mapped_column(String(32), primary_key=True)

    is_money_fund: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    is_full_year: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False,
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    cal_days: Mapped[int | None] = mapped_column(Integer)
    obs_days: Mapped[int | None] = mapped_column(Integer)
    total_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    volatility: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    max_drawdown: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    money_7d_yield_mean: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    peer_group: Mapped[str | None] = mapped_column(String(80))
    peer_rank: Mapped[int | None] = mapped_column(Integer)
    peer_count: Mapped[int | None] = mapped_column(Integer)
    peer_percentile: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        Index("ix_fund_yearly_yr_peer", "year", "calc_version", "peer_group"),
    )


# =====================================================================
# Milestone 7: Official money-market fund daily yields (AkShare)
# =====================================================================


class FundMoneyYield(FetchedMixin, Base):
    """Raw daily 7-day annualized yield (%) and income per 10k units for money-market funds.

    Stored separately from `fund_nav` (HANDOFF §0.9) so AkShare official money-market yields
    never fabricate synthetic rows into `fund_nav`. Upstream percentage values are stored
    verbatim (`yield_7d_pct = 0.887` means `0.887%`, NOT divided by 100).
    """
    __tablename__ = "fund_money_yield"
    ts_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    yield_date: Mapped[date] = mapped_column(Date, primary_key=True)
    income_per_10k: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    yield_7d_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    api: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        Index("ix_fund_money_yield_date", "yield_date"),
    )


class StockBasic(FetchedMixin, Base):
    """A-share (`stock_basic`) & HK (`hk_basic`) security name dictionary for stock holding display.

    Kept as a compact reference table (< 1 MB) rather than mutating 23M raw rows in
    `fund_stock_holding` (HANDOFF §0.9). Read-only dashboard queries `LEFT JOIN` on `ts_code`
    or bare `symbol` to populate Chinese stock names across holdings tables & Ctrl+K search.
    """
    __tablename__ = "stock_basic"
    ts_code: Mapped[str] = mapped_column(String(32), primary_key=True)   # e.g. 600519.SH, 00700.HK
    symbol: Mapped[str] = mapped_column(String(16), index=True)          # bare code e.g. 600519, 00700
    name: Mapped[str] = mapped_column(String(128), index=True)           # e.g. 贵州茅台, 腾讯控股
    market: Mapped[str | None] = mapped_column(String(32))               # 主板/创业板/科创板/北交所/港股主板...
    industry: Mapped[str | None] = mapped_column(String(64))
    list_status: Mapped[str | None] = mapped_column(String(4))           # L/D/P
    list_date: Mapped[date | None] = mapped_column(Date)
    delist_date: Mapped[date | None] = mapped_column(Date)
