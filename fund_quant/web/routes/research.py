"""Read-only API routes for multi-fund comparison, holdings overlap, manager & stock drilldowns."""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from ...dashboard.repo import (
    fetch_compare_bundle,
    fetch_fund_profile,
    fetch_index_series,
    fetch_manager_drilldown,
    fetch_stock_holding_periods,
    fetch_stock_top10_holders,
    fetch_top10_stock_holding,
)
from ...dashboard.transforms import (
    MAX_COMPARE_FUNDS,
    WINDOW_LABELS,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_holdings_overlap,
    compute_money_7d_frame,
    compute_return_correlation_matrix,
    compute_top10_display_table,
    date_range_preset,
    merge_money_7d_frames,
    normalize_nav_series,
)
from ...domain import is_etf_feeder_name
from ..helpers import (
    _CACHE,
    VALID_NAV_TYPES,
    _clean_scalar,
    _df_records,
    _json_response,
    _norm_preset,
    _parse_bool,
    _parse_csv_param,
    _parse_date,
    _parse_int,
    _sanitize_code,
    resolve_snapshot,
)


async def api_compare(request: Request) -> Response:
    qp = request.query_params
    raw_codes = [_sanitize_code(c) for c in _parse_csv_param(qp.get("codes")) if _sanitize_code(c)]
    codes = clamp_compare_codes(raw_codes, max_funds=MAX_COMPARE_FUNDS)
    window = qp.get("window", "3y")
    if window not in WINDOW_LABELS:
        window = "3y"
    nav_type = qp.get("nav_type", "adj_nav")
    if nav_type not in VALID_NAV_TYPES:
        nav_type = "adj_nav"
    bmk_code = _sanitize_code(qp.get("benchmark", "")) if qp.get("benchmark") not in (None, "", "none", "不叠加") else ""
    preset = _norm_preset(qp.get("preset"), "近3年")
    common_start = _parse_bool(qp.get("common_start"), True)
    req_start = _parse_date(qp.get("start_date"))
    req_end = _parse_date(qp.get("end_date"))

    def _work():
        snap = resolve_snapshot(qp.get("snapshot_date"))
        if not codes:
            return {"codes": [], "snapshot_date": snap.isoformat(), "window": window, "all_money": False, "date_order_error": False}

        ck = ("cmp_bundle", tuple(codes), snap, window, nav_type)
        bundle = _CACHE.get_or_set(ck, lambda: fetch_compare_bundle(codes, snap, window, nav_type=nav_type), ttl=300)
        prof_df = bundle["profiles"]
        met_df = bundle["metrics"]
        nav_map = {tc: df[df["nav_date"] <= snap] for tc, df in bundle["nav_map"].items()}
        money_src_map = {tc: df[df["nav_date"] <= snap] for tc, df in bundle.get("money_src_map", {}).items()}
        money_yield_map = {tc: df[df["yield_date"] <= snap] for tc, df in bundle.get("money_yield_map", {}).items()}
        yr_df = bundle["yearly"]
        if not yr_df.empty:
            yr_df = yr_df[yr_df["end_date"] <= snap]

        all_money = bool(codes) and all((c in money_src_map or c in money_yield_map) for c in codes)
        has_money = any((c in money_src_map or c in money_yield_map) for c in codes)
        unrel_list = prof_df[prof_df["is_adj_unreliable"] == True]["ts_code"].tolist() if not prof_df.empty else []  # noqa: E712
        empty_nav = [c for c in codes if c not in nav_map or nav_map[c].empty]

        money_series: dict[str, Any] = {}
        norm_series: dict[str, Any] = {}
        dd_series: dict[str, Any] = {}
        correlation: dict[str, Any] | None = None
        eff_s = eff_e = None
        date_order_error = bool(preset == "自定义" and req_start and req_end and req_start > req_end)

        if all_money and not date_order_error:
            y7_map: dict[str, pd.DataFrame] = {}
            for c in codes:
                sdf = money_src_map.get(c)
                der_df = compute_money_7d_frame(sdf["nav_date"].tolist(), sdf["adj_nav_src"].tolist()) if (sdf is not None and not sdf.empty) else None
                ydf = merge_money_7d_frames(der_df, money_yield_map.get(c))
                if not ydf.empty:
                    y7_map[c] = ydf
            if y7_map:
                m_max = max(df["nav_date"].max() for df in y7_map.values())
                m_cut = date_range_preset(m_max, preset) if preset not in ("全部", "共同区间", "自定义") else req_start
                for c, ydf in y7_map.items():
                    yv = ydf[ydf["nav_date"] >= m_cut] if m_cut is not None else ydf
                    if req_end is not None and preset == "自定义":
                        yv = yv[yv["nav_date"] <= req_end]
                    if not yv.empty:
                        money_series[c] = {
                            "d": [d.isoformat() for d in yv["nav_date"].tolist()],
                            "y7": [round(float(x) * 100.0, 4) for x in yv["y7d"].tolist()],
                            "mean": round(float(yv["y7d"].mean()) * 100.0, 3),
                            "latest": round(float(yv["y7d"].iloc[-1]) * 100.0, 3),
                        }
                eff_s_list = [v["d"][0] for v in money_series.values() if v["d"]]
                eff_e_list = [v["d"][-1] for v in money_series.values() if v["d"]]
                eff_s = min(eff_s_list) if eff_s_list else None
                eff_e = max(eff_e_list) if eff_e_list else None
        elif not date_order_error:
            all_max = [df["nav_date"].max() for df in nav_map.values() if not df.empty]
            start_d: date | None = None
            end_d: date | None = None
            if preset == "自定义":
                start_d, end_d = req_start, min(req_end or snap, snap)
            elif preset not in ("共同区间", "全部") and all_max:
                start_d = date_range_preset(max(all_max), preset)

            series_in: dict[str, pd.DataFrame] = {c: nav_map[c] for c in codes if c in nav_map and not nav_map[c].empty}
            bmk_key = None
            if bmk_code and series_in:
                bdf = _CACHE.get_or_set(("idx_series", bmk_code), lambda: fetch_index_series(bmk_code), ttl=600)
                if not bdf.empty:
                    bdf = bdf[bdf["nav_date"] <= snap]
                if not bdf.empty:
                    bmk_key = f"BMK::{bmk_code}"
                    series_in[bmk_key] = bdf.rename(columns={"close": "nav"})
            norm_map, es, ee = normalize_nav_series(
                series_in, start_date=start_d, end_date=end_d, common_start=common_start, base=1.0,
            )
            eff_s = es.isoformat() if es else None
            eff_e = ee.isoformat() if ee else None
            fund_norm_only = {k: dfn for k, dfn in norm_map.items() if k in codes}
            if len(fund_norm_only) >= 2:
                correlation = compute_return_correlation_matrix(
                    fund_norm_only, [c for c in codes if c in fund_norm_only],
                    date_col="nav_date", val_col="nav", min_overlap=20,
                )
            for k, dfn in norm_map.items():
                if dfn.empty:
                    continue
                norm_series[k] = {
                    "d": [d.isoformat() for d in dfn["nav_date"].tolist()],
                    "norm": [round(float(x), 5) for x in dfn["norm"].tolist()],
                    "pct": [round(float(x) * 100.0, 3) for x in dfn["cum_return"].tolist()],
                    "last_pct": round(float(dfn["cum_return"].iloc[-1]) * 100.0, 3),
                    "is_benchmark": k == bmk_key,
                }
                if k in codes:
                    ddf, msum = compute_drawdown_curve(dfn["nav_date"].tolist(), dfn["nav"].tolist())
                    dd_series[k] = {
                        "d": [d.isoformat() for d in ddf["nav_date"].tolist()],
                        "dd": [round(float(x) * 100.0, 3) for x in ddf["drawdown"].tolist()],
                        "mdd": round(float(msum["max_drawdown"]) * 100.0, 3) if msum else None,
                    }

        return {
            "codes": codes, "clipped": len(raw_codes) > MAX_COMPARE_FUNDS,
            "snapshot_date": snap.isoformat(), "window": window, "nav_type": nav_type,
            "benchmark": bmk_code or None, "preset": preset, "common_start": common_start,
            "all_money": all_money, "has_money": has_money, "unreliable_codes": unrel_list,
            "empty_nav_codes": empty_nav, "date_order_error": date_order_error,
            "eff_start": eff_s, "eff_end": eff_e,
            "profiles": _df_records(prof_df), "metrics": _df_records(met_df),
            "normalized": norm_series, "drawdowns": dd_series, "correlation": correlation,
            "money_7d": money_series, "yearly": _df_records(yr_df),
        }

    return _json_response(await run_in_threadpool(_work))


async def api_compare_overlap(request: Request) -> Response:
    """Compute deterministic top-10 stock holding overlap across 2-5 compared funds."""
    qp = request.query_params
    raw_codes = [_sanitize_code(c) for c in _parse_csv_param(qp.get("codes")) if _sanitize_code(c)]
    codes = clamp_compare_codes(raw_codes, max_funds=MAX_COMPARE_FUNDS)

    def _work():
        if not codes:
            return {"codes": [], "fund_meta": {}, "count_matrix": [], "weight_matrix": [], "shared_stocks": []}

        def _compute():
            holdings_map: dict[str, list[dict[str, Any]]] = {}
            fund_meta: dict[str, dict[str, Any]] = {}
            for tc in codes:
                prof = _CACHE.get_or_set(("profile", tc), lambda _tc=tc: fetch_fund_profile(_tc), ttl=600)
                if not prof:
                    holdings_map[tc] = []
                    fund_meta[tc] = {"name": tc, "end_date": None, "count": 0, "suppressed": False}
                    continue
                mc = prof.get("main_code")
                p_df = _CACHE.get_or_set(("stk_periods", tc), lambda _tc=tc: fetch_stock_holding_periods(_tc), ttl=600)
                q_code = tc
                if p_df.empty and mc and mc != tc:
                    p_df = _CACHE.get_or_set(("stk_periods", mc), lambda _mc=mc: fetch_stock_holding_periods(_mc), ttl=600)
                    q_code = mc
                if p_df.empty:
                    holdings_map[tc] = []
                    fund_meta[tc] = {"name": prof.get("name") or tc, "end_date": None, "count": 0, "suppressed": False}
                    continue
                chosen = p_df.iloc[0]
                rd, src = chosen["end_date"], str(chosen["source"])
                ad = chosen["ann_date"] if pd.notna(chosen["ann_date"]) else None
                feeder_supp = (src == "tushare") and is_etf_feeder_name(prof.get("name"))
                raw_h, merged_na = fetch_top10_stock_holding(q_code, rd, src, ad, main_code=mc)
                disp_h, sum_pct, _ = compute_top10_display_table(raw_h, merged_net_asset=merged_na, fund_name=prof.get("name"))
                rows_list = [
                    {
                        "symbol": _clean_scalar(hr.get("symbol")),
                        "stock_name": _clean_scalar(hr.get("stock_name")),
                        "ratio_pct": None if feeder_supp else _clean_scalar(hr.get("calc_nav_pct")),
                    }
                    for _, hr in disp_h.iterrows()
                ]
                holdings_map[tc] = rows_list
                fund_meta[tc] = {
                    "name": prof.get("name") or tc, "end_date": rd.isoformat(), "source": src,
                    "count": len(rows_list), "sum_ratio_pct": _clean_scalar(sum_pct), "suppressed": bool(feeder_supp),
                }
            res = compute_holdings_overlap(holdings_map, codes)
            res["fund_meta"] = fund_meta
            return res

        return _CACHE.get_or_set(("cmp_overlap", tuple(codes)), _compute, ttl=600)

    return _json_response(await run_in_threadpool(_work))


async def api_manager_profile(request: Request) -> Response:
    qp = request.query_params
    pk = (qp.get("person_key") or "").strip()[:192] or None
    nm = (qp.get("name") or "").strip()[:64] or None
    if not pk and not nm:
        return _json_response({"error": "person_key or name is required"}, status_code=400)

    def _work():
        snap = resolve_snapshot(qp.get("snapshot_date"))
        return _CACHE.get_or_set(("mgr_profile", pk, nm, snap), lambda: fetch_manager_drilldown(pk, nm, snap), ttl=600)

    res = await run_in_threadpool(_work)
    return _json_response({"error": "Manager not found"}, status_code=404) if res is None else _json_response(res)


async def api_stock_holders(request: Request) -> Response:
    qp = request.query_params
    raw_sym = (qp.get("symbol") or "").strip()[:32]
    sym = _sanitize_code(raw_sym) or "".join(ch for ch in raw_sym if ch.isalnum() or ch == ".")[:16]
    if not sym:
        return _json_response({"error": "symbol is required"}, status_code=400)
    limit = _parse_int(qp.get("limit"), 80, lo=10, hi=200)

    def _work():
        snap = resolve_snapshot(qp.get("snapshot_date"))
        return _CACHE.get_or_set(("stock_holders", sym, snap, limit), lambda: fetch_stock_top10_holders(sym, snap, limit=limit), ttl=600)

    res = await run_in_threadpool(_work)
    return _json_response({"error": "Invalid symbol"}, status_code=400) if res is None else _json_response(res)
