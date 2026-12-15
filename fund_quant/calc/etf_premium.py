"""Milestone 4 derived calculations & data quality checks.

Per HANDOFF §0.9, derived values live strictly outside raw source tables and carry `calc_version`:
- `etf_premium_discount`:
    `premium_rate = close / unit_nav - 1` (decimal ratio; e.g. 0.005 = +0.50% premium, -0.005 = -0.50% discount)
    `adj_close    = close * adj_factor`   (when `adj_factor IS NOT NULL`)
    `is_outlier   = |premium_rate| > 0.30` (retained verbatim, never dropped or modified)
"""
from __future__ import annotations

import logging
import time
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ..db import get_engine

log = logging.getLogger(__name__)

DEFAULT_CALC_VERSION = "v1"
PREMIUM_OUTLIER_THRESHOLD = Decimal("0.30")  # |premium_rate| > 30%
_Q8 = Decimal("0.00000001")
_Q6 = Decimal("0.000001")

M4_QUALITY_TABLES = ("index_daily", "risk_free_rate", "etf_daily", "etf_premium_discount")


def _to_dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, Decimal):
        return None if (v.is_nan() or v.is_infinite()) else v
    s = str(v).strip()
    if not s:
        return None
    d = Decimal(s)
    return None if (d.is_nan() or d.is_infinite()) else d


def compute_premium_discount_df(
    etf_df: pd.DataFrame,
    nav_df: pd.DataFrame,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    outlier_threshold: Decimal = PREMIUM_OUTLIER_THRESHOLD,
) -> pd.DataFrame:
    """Pure offline exact-Decimal calculation of exchange-fund premium/discount rate.

    Inputs:
        etf_df: columns `[ts_code, trade_date, close]` (optional `adj_factor`, `has_quote`).
        nav_df: columns `[ts_code, nav_date, unit_nav]`.
    Rows with missing or non-positive `close` or `unit_nav`, or `has_quote=False`, are skipped.
    """
    cols_out = [
        "ts_code", "trade_date", "calc_version", "close", "unit_nav",
        "premium_rate", "adj_close", "is_outlier",
    ]
    if etf_df.empty or nav_df.empty:
        return pd.DataFrame(columns=cols_out)

    e = etf_df.copy()
    if "has_quote" in e.columns:
        e = e[e["has_quote"].astype(bool)]
    n = nav_df[["ts_code", "nav_date", "unit_nav"]].copy().rename(columns={"nav_date": "trade_date"})
    joined = e.merge(n, on=["ts_code", "trade_date"], how="inner")
    if joined.empty:
        return pd.DataFrame(columns=cols_out)

    has_af = "adj_factor" in joined.columns
    recs: list[dict] = []
    for row in joined.itertuples(index=False):
        cl = _to_dec(getattr(row, "close"))
        un = _to_dec(getattr(row, "unit_nav"))
        if cl is None or un is None or cl <= 0 or un <= 0:
            continue
        raw_prem = (cl / un) - Decimal(1)
        prem = raw_prem.quantize(_Q8, rounding=ROUND_HALF_UP)
        af = _to_dec(getattr(row, "adj_factor")) if has_af else None
        adj_cl = (cl * af).quantize(_Q6, rounding=ROUND_HALF_UP) if (af is not None and af > 0) else None
        recs.append({
            "ts_code": str(getattr(row, "ts_code")),
            "trade_date": getattr(row, "trade_date"),
            "calc_version": calc_version,
            "close": cl.quantize(_Q6, rounding=ROUND_HALF_UP),
            "unit_nav": un.quantize(_Q6, rounding=ROUND_HALF_UP),
            "premium_rate": prem,
            "adj_close": adj_cl,
            "is_outlier": abs(raw_prem) > outlier_threshold,
        })
    if not recs:
        return pd.DataFrame(columns=cols_out)
    return (
        pd.DataFrame(recs)[cols_out]
        .drop_duplicates(["ts_code", "trade_date", "calc_version"], keep="last")
        .sort_values(["ts_code", "trade_date"])
        .reset_index(drop=True)
    )


def calculate_etf_premium_discount(
    *,
    codes: Iterable[str] | None = None,
    min_date: date | None = None,
    calc_version: str = DEFAULT_CALC_VERSION,
    outlier_threshold: Decimal = PREMIUM_OUTLIER_THRESHOLD,
    batch_size: int = 200,
    engine: Engine | None = None,
) -> dict:
    """Compute & upsert `etf_premium_discount` in batched exact PostgreSQL NUMERIC transactions.

    Joins `etf_daily` against `fund_nav` by `(ts_code, trade_date)` using the `(ts_code, nav_date)`
    primary key per batch of `batch_size` funds, avoiding full-table scan on 38.9M `fund_nav` rows.
    When `min_date` is provided (M7 daily incremental mode), filters via `ix_etf_daily_trade_date`
    in a single fast atomic transaction (<1s for 5 recent days).
    """
    t0 = time.time()
    eng = engine or get_engine()

    def prune_invalid_inputs(conn, scope: str, params: dict) -> int:
        result = conn.execute(text(f"""
            DELETE FROM etf_premium_discount p
            WHERE p.calc_version = :ver AND {scope}
              AND (
                SELECT 1
                FROM etf_daily e
                JOIN fund_nav n ON n.ts_code = e.ts_code AND n.nav_date = e.trade_date
                WHERE e.ts_code = p.ts_code AND e.trade_date = p.trade_date
                  AND e.has_quote AND e.close > 0 AND n.unit_nav > 0
                LIMIT 1
              ) IS NULL
        """), params)
        return max(0, result.rowcount)

    def build_upsert_sql(extra_where: str = ""):
        return text(f"""
            INSERT INTO etf_premium_discount (
                ts_code, trade_date, calc_version, close, unit_nav,
                premium_rate, adj_close, is_outlier, calculated_at
            )
            SELECT
                e.ts_code,
                e.trade_date,
                :ver AS calc_version,
                e.close,
                n.unit_nav,
                round((e.close / n.unit_nav) - 1, 8) AS premium_rate,
                CASE WHEN e.adj_factor IS NOT NULL AND e.adj_factor > 0
                     THEN round(e.close * e.adj_factor, 6)
                     ELSE NULL END AS adj_close,
                (abs((e.close / n.unit_nav) - 1) > :thr) AS is_outlier,
                now() AS calculated_at
            FROM etf_daily e
            JOIN fund_nav n
              ON n.ts_code = e.ts_code
             AND n.nav_date = e.trade_date
            WHERE {extra_where}
              e.trade_date >= :min_d
              AND e.has_quote = true
              AND e.close IS NOT NULL AND e.close > 0
              AND n.unit_nav IS NOT NULL AND n.unit_nav > 0
            ON CONFLICT (ts_code, trade_date, calc_version) DO UPDATE SET
                close         = EXCLUDED.close,
                unit_nav      = EXCLUDED.unit_nav,
                premium_rate  = EXCLUDED.premium_rate,
                adj_close     = EXCLUDED.adj_close,
                is_outlier    = EXCLUDED.is_outlier,
                calculated_at = now()
        """)

    if min_date is not None and codes is None:
        inc_sql = build_upsert_sql()
        with eng.begin() as c:
            params = {"ver": calc_version, "thr": outlier_threshold, "min_d": min_date}
            rows_removed = prune_invalid_inputs(c, "p.trade_date >= :min_d", params)
            res = c.execute(inc_sql, params)
            total_upserted = max(0, int(res.rowcount or 0))
        summary = {
            "calc_version": calc_version,
            "min_date": min_date.isoformat(),
            "outlier_threshold": str(outlier_threshold),
            "rows_upserted": total_upserted,
            "rows_removed": rows_removed,
            "elapsed_s": round(time.time() - t0, 2),
        }
        log.info("calculate_etf_premium_discount (incremental) done: %s", summary)
        return summary

    if codes is None:
        with eng.connect() as c:
            code_list = [
                r[0] for r in c.execute(
                    text("""
                        SELECT ts_code FROM etf_daily WHERE has_quote
                        UNION SELECT ts_code FROM etf_premium_discount WHERE calc_version = :ver
                        ORDER BY ts_code
                    """), {"ver": calc_version}
                ).fetchall()
            ]
    else:
        code_list = sorted({str(x).strip() for x in codes if str(x).strip()})

    upsert_sql = build_upsert_sql("e.ts_code = ANY(:codes) AND")

    total_upserted = 0
    rows_removed = 0
    for start in range(0, len(code_list), batch_size):
        batch = code_list[start:start + batch_size]
        with eng.begin() as c:
            params = {
                "ver": calc_version, "thr": outlier_threshold,
                "codes": batch, "min_d": min_date or date.min,
            }
            rows_removed += prune_invalid_inputs(
                c, "p.ts_code = ANY(:codes) AND p.trade_date >= :min_d", params,
            )
            res = c.execute(upsert_sql, params)
            total_upserted += max(0, int(res.rowcount or 0))
        done = min(start + batch_size, len(code_list))
        if done % 600 == 0 or done == len(code_list):
            log.info(
                "calculate_etf_premium_discount progress %d/%d funds | rows=%d (%.1fs)",
                done, len(code_list), total_upserted, time.time() - t0,
            )

    with eng.connect() as c:
        row = c.execute(
            text("""
                SELECT count(*) AS total_rows,
                       count(DISTINCT ts_code) AS total_funds,
                       count(*) FILTER (WHERE is_outlier) AS outlier_rows,
                       count(DISTINCT ts_code) FILTER (WHERE is_outlier) AS outlier_funds
                FROM etf_premium_discount
                WHERE calc_version = :ver
            """),
            {"ver": calc_version},
        ).one()

    summary = {
        "calc_version": calc_version,
        "outlier_threshold": str(outlier_threshold),
        "input_funds": len(code_list),
        "rows_upserted": total_upserted,
        "rows_removed": rows_removed,
        "total_rows": int(row.total_rows),
        "total_funds": int(row.total_funds),
        "outlier_rows": int(row.outlier_rows),
        "outlier_funds": int(row.outlier_funds),
        "elapsed_s": round(time.time() - t0, 1),
    }
    log.info("calculate_etf_premium_discount done: %s", summary)
    return summary


def validate_m4_quality(
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    engine: Engine | None = None,
) -> dict:
    """Idempotently record M4 data-quality findings into `data_quality_issue`.

    Replaces only prior M4 rows (`table_name IN M4_QUALITY_TABLES`); never touches M1–M3 issues.
    """
    eng = engine or get_engine()
    issues: list[dict] = []

    with eng.connect() as c:
        # 1. Exchange-listed active funds (`market='E', status='L'`) with 0 quote rows in etf_daily
        no_quote_live = c.execute(text("""
            SELECT f.ts_code, f.name, f.fund_type, f.list_date
            FROM fund f
            LEFT JOIN (
                SELECT DISTINCT ts_code FROM etf_daily WHERE has_quote
            ) e ON e.ts_code = f.ts_code
            WHERE f.market = 'E' AND f.status = 'L' AND e.ts_code IS NULL
            ORDER BY f.ts_code
        """)).fetchall()
        for tc, nm, ft, ld in no_quote_live:
            issues.append({
                "table_name": "etf_daily", "ts_code": tc, "date": ld,
                "rule": "etf_live_no_quote",
                "detail": f"name={nm}, fund_type={ft}, list_date={ld}",
            })

        # 2. Extreme OHLC / non-positive close checks in etf_daily (summary per fund)
        bad_etf_bar = c.execute(text("""
            SELECT ts_code, count(*) AS cnt, min(trade_date) AS d0, max(trade_date) AS d1
            FROM etf_daily
            WHERE has_quote
              AND (close <= 0 OR (high IS NOT NULL AND low IS NOT NULL AND high < low))
            GROUP BY ts_code ORDER BY ts_code
        """)).fetchall()
        for tc, cnt, d0, d1 in bad_etf_bar:
            issues.append({
                "table_name": "etf_daily", "ts_code": tc, "date": d0,
                "rule": "etf_invalid_ohlc",
                "detail": f"rows={cnt}, range={d0}..{d1}",
            })

        # 3. Quote days missing adj_factor (summary per fund)
        miss_af = c.execute(text("""
            SELECT ts_code, count(*) AS cnt, min(trade_date) AS d0, max(trade_date) AS d1
            FROM etf_daily
            WHERE has_quote AND adj_factor IS NULL
            GROUP BY ts_code ORDER BY ts_code
        """)).fetchall()
        for tc, cnt, d0, d1 in miss_af:
            issues.append({
                "table_name": "etf_daily", "ts_code": tc, "date": d0,
                "rule": "etf_quote_missing_adj_factor",
                "detail": f"rows={cnt}, range={d0}..{d1}",
            })

        # 4. index_daily invalid OHLC / non-positive close
        bad_idx_bar = c.execute(text("""
            SELECT ts_code, count(*) AS cnt, min(trade_date) AS d0, max(trade_date) AS d1
            FROM index_daily
            WHERE close IS NULL OR close <= 0
               OR (high IS NOT NULL AND low IS NOT NULL AND high < low)
            GROUP BY ts_code ORDER BY ts_code
        """)).fetchall()
        for tc, cnt, d0, d1 in bad_idx_bar:
            issues.append({
                "table_name": "index_daily", "ts_code": tc, "date": d0,
                "rule": "index_invalid_ohlc",
                "detail": f"rows={cnt}, range={d0}..{d1}",
            })

        # 4b. Domestic index_daily missing exchange open dates (SSE for .SH/.CSI/CBOND, SZSE for .SZ)
        miss_idx_rows = c.execute(text("""
            WITH dom AS (
                SELECT d.ts_code,
                       CASE WHEN d.ts_code LIKE '%.SZ' THEN 'SZSE' ELSE 'SSE' END AS exch,
                       min(d.trade_date) AS d0,
                       max(d.trade_date) AS d1
                FROM index_daily d
                JOIN index_basic b ON b.ts_code = d.ts_code
                WHERE b.market IN ('SSE', 'SZSE', 'CSI', 'CBOND')
                GROUP BY d.ts_code
            ),
            miss AS (
                SELECT dom.ts_code, dom.exch, tc.cal_date
                FROM dom
                JOIN trade_calendar tc
                  ON tc.exchange = dom.exch
                 AND tc.is_open = true
                 AND tc.cal_date BETWEEN dom.d0 AND dom.d1
                WHERE NOT EXISTS (
                    SELECT 1 FROM index_daily d
                    WHERE d.ts_code = dom.ts_code AND d.trade_date = tc.cal_date
                )
            )
            SELECT ts_code, exch, count(*) AS cnt, min(cal_date) AS first_d, max(cal_date) AS last_d
            FROM miss
            GROUP BY ts_code, exch
            ORDER BY ts_code
        """)).fetchall()
        for tc, exch, cnt, d0, d1 in miss_idx_rows:
            issues.append({
                "table_name": "index_daily", "ts_code": tc, "date": d1,
                "rule": "index_missing_trade_date",
                "detail": f"exchange={exch}, missing_days={cnt}, first={d0}, last={d1}",
            })

        # 4c. Post-reform monthly LPR missing months (since 2019-08 through latest observed month)
        lpr_miss = c.execute(text("""
            WITH bounds AS (
                SELECT date_trunc('month', max(rate_date))::date AS max_m
                FROM risk_free_rate WHERE rate_type = 'lpr' AND tenor = '1y'
            ),
            months AS (
                SELECT d::date AS m_start
                FROM bounds, generate_series('2019-08-01'::date, bounds.max_m, interval '1 month') d
                WHERE bounds.max_m IS NOT NULL
            ),
            have AS (
                SELECT DISTINCT date_trunc('month', rate_date)::date AS m_start
                FROM risk_free_rate
                WHERE rate_type = 'lpr' AND tenor = '1y' AND rate_date >= '2019-08-01'
            )
            SELECT m.m_start FROM months m
            LEFT JOIN have h USING (m_start)
            WHERE h.m_start IS NULL
            ORDER BY 1
        """)).fetchall()
        for (m_start,) in lpr_miss:
            issues.append({
                "table_name": "risk_free_rate", "ts_code": "LPR_1Y", "date": m_start,
                "rule": "lpr_missing_month",
                "detail": f"missing_month={m_start.strftime('%Y-%m')} (upstream Tushare shibor_lpr gap)",
            })

        # 5. etf_premium_discount extreme outliers (|premium_rate| > 30%), summarized per fund
        #    Separate potential 100x par-value scale mismatches (median ratio > 50 or < 0.02, e.g. money ETFs)
        prem_out = c.execute(text("""
            SELECT p.ts_code,
                   f.fund_type,
                   count(*) AS out_rows,
                   min(p.trade_date) AS d0,
                   max(p.trade_date) AS d1,
                   min(p.premium_rate) AS min_pr,
                   max(p.premium_rate) AS max_pr,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY (p.close / p.unit_nav)::float8) AS med_ratio
            FROM etf_premium_discount p
            LEFT JOIN fund f ON f.ts_code = p.ts_code
            WHERE p.calc_version = :ver AND p.is_outlier = true
            GROUP BY p.ts_code, f.fund_type
            ORDER BY p.ts_code
        """), {"ver": calc_version}).fetchall()
        scale_mismatch_cnt = 0
        prem_outlier_cnt = 0
        for tc, ft, cnt, d0, d1, mn, mx, med in prem_out:
            is_scale = med is not None and (med >= 50.0 or med <= 0.02)
            rule = "etf_nav_par_scale_mismatch" if is_scale else "etf_premium_outlier"
            if is_scale:
                scale_mismatch_cnt += 1
            else:
                prem_outlier_cnt += 1
            issues.append({
                "table_name": "etf_premium_discount", "ts_code": tc, "date": d0,
                "rule": rule,
                "detail": (
                    f"calc_version={calc_version}, fund_type={ft}, outlier_rows={cnt}, "
                    f"range={d0}..{d1}, min_pr={mn}, max_pr={mx}, med_close_over_nav={med:.4f}"
                ),
            })

    with eng.begin() as c:
        deleted = c.execute(
            text("DELETE FROM data_quality_issue WHERE table_name = ANY(:tbls)"),
            {"tbls": list(M4_QUALITY_TABLES)},
        ).rowcount
        if issues:
            c.execute(
                text("""
                    INSERT INTO data_quality_issue (table_name, ts_code, date, rule, detail)
                    VALUES (:table_name, :ts_code, :date, :rule, :detail)
                """),
                issues,
            )

    summary = {
        "deleted_prior_m4_issues": int(deleted or 0),
        "inserted_issues": len(issues),
        "etf_live_no_quote": len(no_quote_live),
        "etf_invalid_ohlc": len(bad_etf_bar),
        "etf_quote_missing_adj_factor": len(miss_af),
        "index_invalid_ohlc": len(bad_idx_bar),
        "index_missing_trade_date_codes": len(miss_idx_rows),
        "lpr_missing_months": len(lpr_miss),
        "etf_nav_par_scale_mismatch_funds": scale_mismatch_cnt,
        "etf_premium_outlier_funds": prem_outlier_cnt,
    }
    log.info("validate_m4_quality done: %s", summary)
    return summary
