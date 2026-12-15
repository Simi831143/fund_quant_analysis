"""Read-only API routes for metadata, command search, screener, sparklines & CSV export."""
from __future__ import annotations

from datetime import date
import math
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from ...dashboard.repo import (
    DEFAULT_SPARKLINE_POINTS,
    MAX_SPARKLINE_CODES,
    fetch_etf_latest_stats_batch,
    fetch_fund_sparklines,
    fetch_index_catalog,
    fetch_screener_page,
)
from ...dashboard.transforms import (
    MARKET_LABELS,
    MAX_COMPARE_FUNDS,
    QUICK_LENSES,
    SCREENER_SORT_COLUMNS,
    SORT_FIELD_LABELS,
    STATUS_LABELS,
    WINDOW_LABELS,
)
from ...domain import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION, MONEY_FUND_TYPES, is_money_like_fund
from ..helpers import (
    _CACHE,
    COMPARE_PRESETS,
    GLOSSARY_ITEMS,
    _df_records,
    _json_response,
    _parse_bool,
    _parse_csv_param,
    _parse_date,
    _parse_float,
    _parse_int,
    _sanitize_code,
    cached_snapshot_meta,
    search_funds_fast,
    search_managers_fast,
    search_stocks_fast,
)


async def api_meta(request: Request) -> Response:
    def _work():
        meta = cached_snapshot_meta()
        idx_df = _CACHE.get_or_set("index_catalog", fetch_index_catalog, ttl=600)
        lenses = [
            {"name": k, "config": {ck: list(cv) if isinstance(cv, tuple) else cv for ck, cv in v.items()}}
            for k, v in QUICK_LENSES.items()
        ]
        return {
            "snapshot_dates": [d.isoformat() for d in meta["snapshot_dates"]],
            "latest_snapshot": meta["snapshot_dates"][0].isoformat() if meta["snapshot_dates"] else None,
            "fund_types": meta["fund_types"],
            "calc_version": DEFAULT_CALC_VERSION,
            "nav_adj_version": DEFAULT_NAV_ADJ_VERSION,
            "max_compare_funds": MAX_COMPARE_FUNDS,
            "indices": _df_records(idx_df),
            "quick_lenses": lenses,
            "window_labels": WINDOW_LABELS,
            "sort_fields": [{"key": k, "label": v} for k, v in SORT_FIELD_LABELS.items()],
            "market_labels": MARKET_LABELS,
            "status_labels": STATUS_LABELS,
            "compare_presets": COMPARE_PRESETS,
            "glossary": GLOSSARY_ITEMS,
        }

    return _json_response(await run_in_threadpool(_work), cache_max_age=60)


async def api_search(request: Request) -> Response:
    qp = request.query_params
    q = qp.get("q", "")
    limit = _parse_int(qp.get("limit"), 20, lo=1, hi=50)
    include_delisted = _parse_bool(qp.get("include_delisted"), True)
    include_entities = _parse_bool(qp.get("entities"), True)

    def _work():
        items = search_funds_fast(q, limit=limit, include_delisted=include_delisted)
        managers = search_managers_fast(q, limit=5) if (include_entities and q.strip()) else []
        stock_rep, stocks = search_stocks_fast(q, limit=5) if (include_entities and q.strip()) else (None, [])
        return {
            "query": q,
            "items": items,
            "managers": managers,
            "stocks": stocks,
            "stock_report_date": stock_rep,
        }

    return _json_response(await run_in_threadpool(_work))


def _extract_screener_kwargs(qp, latest_snap: date) -> tuple[dict[str, Any], int, int]:
    snap_date = _parse_date(qp.get("snapshot_date")) or latest_snap
    window = qp.get("window", "1y")
    if window not in WINDOW_LABELS:
        window = "1y"
    sort_by = qp.get("sort_by", "latest_net_asset")
    if sort_by not in SCREENER_SORT_COLUMNS:
        sort_by = "latest_net_asset"
    ascending = qp.get("sort_dir", "desc").lower() == "asc"
    page_size = _parse_int(qp.get("page_size"), 50, lo=10, hi=200)
    page = _parse_int(qp.get("page"), 1, lo=1, hi=10000)

    raw_codes = [_sanitize_code(c) for c in _parse_csv_param(qp.get("codes")) if _sanitize_code(c)]
    ts_codes = tuple(dict.fromkeys(raw_codes))[:200]
    in_watchlist = bool(ts_codes)

    kw = dict(
        snapshot_date=snap_date,
        window=window,
        search=(qp.get("search") or "").strip(),
        ts_codes=ts_codes,
        fund_types=tuple(_parse_csv_param(qp.get("fund_types"))),
        markets=tuple(m for m in _parse_csv_param(qp.get("markets")) if m in ("O", "E")),
        include_delisted=_parse_bool(qp.get("include_delisted"), in_watchlist),
        include_unknown_status=_parse_bool(qp.get("include_unknown_status"), in_watchlist),
        main_share_only=_parse_bool(qp.get("main_share_only"), False),
        only_complete=_parse_bool(qp.get("only_complete"), False),
        exclude_unreliable=_parse_bool(qp.get("exclude_unreliable"), not in_watchlist),
        min_scale_yi=_parse_float(qp.get("min_scale_yi")),
        max_scale_yi=_parse_float(qp.get("max_scale_yi")),
        min_age_years=_parse_float(qp.get("min_age_years")),
        max_age_years=_parse_float(qp.get("max_age_years")),
        min_return_pct=_parse_float(qp.get("min_return_pct")),
        max_return_pct=_parse_float(qp.get("max_return_pct")),
        min_ann_return_pct=_parse_float(qp.get("min_ann_return_pct")),
        max_drawdown_pct=_parse_float(qp.get("max_drawdown_pct")),
        min_sharpe=_parse_float(qp.get("min_sharpe")),
        max_fee_pct=_parse_float(qp.get("max_fee_pct")),
        min_mgr_tenure=_parse_float(qp.get("min_mgr_tenure")),
        max_peer_pct=_parse_float(qp.get("max_peer_pct")),
        sort_by=sort_by,
        ascending=ascending,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return kw, page, page_size


async def api_screener(request: Request) -> Response:
    qp = request.query_params

    def _work():
        meta = cached_snapshot_meta()
        if not meta["snapshot_dates"]:
            return {"total": 0, "page": 1, "max_page": 1, "page_size": 50, "items": [], "snapshot_date": None, "window": "1y", "is_money_only": False}
        kw, page, page_size = _extract_screener_kwargs(qp, meta["snapshot_dates"][0])
        cache_key = ("screener", tuple(sorted(kw.items())))
        df, total = _CACHE.get_or_set(cache_key, lambda: fetch_screener_page(**kw), ttl=180)
        max_page = max(1, math.ceil(total / page_size))
        if page > max_page and total > 0:
            page = 1
            kw2 = {**kw, "offset": 0}
            df, total = _CACHE.get_or_set(("screener", tuple(sorted(kw2.items()))), lambda: fetch_screener_page(**kw2), ttl=180)
        fts = set(kw["fund_types"])
        is_money_only = bool(fts) and fts.issubset(MONEY_FUND_TYPES)
        items = _df_records(df)
        exch_codes = [str(it["ts_code"]) for it in items if it.get("market") == "E" and it.get("ts_code")]
        etf_stats_map: dict[str, dict] = {}
        if exch_codes:
            etf_stats_map = _CACHE.get_or_set(("etf_stats", tuple(exch_codes)), lambda: fetch_etf_latest_stats_batch(exch_codes), ttl=300)
        for it in items:
            tc_s = str(it.get("ts_code") or "")
            it["is_money_like"] = is_money_like_fund(tc_s, it.get("fund_type"))
            est = etf_stats_map.get(tc_s)
            if est:
                it.update(est)
            else:
                it["etf_trade_date"] = None
                it["etf_close"] = None
                it["etf_premium_rate"] = None
                it["etf_avg_amount_20d"] = None
        return {
            "total": int(total),
            "page": page,
            "max_page": max_page,
            "page_size": page_size,
            "snapshot_date": kw["snapshot_date"].isoformat(),
            "window": kw["window"],
            "sort_by": kw["sort_by"],
            "sort_dir": "asc" if kw["ascending"] else "desc",
            "is_money_only": is_money_only,
            "items": items,
        }

    return _json_response(await run_in_threadpool(_work))


async def api_sparklines(request: Request) -> Response:
    codes = _parse_csv_param(request.query_params.get("codes"))
    days = _parse_int(request.query_params.get("days"), 365, lo=30, hi=1825)
    points = _parse_int(request.query_params.get("points"), DEFAULT_SPARKLINE_POINTS, lo=10, hi=64)

    def _work():
        clean = tuple(list(dict.fromkeys(_sanitize_code(c) for c in codes if _sanitize_code(c)))[:MAX_SPARKLINE_CODES])
        if not clean:
            return {"series": {}}
        meta = cached_snapshot_meta()
        anchor = meta["snapshot_dates"][0] if meta["snapshot_dates"] else date.today()
        ck = ("sparklines", clean, days, points, anchor)
        data = _CACHE.get_or_set(ck, lambda: fetch_fund_sparklines(clean, days=days, points=points, anchor_date=anchor), ttl=600)
        return {"series": data}

    return _json_response(await run_in_threadpool(_work), cache_max_age=120)


async def api_export_screener_csv(request: Request) -> Response:
    qp = request.query_params

    def _work():
        meta = cached_snapshot_meta()
        if not meta["snapshot_dates"]:
            return b"", "fund_screener_empty.csv"
        kw, page, _ = _extract_screener_kwargs(qp, meta["snapshot_dates"][0])
        df, _ = fetch_screener_page(**kw)
        csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
        fname = f"finbase_screener_{kw['snapshot_date']}_{kw['window']}_p{page}.csv"
        return csv_bytes, fname

    data, fname = await run_in_threadpool(_work)
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
