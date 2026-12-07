"""ORM models.

Milestone 1: reference + fund master data + fetch metadata.
Milestone 2: collect_task (resume checkpoints), fund_nav, fund_dividend, fund_split,
             fund_nav_adj (derived), data_quality_issue.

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
