"""Read-only single-fund detail repository queries (profile, series, holdings, scale, fees, DQ)."""
from __future__ import annotations

from datetime import date
from typing import Sequence

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ...calc.metrics_math import resolve_merged_net_asset
from ...domain import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION
from ..transforms import normalize_stock_key
from .base import get_readonly_engine, query_df, stock_name_join_sql


def _fetch_with_main_fallback(
    e: Engine,
    sql: str,
    ts_code: str,
    main_code: str | None,
) -> tuple[pd.DataFrame, str]:
    """Query by `ts_code`; fall back to `main_code` if a sub-share has no direct report rows."""
    df = query_df(e, sql, {"tc": ts_code})
    if df.empty and main_code and main_code != ts_code:
        df = query_df(e, sql, {"tc": main_code})
        if not df.empty:
            return df, main_code
    return df, ts_code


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


def fetch_fund_lineage_and_history(ts_code: str, eng: Engine | None = None) -> tuple[list[dict], list[dict]]:
    e = eng or get_readonly_engine()
    with e.connect() as c:
        lin = c.execute(text("""
            SELECT old_code, new_code, relation_type, effective_date, rule, detail
            FROM fund_code_lineage
            WHERE old_code = :tc OR new_code = :tc
            ORDER BY effective_date DESC NULLS LAST, id DESC
            LIMIT 50
        """), {"tc": ts_code}).mappings().all()
        hist = c.execute(text("""
            SELECT name, management, fund_type, status,
                   m_fee::float8 AS m_fee, c_fee::float8 AS c_fee,
                   valid_from, valid_to, is_current, change_fields, source
            FROM fund_history
            WHERE ts_code = :tc
            ORDER BY valid_from DESC NULLS LAST, id DESC
            LIMIT 50
        """), {"tc": ts_code}).mappings().all()
    return [dict(r) for r in lin], [dict(r) for r in hist]


def fetch_fund_metrics_all_windows(
    ts_code: str,
    snapshot_date: date,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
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


def fetch_peer_group_window_averages(
    snapshot_date: date,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> dict[str, dict[str, dict[str, float | int | None]]]:
    """Fetch exact peer-group mean return & 7d-yield per window for ranked population (`peer_rank IS NOT NULL`)."""
    e = eng or get_readonly_engine()
    with e.connect() as c:
        rows = c.execute(text("""
            SELECT peer_group, "window",
                   AVG(total_return)::float8 AS avg_return,
                   AVG(money_7d_yield_mean)::float8 AS avg_y7d,
                   COUNT(*)::int AS cnt
            FROM fund_metrics
            WHERE end_date = :ed AND calc_version = :ver
              AND peer_group IS NOT NULL AND peer_rank IS NOT NULL
            GROUP BY peer_group, "window"
        """), {"ed": snapshot_date, "ver": calc_version}).fetchall()
    out: dict[str, dict[str, dict[str, float | int | None]]] = {}
    for pg, win, avg_ret, avg_y7d, cnt in rows:
        out.setdefault(str(pg), {})[str(win)] = {
            "avg_return": float(avg_ret) if avg_ret is not None else None,
            "avg_y7d": float(avg_y7d) if avg_y7d is not None else None,
            "count": int(cnt),
        }
    return out


def fetch_fund_nav_series(
    ts_code: str,
    *,
    nav_adj_version: str = DEFAULT_NAV_ADJ_VERSION,
    eng: Engine | None = None,
) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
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


def fetch_money_yield_series(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    """Fetch official AkShare money-market 7-day annualized yield (%) and income per 10k units."""
    e = eng or get_readonly_engine()
    return query_df(e, """
        SELECT yield_date,
               yield_7d_pct::float8 AS yield_7d_pct,
               income_per_10k::float8 AS income_per_10k
        FROM fund_money_yield
        WHERE ts_code = :tc AND yield_7d_pct IS NOT NULL
        ORDER BY yield_date
    """, {"tc": ts_code})


def fetch_index_series(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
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
    return query_df(e, """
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
    divs = query_df(e, """
        SELECT ex_date, ann_date, record_date, pay_date, div_proc,
               div_cash::float8 AS div_cash, base_date, source
        FROM fund_dividend
        WHERE ts_code = :tc
        ORDER BY COALESCE(ex_date, ann_date) DESC
    """, {"tc": ts_code})
    splits = query_df(e, """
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
    sql = """
        SELECT end_date, ann_date, ann_date_est, ann_date_is_est,
               asset_type, ratio::float8 AS ratio, mkv::float8 AS mkv, mkv_unit, source
        FROM fund_asset_allocation
        WHERE ts_code = :tc
        ORDER BY end_date, asset_type
    """
    return _fetch_with_main_fallback(eng or get_readonly_engine(), sql, ts_code, main_code)


def fetch_industry_allocation(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
    sql = """
        SELECT end_date, ann_date, ann_date_est, ann_date_is_est,
               industry, nav_ratio::float8 AS nav_ratio, mkv::float8 AS mkv, mkv_unit, rank, source
        FROM fund_industry_allocation
        WHERE ts_code = :tc
        ORDER BY end_date, rank NULLS LAST, nav_ratio DESC NULLS LAST
    """
    return _fetch_with_main_fallback(eng or get_readonly_engine(), sql, ts_code, main_code)


def fetch_stock_holding_periods(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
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
    sb_join = stock_name_join_sql("h.symbol", "NULLIF(btrim(h.stock_name), '')")
    df = query_df(e, f"""
        SELECT h.rank, h.symbol,
               COALESCE(NULLIF(btrim(h.stock_name), ''), sb.name, sb2.name) AS stock_name,
               h.mkv::float8 AS mkv, h.mkv_unit,
               h.amount::float8 AS amount, h.amount_unit,
               h.stk_mkv_ratio::float8 AS stk_mkv_ratio, h.source, h.ann_date, h.ann_date_est
        FROM fund_stock_holding h
        {sb_join}
        WHERE h.ts_code = :tc
          AND h.end_date = :rd
          AND h.source = :src
          AND h.ann_date IS NOT DISTINCT FROM :ad
          AND h.is_top10 = true
        ORDER BY h.rank NULLS LAST, h.mkv DESC NULLS LAST
    """, {"tc": ts_code, "rd": report_date, "src": source, "ad": ann_date})

    if not df.empty and df["stock_name"].isna().any() and source == "tushare":
        ak_names = query_df(e, """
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

    with e.connect() as c:
        if main_code:
            vals = [
                float(r[0]) for r in c.execute(text("""
                    SELECT s.net_asset::float8
                    FROM fund_share_scale s
                    JOIN fund f ON f.ts_code = s.ts_code
                    WHERE f.main_code = :mc AND s.end_date = :rd
                      AND s.source = 'tushare' AND s.net_asset IS NOT NULL AND s.net_asset > 0
                """), {"mc": main_code, "rd": report_date}).fetchall()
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


def fetch_stock_holdings_streak_sets(
    ts_code: str,
    source: str,
    max_end_date: date,
    *,
    limit_periods: int = 12,
    eng: Engine | None = None,
) -> list[tuple[date, set[str]]]:
    """Fetch trailing `limit_periods` distinct report dates' top-10 symbol sets (newest first)."""
    e = eng or get_readonly_engine()
    with e.connect() as c:
        dates = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT end_date
                FROM fund_stock_holding
                WHERE ts_code = :tc AND source = :src AND is_top10 = true AND end_date <= :md
                ORDER BY end_date DESC
                LIMIT :lim
            """), {"tc": ts_code, "src": source, "md": max_end_date, "lim": int(limit_periods)}).fetchall()
        ]
        if not dates:
            return []
        rows = c.execute(text("""
            SELECT end_date, symbol
            FROM fund_stock_holding
            WHERE ts_code = :tc AND source = :src AND is_top10 = true AND end_date = ANY(:dts)
        """), {"tc": ts_code, "src": source, "dts": dates}).fetchall()
    by_d: dict[date, set[str]] = {d: set() for d in dates}
    for ed, sym in rows:
        k = normalize_stock_key(sym)
        if k and ed in by_d:
            by_d[ed].add(k)
    return [(d, by_d[d]) for d in dates]


def fetch_latest_bond_holdings(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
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
    return _fetch_with_main_fallback(eng or get_readonly_engine(), sql, ts_code, main_code)


def fetch_bond_holdings_with_prev(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Fetch latest bond holdings + immediately preceding same-source period for QoQ diff."""
    sql = """
        WITH periods AS (
            SELECT end_date, source, ann_date,
                   ROW_NUMBER() OVER (ORDER BY end_date DESC, ann_date DESC NULLS LAST) AS rn
            FROM (
                SELECT DISTINCT end_date, source, ann_date
                FROM fund_bond_holding
                WHERE ts_code = :tc
            ) p
        ),
        latest AS (SELECT end_date, source, ann_date FROM periods WHERE rn = 1),
        prev AS (
            SELECT p.end_date, p.source, p.ann_date
            FROM periods p
            JOIN latest l ON p.source = l.source AND p.end_date < l.end_date
            ORDER BY p.end_date DESC, p.ann_date DESC NULLS LAST
            LIMIT 1
        ),
        picked AS (
            SELECT end_date, source, ann_date, 1 AS period_slot FROM latest
            UNION ALL
            SELECT end_date, source, ann_date, 2 AS period_slot FROM prev
        )
        SELECT pk.period_slot, b.end_date, b.ann_date, b.ann_date_est, b.rank,
               b.bond_code, b.bond_name, b.nav_ratio::float8 AS nav_ratio,
               b.mkv::float8 AS mkv, b.mkv_unit, b.source
        FROM fund_bond_holding b
        JOIN picked pk
          ON b.end_date = pk.end_date AND b.source = pk.source
         AND (b.ann_date IS NOT DISTINCT FROM pk.ann_date)
        WHERE b.ts_code = :tc
        ORDER BY pk.period_slot, b.rank NULLS LAST, b.nav_ratio DESC NULLS LAST
    """
    df, src_code = _fetch_with_main_fallback(eng or get_readonly_engine(), sql, ts_code, main_code)
    if df.empty:
        return df, pd.DataFrame(), src_code
    curr = df[df["period_slot"] == 1].drop(columns=["period_slot"]).head(20).reset_index(drop=True)
    prev = df[df["period_slot"] == 2].drop(columns=["period_slot"]).head(20).reset_index(drop=True)
    return curr, prev, src_code


def fetch_fund_holder_structure(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> tuple[pd.DataFrame, str]:
    """Fetch institutional / retail / internal holder ratio series (with `main_code` fallback)."""
    sql = """
        SELECT end_date, ann_date, ann_date_est,
               inst_ratio::float8 AS inst_ratio,
               retail_ratio::float8 AS retail_ratio,
               internal_ratio::float8 AS internal_ratio,
               total_share::float8 AS total_share,
               share_unit, source
        FROM fund_holder_structure
        WHERE ts_code = :tc
        ORDER BY end_date DESC, ann_date DESC NULLS LAST
        LIMIT 40
    """
    return _fetch_with_main_fallback(eng or get_readonly_engine(), sql, ts_code, main_code)


def fetch_group_scale_series(
    ts_code: str,
    *,
    main_code: str | None = None,
    eng: Engine | None = None,
) -> pd.DataFrame:
    """Fetch `fund_share_scale` (source='tushare') for the fund and all its `main_code` siblings."""
    e = eng or get_readonly_engine()
    if main_code:
        return query_df(e, """
            SELECT s.ts_code, s.end_date, s.ann_date, s.ann_date_est,
                   s.fd_share::float8 AS fd_share, s.share_unit,
                   s.net_asset::float8 AS net_asset, s.asset_unit
            FROM fund_share_scale s
            JOIN fund f ON f.ts_code = s.ts_code
            WHERE f.main_code = :mc AND s.source = 'tushare'
            ORDER BY s.end_date, s.ts_code
        """, {"mc": main_code})
    return query_df(e, """
        SELECT ts_code, end_date, ann_date, ann_date_est,
               fd_share::float8 AS fd_share, share_unit,
               net_asset::float8 AS net_asset, asset_unit
        FROM fund_share_scale
        WHERE ts_code = :tc AND source = 'tushare'
        ORDER BY end_date
    """, {"tc": ts_code})


def fetch_fund_managers(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
        SELECT name, person_key, person_key_inferred, gender, birth_year, edu,
               begin_date, end_date, ann_date, resume
        FROM fund_manager
        WHERE ts_code = :tc
        ORDER BY (CASE WHEN end_date IS NULL THEN 0 ELSE 1 END), begin_date DESC NULLS LAST, name
    """, {"tc": ts_code})


def fetch_fund_fees(ts_code: str, eng: Engine | None = None) -> pd.DataFrame:
    e = eng or get_readonly_engine()
    return query_df(e, """
        SELECT fee_type, cond_raw, cond_min::float8 AS cond_min, cond_max::float8 AS cond_max,
               cond_unit, rate::float8 AS rate, fixed_fee::float8 AS fixed_fee,
               raw_rate, source, fetched_at
        FROM fund_fee_schedule
        WHERE ts_code = :tc
        ORDER BY array_position(
            ARRAY['管理费','托管费','销售服务费','认购费','申购费_前端','申购费_后端','赎回费'], fee_type
        ) NULLS LAST, fee_type, source, cond_min NULLS FIRST, cond_raw
    """, {"tc": ts_code})


def fetch_sibling_fees_batch(
    ts_codes: Sequence[str],
    eng: Engine | None = None,
) -> tuple[dict[str, list[dict]], dict[str, tuple[float | None, float | None]]]:
    """Fetch fee schedules and fund-table m_fee/c_fee for a small list of sibling shares (<2ms)."""
    codes = [c for c in dict.fromkeys(ts_codes) if c]
    if not codes:
        return {}, {}
    e = eng or get_readonly_engine()
    fee_df = query_df(e, """
        SELECT id, ts_code, fee_type, cond_raw, cond_min::float8 AS cond_min,
               rate::float8 AS rate, fixed_fee::float8 AS fixed_fee, raw_rate, source
        FROM fund_fee_schedule
        WHERE ts_code = ANY(:codes)
        ORDER BY ts_code, fee_type, cond_min NULLS FIRST, id
    """, {"codes": codes})
    by_code: dict[str, list[dict]] = {c: [] for c in codes}
    if not fee_df.empty:
        for _, r in fee_df.iterrows():
            by_code.setdefault(str(r["ts_code"]), []).append({
                "id": int(r["id"]) if pd.notna(r.get("id")) else 0,
                "fee_type": r.get("fee_type"),
                "cond_raw": r.get("cond_raw"),
                "cond_min": float(r["cond_min"]) if pd.notna(r.get("cond_min")) else None,
                "rate": float(r["rate"]) if pd.notna(r.get("rate")) else None,
                "fixed_fee": float(r["fixed_fee"]) if pd.notna(r.get("fixed_fee")) else None,
                "raw_rate": r.get("raw_rate"),
                "source": r.get("source"),
            })
    basic_map: dict[str, tuple[float | None, float | None]] = {}
    with e.connect() as c:
        for tc, mf, cf in c.execute(
            text("SELECT ts_code, m_fee::float8, c_fee::float8 FROM fund WHERE ts_code = ANY(:codes)"),
            {"codes": codes},
        ).fetchall():
            basic_map[str(tc)] = (float(mf) if mf is not None else None, float(cf) if cf is not None else None)
    return by_code, basic_map


def fetch_fund_dq_issues(
    ts_code: str, *, limit: int = 500, eng: Engine | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Return `(detail_rows_df, exact_rule_summary_df, exact_total_count)` for one fund."""
    e = eng or get_readonly_engine()
    summary = query_df(e, """
        SELECT table_name, rule, resolved, count(*)::int AS issue_count
        FROM data_quality_issue
        WHERE ts_code = :tc
        GROUP BY table_name, rule, resolved
        ORDER BY issue_count DESC, table_name, rule
    """, {"tc": ts_code})
    total = int(summary["issue_count"].sum()) if not summary.empty else 0
    detail = query_df(e, """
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
    return query_df(e, """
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
