"""Read-only screener, batch ETF stats & sparkline repository queries."""
from __future__ import annotations

from datetime import date, timedelta
import math
import re
from typing import Any, Sequence

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ...domain import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION, is_money_like_fund
from ..transforms import (
    ACTIVE_AGE_DAYS_SQL,
    build_screener_where_sql,
    compute_money_7d_frame,
    merge_money_7d_frames,
    resolve_sort_sql,
)
from .base import fetch_snapshot_meta, get_readonly_engine

MAX_SPARKLINE_CODES = 100
DEFAULT_SPARKLINE_POINTS = 32
_CODE_RE = re.compile(r"^[0-9A-Za-z._!-]+$")


def _sanitize_code(raw: str | None) -> str | None:
    s = (raw or "").strip().upper()
    return s if (s and len(s) <= 24 and _CODE_RE.match(s)) else None


def _downsample_floats(vals: Sequence[float], target: int = DEFAULT_SPARKLINE_POINTS, digits: int = 4) -> list[float]:
    n = len(vals)
    if n == 0:
        return []
    if n <= target:
        return [round(float(x), digits) for x in vals]
    idxs = np.linspace(0, n - 1, target, dtype=int)
    return [round(float(vals[i]), digits) for i in idxs]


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
        where_sql = (
            f"({where_sql}) AND NOT EXISTS "
            "(SELECT 1 FROM data_quality_issue q WHERE q.ts_code = f.ts_code AND q.rule = 'adj_unreliable')"
        )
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

    join_sql = """
        FROM fund f
        LEFT JOIN fund_metrics m
          ON m.ts_code = f.ts_code
         AND m.end_date = :ed
         AND m."window" = :win
         AND m.calc_version = :ver
    """
    count_sql = f"SELECT count(*)::bigint {join_sql} WHERE {where_sql}"
    data_sql = f"""
        SELECT f.ts_code, f.name, f.fund_type, f.invest_type, f.market, f.status,
               f.management, f.found_date, f.main_code,
               CASE WHEN f.found_date IS NOT NULL
                    THEN round(({ACTIVE_AGE_DAYS_SQL})::numeric / 365.25, 2)::float8
               END AS age_years,
               m.is_money_fund, m.is_complete, m.is_stale, m.as_of_nav_date,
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
               m.peer_rank, m.peer_count,
               m.peer_percentile::float8 AS peer_percentile,
               m.total_fee_rate_pct::float8 AS total_fee_rate_pct,
               m.sales_fee_known,
               m.top10_holding_ratio::float8 AS top10_holding_ratio,
               m.mgr_tenure_years::float8 AS mgr_tenure_years,
               m.scale_change_qoq::float8 AS scale_change_qoq,
               m.scale_change_yoy::float8 AS scale_change_yoy
        {join_sql}
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT :lim OFFSET :off
    """
    with e.connect() as c:
        total = int(c.execute(text(count_sql), base_params).scalar() or 0)
        res = c.execute(text(data_sql), {**base_params, "lim": int(limit), "off": int(offset)})
        df = pd.DataFrame(res.fetchall(), columns=list(res.keys()))
    return df, total


def fetch_etf_latest_stats_batch(
    ts_codes: Sequence[str],
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> dict[str, dict]:
    """Fetch latest premium/discount rate, close & 20-day avg turnover (k-yuan) for up to 100 exchange funds."""
    codes = list(dict.fromkeys(str(c).strip() for c in ts_codes if str(c).strip()))[:100]
    if not codes:
        return {}
    e = eng or get_readonly_engine()
    out: dict[str, dict] = {}
    with e.connect() as c:
        prows = c.execute(text("""
            SELECT q.ts_code, p.trade_date, p.close::float8 AS close, p.premium_rate::float8 AS premium_rate
            FROM unnest(CAST(:codes AS text[])) AS q(ts_code)
            LEFT JOIN LATERAL (
                SELECT trade_date, close, premium_rate
                FROM etf_premium_discount
                WHERE ts_code = q.ts_code AND calc_version = :ver
                ORDER BY trade_date DESC
                LIMIT 1
            ) p ON true
        """), {"codes": codes, "ver": calc_version}).fetchall()
        for tc, td, cl, pr in prows:
            if td is not None:
                out[str(tc)] = {
                    "etf_trade_date": td.isoformat(),
                    "etf_close": round(float(cl), 4) if cl is not None else None,
                    "etf_premium_rate": round(float(pr), 6) if pr is not None else None,
                    "etf_avg_amount_20d": None,
                }
        arows = c.execute(text("""
            SELECT q.ts_code, a.avg_amt
            FROM unnest(CAST(:codes AS text[])) AS q(ts_code)
            LEFT JOIN LATERAL (
                SELECT avg(sub.amount)::float8 AS avg_amt
                FROM (
                    SELECT amount
                    FROM etf_daily
                    WHERE ts_code = q.ts_code AND amount IS NOT NULL
                    ORDER BY trade_date DESC
                    LIMIT 20
                ) sub
            ) a ON true
        """), {"codes": codes}).fetchall()
        for tc, avg_amt in arows:
            if avg_amt is not None:
                entry = out.setdefault(str(tc), {
                    "etf_trade_date": None,
                    "etf_close": None,
                    "etf_premium_rate": None,
                    "etf_avg_amount_20d": None,
                })
                entry["etf_avg_amount_20d"] = round(float(avg_amt), 2)
    return out


def fetch_fund_sparklines(
    codes: Sequence[str],
    *,
    days: int = 365,
    points: int = DEFAULT_SPARKLINE_POINTS,
    anchor_date: date | None = None,
    eng: Engine | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch downsampled 1Y sparklines for up to 100 funds in at most 3 PK-indexed queries."""
    clean: list[str] = []
    seen: set[str] = set()
    for c in codes:
        sc = _sanitize_code(c)
        if sc and sc not in seen:
            seen.add(sc)
            clean.append(sc)
            if len(clean) >= MAX_SPARKLINE_CODES:
                break
    if not clean:
        return {}

    e = eng or get_readonly_engine()
    if anchor_date is None:
        meta = fetch_snapshot_meta(e)
        anchor_date = meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today()
    cutoff = anchor_date - timedelta(days=max(30, min(1825, days)))

    out: dict[str, dict[str, Any]] = {}
    with e.connect() as c:
        rows = c.execute(text("""
            SELECT ts_code, adj_nav::float8 AS v
            FROM fund_nav_adj
            WHERE ts_code = ANY(:codes)
              AND calc_version = :ver
              AND nav_date >= :cut
              AND adj_nav IS NOT NULL
            ORDER BY ts_code, nav_date
        """), {"codes": clean, "ver": DEFAULT_NAV_ADJ_VERSION, "cut": cutoff}).fetchall()

        buckets: dict[str, list[float]] = {}
        for tc, v in rows:
            if v is not None and math.isfinite(v) and v > 0:
                buckets.setdefault(str(tc), []).append(float(v))

        for tc, vals in buckets.items():
            if len(vals) >= 2:
                chg = (vals[-1] / vals[0] - 1.0) if vals[0] > 0 else None
                out[tc] = {
                    "kind": "nav",
                    "pts": _downsample_floats(vals, points, 4),
                    "chg": round(chg, 5) if chg is not None and math.isfinite(chg) else None,
                }

        missing = [tc for tc in clean if tc not in out]
        if missing:
            yrows = c.execute(text("""
                SELECT ts_code, yield_date, yield_7d_pct::float8 AS y7
                FROM fund_money_yield
                WHERE ts_code = ANY(:codes) AND yield_date >= :cut AND yield_7d_pct IS NOT NULL
                ORDER BY ts_code, yield_date
            """), {"codes": missing, "cut": cutoff}).fetchall()
            ybuckets: dict[str, list[tuple[date, float]]] = {}
            for tc, yd, y7 in yrows:
                if y7 is not None and math.isfinite(y7):
                    ybuckets.setdefault(str(tc), []).append((yd, float(y7)))

            mrows = c.execute(text("""
                SELECT n.ts_code, n.nav_date, n.adj_nav_src::float8 AS v, f.fund_type
                FROM fund_nav n
                JOIN fund f ON f.ts_code = n.ts_code
                WHERE n.ts_code = ANY(:codes) AND n.nav_date >= :cut AND n.adj_nav_src IS NOT NULL
                ORDER BY n.ts_code, n.nav_date
            """), {"codes": missing, "cut": cutoff - timedelta(days=200)}).fetchall()
            mbuckets: dict[str, tuple[str | None, list[date], list[float]]] = {}
            for tc, nd, v, ft in mrows:
                if v is not None and math.isfinite(v) and v > 0:
                    entry = mbuckets.get(str(tc))
                    if entry is None:
                        mbuckets[str(tc)] = (ft, [nd], [float(v)])
                    else:
                        entry[1].append(nd)
                        entry[2].append(float(v))

            for tc in missing:
                off_pts = ybuckets.get(tc)
                off_df = pd.DataFrame(off_pts, columns=["yield_date", "yield_7d_pct"]) if off_pts else None
                entry = mbuckets.get(tc)
                der_df = compute_money_7d_frame(entry[1], entry[2]) if (entry and is_money_like_fund(tc, entry[0])) else None
                if off_df is None and der_df is None:
                    continue
                ydf = merge_money_7d_frames(der_df, off_df)
                if len(ydf) >= 2:
                    yv = (ydf["y7d"].astype(float) * 100.0).tolist()[-250:]
                    out[tc] = {
                        "kind": "money",
                        "pts": _downsample_floats(yv, points, 3),
                        "chg": round(yv[-1] - yv[0], 4),
                        "latest": round(yv[-1], 3),
                    }
    return out


def fetch_fund_search_catalog(eng: Engine | None = None) -> list[tuple[str, str, str, str, str, str, str, str]]:
    """Return pre-lowercased fund catalog tuples for sub-5ms fuzzy search across all funds."""
    e = eng or get_readonly_engine()
    with e.connect() as c:
        rows = c.execute(text("""
            SELECT f.ts_code,
                   COALESCE(f.name, '') AS name,
                   COALESCE(f.management, '') AS management,
                   COALESCE(f.fund_type, '未知') AS fund_type,
                   COALESCE(f.market, '') AS market,
                   COALESCE(f.status, 'UNKNOWN') AS status
            FROM fund f
            ORDER BY (CASE WHEN f.status = 'L' THEN 0 WHEN f.status IS NULL THEN 1 ELSE 2 END), f.ts_code
        """)).fetchall()
    return [
        (
            str(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]),
            str(r[0]).lower(), f"{r[1]} {r[2]}".lower(),
        )
        for r in rows
    ]
