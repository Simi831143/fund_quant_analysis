"""Read-only API routes for single-fund overview, series, holdings, scale/managers & fees/DQ."""
from __future__ import annotations

import csv
from datetime import date, timedelta
import io
import math
from typing import Any

import numpy as np
import pandas as pd
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from ...dashboard.detail_math import (
    build_nav_history_rows,
    compute_bond_holdings_diff,
    compute_manager_tenure_returns,
    compute_ordinary_dca_returns,
    enrich_dividends_with_100k_est,
    manager_stint_key,
)
from ...dashboard.repo import (
    fetch_asset_allocation,
    fetch_bond_holdings_with_prev,
    fetch_etf_premium_series,
    fetch_fund_dq_issues,
    fetch_fund_events,
    fetch_fund_fees,
    fetch_fund_holder_structure,
    fetch_fund_lineage_and_history,
    fetch_fund_managers,
    fetch_fund_metrics_all_windows,
    fetch_fund_nav_series,
    fetch_fund_profile,
    fetch_fund_yearly_returns,
    fetch_group_scale_series,
    fetch_index_series,
    fetch_industry_allocation,
    fetch_money_yield_series,
    fetch_peer_group_window_averages,
    fetch_sibling_fees_batch,
    fetch_stock_holding_periods,
    fetch_stock_holdings_streak_sets,
    fetch_top10_stock_holding,
)
from ...dashboard.transforms import (
    compute_drawdown_curve,
    compute_merged_scale_series,
    compute_money_7d_frame,
    compute_rolling_1y_return,
    compute_top10_display_table,
    compute_top10_period_diff,
    deduplicate_allocation_sources,
    m5_aligned_preset_start,
    merge_money_7d_frames,
    prepare_industry_area_frame,
    prepare_manager_timeline,
    slice_nav_anchored,
    summarize_fee_and_ac_breakeven,
)
from ...domain import is_etf_feeder_name, is_money_like_fund
from ..helpers import (
    _CACHE,
    VALID_NAV_TYPES,
    _clean_scalar,
    _df_records,
    _json_response,
    _norm_preset,
    _parse_date,
    _parse_int,
    _sanitize_code,
    resolve_snapshot,
)


def _pivot_stacked(df_in: pd.DataFrame, cat_col: str, val_col: str) -> dict[str, Any]:
    if df_in.empty:
        return {"dates": [], "series": []}
    piv = df_in.pivot_table(index="end_date", columns=cat_col, values=val_col, aggfunc="sum").fillna(0.0).sort_index()
    means = piv.mean(axis=0).sort_values(ascending=False)
    tail_cats = ("其他", "其他行业", "其他资产")
    cols = [c for c in means.index if c not in tail_cats] + [c for c in means.index if c in tail_cats]
    return {
        "dates": [d.isoformat() for d in piv.index.tolist()],
        "series": [{"name": str(col), "values": [round(float(x), 2) for x in piv[col].tolist()]} for col in cols],
    }


def _build_money_7d_merged(tc: str, nav_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return `(merged_7d_df, raw_official_money_df)` reusing `_CACHE`."""
    derived_ydf = None
    if not nav_df.empty and "adj_nav_src" in nav_df.columns:
        sub_m = nav_df.dropna(subset=["adj_nav_src"])
        if not sub_m.empty:
            derived_ydf = compute_money_7d_frame(sub_m["nav_date"].tolist(), sub_m["adj_nav_src"].tolist())
    my_df = _CACHE.get_or_set(("money_yield", tc), lambda: fetch_money_yield_series(tc), ttl=600)
    return merge_money_7d_frames(derived_ydf, my_df), my_df


def _get_cached_nav_history_rows(tc: str, prof: dict[str, Any]) -> list[dict]:
    """Build & cache reverse-chronological historical NAV (or money-7d) rows for one fund."""
    is_money = is_money_like_fund(tc, prof.get("fund_type"))
    is_unrel = bool(prof.get("is_adj_unreliable"))

    def _build() -> list[dict]:
        nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)
        if is_money:
            my_df = _CACHE.get_or_set(("money_yield", tc), lambda: fetch_money_yield_series(tc), ttl=600)
            return build_nav_history_rows(nav_df, money_df=my_df, is_money=True)
        divs, splits = _CACHE.get_or_set(("events", tc), lambda: fetch_fund_events(tc), ttl=600)
        return build_nav_history_rows(
            nav_df, divs_df=divs, splits_df=splits, is_money=False, is_adj_unreliable=is_unrel,
        )

    return _CACHE.get_or_set(("nav_hist_rows", tc), _build, ttl=600)


async def api_fund_overview(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params

    def _work():
        snap = resolve_snapshot(qp.get("snapshot_date"))
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        is_unrel = bool(prof.get("is_adj_unreliable"))
        close_d = prof.get("delist_date") or prof.get("due_date") if prof.get("status") == "D" else None
        mdf = _CACHE.get_or_set(("metrics_all", tc, snap), lambda: fetch_fund_metrics_all_windows(tc, snap), ttl=300)
        yr_df = _CACHE.get_or_set(("yearly", tc), lambda: fetch_fund_yearly_returns([tc]), ttl=600)
        divs, splits = _CACHE.get_or_set(("events", tc), lambda: fetch_fund_events(tc), ttl=600)
        mgr_df = _CACHE.get_or_set(("managers", tc), lambda: fetch_fund_managers(tc), ttl=600)
        nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)
        peer_avgs_all = _CACHE.get_or_set(("peer_avgs", snap), lambda: fetch_peer_group_window_averages(snap), ttl=600)

        m7d_df = pd.DataFrame()
        latest_daily: dict[str, Any] | None = None
        if is_money:
            m7d_df, my_df = _build_money_7d_merged(tc, nav_df)
            hist_rows = _get_cached_nav_history_rows(tc, prof)
            if hist_rows:
                latest_daily = hist_rows[0]
            elif not my_df.empty:
                r0 = my_df.iloc[-1]
                latest_daily = {
                    "date": r0["yield_date"].isoformat(),
                    "yield_7d_pct": _clean_scalar(r0.get("yield_7d_pct")),
                    "income_per_10k": _clean_scalar(r0.get("income_per_10k")),
                    "source": "official",
                }
        elif not nav_df.empty:
            nav_le = nav_df[nav_df["nav_date"] <= snap]
            tail_rows = build_nav_history_rows(
                (nav_le if not nav_le.empty else nav_df).tail(3),
                is_money=False,
                is_adj_unreliable=is_unrel,
            )
            if tail_rows:
                latest_daily = tail_rows[0]

        tenure_map = compute_manager_tenure_returns(
            mgr_df, nav_df, as_of_date=snap, close_date=close_d,
            is_money=is_money, is_adj_unreliable=is_unrel, money_7d_df=m7d_df,
        )

        current_managers: list[dict[str, Any]] = []
        manager_changes: list[dict[str, Any]] = []
        if not mgr_df.empty:
            is_delisted_fund = prof.get("status") == "D"
            by_begin: dict[str, list[str]] = {}
            for _, mr in mgr_df.iterrows():
                m_name = str(mr["name"]) if pd.notna(mr.get("name")) else ""
                bd = mr.get("begin_date")
                ed = mr.get("end_date")
                bd_date = bd.date() if isinstance(bd, pd.Timestamp) else (bd if isinstance(bd, date) else None)
                has_ed = ed is not None and not pd.isna(ed)
                if bd_date is not None and m_name:
                    b_iso = bd_date.isoformat()
                    if m_name not in by_begin.setdefault(b_iso, []):
                        by_begin[b_iso].append(m_name)
                if (not has_ed) and (not is_delisted_fund) and m_name:
                    tenure = round(max(0.0, (snap - bd_date).days / 365.25), 2) if bd_date is not None else None
                    pk_val = str(mr["person_key"]).strip() if pd.notna(mr.get("person_key")) else None
                    st = tenure_map.get(manager_stint_key(m_name, bd_date, None), {})
                    current_managers.append({
                        "name": m_name,
                        "person_key": pk_val or None,
                        "begin_date": bd_date.isoformat() if bd_date else None,
                        "tenure_years": tenure,
                        "tenure_return": st.get("tenure_return"),
                        "tenure_ann_return": st.get("tenure_ann_return"),
                        "tenure_mdd": st.get("tenure_mdd"),
                        "tenure_y7d_mean": st.get("tenure_y7d_mean"),
                    })
            manager_changes = [{"date": d_iso, "names": nms} for d_iso, nms in sorted(by_begin.items())]

        def_bmk = None
        if not mdf.empty and "benchmark_code" in mdf.columns:
            nn = mdf["benchmark_code"].dropna().tolist()
            if nn:
                def_bmk = str(nn[0])
        if not def_bmk and not is_money:
            def_bmk = "CBA00101.CS" if str(prof.get("fund_type") or "") == "债券型" else "000300.SH"

        metrics_list = _df_records(mdf)
        pg_name = next((r.get("peer_group") for r in metrics_list if r.get("peer_group")), None)
        pg_avgs = peer_avgs_all.get(str(pg_name), {}) if pg_name else {}
        for r in metrics_list:
            w = r.get("window")
            pa = pg_avgs.get(str(w)) if w else None
            avg_ret = round(float(pa["avg_return"]), 6) if (pa and pa.get("avg_return") is not None) else None
            avg_y7d = round(float(pa["avg_y7d"]), 6) if (pa and pa.get("avg_y7d") is not None) else None
            r["peer_avg_return"] = avg_ret
            r["peer_avg_y7d"] = avg_y7d
            self_v = r.get("money_7d_yield_mean") if is_money else r.get("total_return")
            peer_v = avg_y7d if is_money else avg_ret
            r["peer_excess"] = (
                round(float(self_v) - float(peer_v), 6)
                if (self_v is not None and peer_v is not None)
                else None
            )

        dca_returns: list[dict[str, Any]] = []
        if (not is_money) and (not is_unrel) and not nav_df.empty and "adj_nav" in nav_df.columns:
            adj_sub = nav_df.dropna(subset=["adj_nav"]).sort_values("nav_date")
            if len(adj_sub) >= 2:
                dca_returns = compute_ordinary_dca_returns(
                    adj_sub["nav_date"].tolist(), adj_sub["adj_nav"].tolist(), snap,
                )

        div_records = enrich_dividends_with_100k_est(_df_records(divs), nav_df)
        return {
            "snapshot_date": snap.isoformat(),
            "profile": {**prof, "is_money": is_money, "default_benchmark": def_bmk},
            "latest_daily": latest_daily,
            "current_managers": current_managers,
            "manager_changes": manager_changes,
            "metrics": metrics_list,
            "metrics_by_window": {r["window"]: r for r in metrics_list if r.get("window")},
            "dca_returns": dca_returns,
            "yearly_returns": _df_records(yr_df),
            "dividends": div_records,
            "splits": _df_records(splits),
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)


async def api_fund_nav_history(request: Request) -> Response:
    """Paginated reverse-chronological historical NAV (or money 7d-yield) table."""
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params
    page = _parse_int(qp.get("page"), 1, lo=1, hi=10000)
    page_size = _parse_int(qp.get("page_size"), 20, lo=10, hi=200)
    year_str = (qp.get("year") or "").strip()
    req_year = int(year_str) if year_str.isdigit() and len(year_str) == 4 else None

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        all_rows = _get_cached_nav_history_rows(tc, prof)
        years = sorted({int(str(r["date"])[:4]) for r in all_rows if r.get("date")}, reverse=True)
        filtered = (
            [r for r in all_rows if str(r.get("date", "")).startswith(f"{req_year}-")]
            if req_year is not None
            else all_rows
        )
        total = len(filtered)
        max_page = max(1, (total + page_size - 1) // page_size)
        eff_page = min(page, max_page)
        start = (eff_page - 1) * page_size
        return {
            "ts_code": tc,
            "is_money": is_money,
            "is_adj_unreliable": bool(prof.get("is_adj_unreliable")),
            "total": total,
            "page": eff_page,
            "page_size": page_size,
            "max_page": max_page,
            "year": req_year,
            "years": years,
            "items": filtered[start:start + page_size],
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)


async def api_fund_nav_history_csv(request: Request) -> Response:
    """Download full (or single-year filtered) historical NAV / money-yield CSV (UTF-8-SIG)."""
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    year_str = (request.query_params.get("year") or "").strip()
    req_year = int(year_str) if year_str.isdigit() and len(year_str) == 4 else None

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        all_rows = _get_cached_nav_history_rows(tc, prof)
        rows = (
            [r for r in all_rows if str(r.get("date", "")).startswith(f"{req_year}-")]
            if req_year is not None
            else all_rows
        )
        buf = io.StringIO()
        w = csv.writer(buf)
        if is_money:
            w.writerow(["日期", "7日年化(%)", "万份收益(元)", "来源"])
            for r in rows:
                w.writerow([
                    r.get("date") or "",
                    "" if r.get("yield_7d_pct") is None else f"{r['yield_7d_pct']:.4f}",
                    "" if r.get("income_per_10k") is None else f"{r['income_per_10k']:.4f}",
                    r.get("source") or "",
                ])
        else:
            w.writerow(["净值日期", "单位净值", "累计净值", "复权净值(v2)", "日涨跌幅(%)", "每份分红(元)", "拆分比例"])
            for r in rows:
                w.writerow([
                    r.get("date") or "",
                    "" if r.get("unit_nav") is None else f"{r['unit_nav']:.4f}",
                    "" if r.get("accum_nav") is None else f"{r['accum_nav']:.4f}",
                    "" if r.get("adj_nav") is None else f"{r['adj_nav']:.6f}",
                    "" if r.get("daily_return_pct") is None else f"{r['daily_return_pct']:.4f}",
                    "" if r.get("div_cash") is None else f"{r['div_cash']:.4f}",
                    "" if r.get("split_ratio") is None else f"{r['split_ratio']:.4f}",
                ])
        return buf.getvalue()

    body = await run_in_threadpool(_work)
    if body is None:
        return _json_response({"error": f"Fund {tc} not found"}, status_code=404)
    sfx = f"_{req_year}" if req_year is not None else ""
    return Response(
        content=("\ufeff" + body).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="finbase_{tc}_nav_history{sfx}.csv"'},
    )


async def api_fund_series(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params
    nav_type = qp.get("nav_type", "adj_nav")
    if nav_type not in VALID_NAV_TYPES:
        nav_type = "adj_nav"
    bmk_code = _sanitize_code(qp.get("benchmark", "")) if qp.get("benchmark") not in (None, "", "none", "不叠加") else ""
    preset = _norm_preset(qp.get("preset"), "全部")
    custom_start = _parse_date(qp.get("start_date"))

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        is_unrel = bool(prof.get("is_adj_unreliable"))
        nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)

        if is_money:
            money_7d: dict[str, list] = {"d": [], "y7": []}
            ydf, _ = _build_money_7d_merged(tc, nav_df)
            if not ydf.empty:
                cut = custom_start or (m5_aligned_preset_start(ydf["nav_date"].max(), preset) if (preset and preset != "全部") else None)
                if cut is not None:
                    ydf_cut = ydf[ydf["nav_date"] >= cut]
                    if not ydf_cut.empty:
                        ydf = ydf_cut
                money_7d = {
                    "d": [d.isoformat() for d in ydf["nav_date"].tolist()],
                    "y7": [round(float(x) * 100.0, 4) for x in ydf["y7d"].tolist()],
                }
            return {
                "ts_code": tc, "is_money": True, "is_adj_unreliable": is_unrel,
                "nav_type": nav_type, "preset": preset,
                "start_date": custom_start.isoformat() if custom_start else None,
                "money_7d": money_7d, "nav": {"d": [], "v": [], "unit": [], "accum": []},
                "benchmark": None, "drawdown": {"d": [], "dd": [], "summary": None},
                "rolling_1y": {"d": [], "r": [], "start": []}, "etf_premium": None,
            }

        sub = (
            pd.DataFrame(columns=["nav_date", nav_type, "unit_nav", "accum_nav"])
            if nav_df.empty
            else nav_df.dropna(subset=[nav_type]).sort_values("nav_date").copy()
        )
        eff_cut: date | None = None
        if not sub.empty:
            if custom_start is not None:
                eff_cut = custom_start
            elif preset and preset != "全部":
                eff_cut = m5_aligned_preset_start(sub["nav_date"].max(), preset)

        roll_out: dict[str, Any] = {"d": [], "r": [], "start": [], "median": None}
        if not nav_df.empty and nav_df["adj_nav"].notna().sum() >= 200 and not is_unrel:
            adj_full = nav_df.dropna(subset=["adj_nav"]).sort_values("nav_date")
            rdf = compute_rolling_1y_return(adj_full["nav_date"].tolist(), adj_full["adj_nav"].tolist())
            if not rdf.empty:
                if eff_cut is not None:
                    rdf_vis = rdf[rdf["nav_date"] >= eff_cut]
                    if not rdf_vis.empty:
                        rdf = rdf_vis
                vals_pct = [round(float(x) * 100.0, 3) for x in rdf["rolling_return"].tolist()]
                roll_out = {
                    "d": [d.isoformat() for d in rdf["nav_date"].tolist()],
                    "r": vals_pct,
                    "start": [d.isoformat() for d in rdf["start_date"].tolist()],
                    "median": round(float(np.median(vals_pct)), 3) if vals_pct else None,
                }

        if not sub.empty and eff_cut is not None:
            sub = slice_nav_anchored(sub, eff_cut, date_col="nav_date", max_lag_days=15)

        nav_out = {
            "d": [d.isoformat() for d in sub["nav_date"].tolist()],
            "v": [round(float(x), 6) for x in sub[nav_type].tolist()],
            "unit": [round(float(x), 4) if pd.notna(x) else None for x in sub["unit_nav"].tolist()],
            "accum": [round(float(x), 4) if pd.notna(x) else None for x in sub["accum_nav"].tolist()],
        }

        dd_out: dict[str, Any] = {"d": [], "dd": [], "summary": None}
        if len(sub) >= 2:
            ddf, mdd_sum = compute_drawdown_curve(sub["nav_date"].tolist(), sub[nav_type].tolist())
            dd_out = {
                "d": [d.isoformat() for d in ddf["nav_date"].tolist()],
                "dd": [round(float(x) * 100.0, 3) for x in ddf["drawdown"].tolist()],
                "summary": _clean_scalar(mdd_sum),
            }

        bmk_out = None
        if bmk_code and len(sub) >= 2:
            bdf = _CACHE.get_or_set(("idx_series", bmk_code), lambda: fetch_index_series(bmk_code), ttl=600)
            if not bdf.empty:
                s_min, s_max = sub["nav_date"].iloc[0], sub["nav_date"].iloc[-1]
                bsub = bdf[(bdf["nav_date"] >= s_min) & (bdf["nav_date"] <= s_max)].dropna(subset=["close"]).sort_values("nav_date")
                if len(bsub) >= 2 and float(bsub["close"].iloc[0]) > 0:
                    b0 = float(bsub["close"].iloc[0])
                    bmk_out = {
                        "ts_code": bmk_code,
                        "d": [d.isoformat() for d in bsub["nav_date"].tolist()],
                        "close": [round(float(x), 3) for x in bsub["close"].tolist()],
                        "pct": [round((float(x) / b0 - 1.0) * 100.0, 3) for x in bsub["close"].tolist()],
                    }

        etf_prem = None
        if prof.get("market") == "E":
            pdf = _CACHE.get_or_set(("etf_prem", tc), lambda: fetch_etf_premium_series(tc), ttl=600)
            if not pdf.empty:
                pcut = custom_start or (m5_aligned_preset_start(pdf["trade_date"].max(), preset) if (preset and preset != "全部") else None)
                if pcut is not None:
                    pvis = pdf[pdf["trade_date"] >= pcut]
                    if not pvis.empty:
                        pdf = pvis
                last_p = pdf.iloc[-1]
                etf_prem = {
                    "d": [d.isoformat() for d in pdf["trade_date"].tolist()],
                    "prem_pct": [round(float(x) * 100.0, 3) for x in pdf["premium_rate"].tolist()],
                    "close": [round(float(x), 4) for x in pdf["close"].tolist()],
                    "unit_nav": [round(float(x), 4) for x in pdf["unit_nav"].tolist()],
                    "latest": {
                        "date": last_p["trade_date"].isoformat(),
                        "prem_pct": round(float(last_p["premium_rate"]) * 100.0, 3),
                        "close": round(float(last_p["close"]), 4),
                        "unit_nav": round(float(last_p["unit_nav"]), 4),
                    },
                }

        return {
            "ts_code": tc, "is_money": False, "is_adj_unreliable": is_unrel,
            "nav_type": nav_type, "preset": preset,
            "nav": nav_out, "benchmark": bmk_out, "drawdown": dd_out,
            "rolling_1y": roll_out, "etf_premium": etf_prem,
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)


async def api_fund_holdings(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)
    qp = request.query_params
    top_n = _parse_int(qp.get("top_n"), 8, lo=4, hi=15)
    req_rd = _parse_date(qp.get("report_date"))
    req_src = (qp.get("source") or "").strip()
    req_ad = _parse_date(qp.get("ann_date"))

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        mc = prof.get("main_code")
        adf, a_src = _CACHE.get_or_set(("asset_alloc", tc, mc), lambda: fetch_asset_allocation(tc, main_code=mc), ttl=600)
        idf, i_src = _CACHE.get_or_set(("ind_alloc", tc, mc), lambda: fetch_industry_allocation(tc, main_code=mc), ttl=600)

        asset_dedup = deduplicate_allocation_sources(adf) if not adf.empty else pd.DataFrame()
        has_leverage = bool(not asset_dedup.empty and pd.to_numeric(asset_dedup["ratio"], errors="coerce").max() > 100.0)
        ind_area = prepare_industry_area_frame(idf, top_n=top_n) if not idf.empty else pd.DataFrame()

        periods_df = _CACHE.get_or_set(("stk_periods", tc), lambda: fetch_stock_holding_periods(tc), ttl=600)
        hold_q_code = tc
        if periods_df.empty and mc and mc != tc:
            periods_df = _CACHE.get_or_set(("stk_periods", mc), lambda: fetch_stock_holding_periods(mc), ttl=600)
            hold_q_code = mc

        top10_rows: list[dict[str, Any]] = []
        exited_top10: list[dict[str, Any]] = []
        top10_meta: dict[str, Any] = {
            "query_code": hold_q_code, "merged_net_asset": None, "sum_ratio_pct": None,
            "note": None, "feeder_suppressed": False, "active_period": None,
            "prev_end_date": None, "diff_summary": None,
        }
        if not periods_df.empty:
            chosen = periods_df.iloc[0]
            if req_rd is not None:
                m = periods_df[periods_df["end_date"] == req_rd]
                if req_src:
                    m2 = m[m["source"] == req_src]
                    if not m2.empty:
                        m = m2
                if not m.empty:
                    chosen = m.iloc[0]
            rd = chosen["end_date"]
            src = str(chosen["source"])
            ad = req_ad if (req_rd == rd and req_ad is not None) else (chosen["ann_date"] if pd.notna(chosen["ann_date"]) else None)
            raw_h, merged_na = fetch_top10_stock_holding(hold_q_code, rd, src, ad, main_code=mc)
            disp_h, total_pct, hold_note = compute_top10_display_table(raw_h, merged_net_asset=merged_na, fund_name=prof.get("name"))
            feeder_supp = (src == "tushare") and is_etf_feeder_name(prof.get("name"))
            for _, hr in disp_h.iterrows():
                raw_amt = _clean_scalar(hr.get("amount"))
                amt_unit = str(hr.get("amount_unit") or "").strip()
                amt_wan = (
                    float(raw_amt) if ("万" in amt_unit or src == "akshare") else float(raw_amt) / 10000.0
                ) if isinstance(raw_amt, (int, float)) else None
                top10_rows.append({
                    "rank": _clean_scalar(hr.get("rank")),
                    "symbol": _clean_scalar(hr.get("symbol")),
                    "stock_name": _clean_scalar(hr.get("stock_name")),
                    "mkv_wan": _clean_scalar(hr.get("mkv_wan")),
                    "amount_wan": round(amt_wan, 2) if amt_wan is not None and math.isfinite(amt_wan) else None,
                    "ratio_pct": _clean_scalar(hr.get("calc_nav_pct")),
                })

            prev_end_date: date | None = None
            prev_rows_cmp: list[dict[str, Any]] | None = None
            same_src_prev = periods_df[(periods_df["source"] == src) & (periods_df["end_date"] < rd)]
            if not same_src_prev.empty:
                p_row = same_src_prev.iloc[0]
                prev_end_date = p_row["end_date"]
                p_ad = p_row["ann_date"] if pd.notna(p_row["ann_date"]) else None
                raw_prev, merged_prev = fetch_top10_stock_holding(hold_q_code, prev_end_date, src, p_ad, main_code=mc)
                disp_prev, _, _ = compute_top10_display_table(raw_prev, merged_net_asset=merged_prev, fund_name=prof.get("name"))
                if not disp_prev.empty:
                    prev_rows_cmp = [
                        {"symbol": _clean_scalar(pr.get("symbol")), "stock_name": _clean_scalar(pr.get("stock_name")), "ratio_pct": _clean_scalar(pr.get("calc_nav_pct"))}
                        for _, pr in disp_prev.iterrows()
                    ]

            streak_pairs = fetch_stock_holdings_streak_sets(hold_q_code, src, rd, limit_periods=12)
            top10_rows, exited_top10, diff_sum = compute_top10_period_diff(top10_rows, prev_rows_cmp, [s for _, s in streak_pairs])
            top10_meta = {
                "query_code": hold_q_code, "merged_net_asset": _clean_scalar(merged_na),
                "sum_ratio_pct": _clean_scalar(total_pct), "note": hold_note,
                "feeder_suppressed": bool(feeder_supp),
                "active_period": {
                    "end_date": rd.isoformat(), "source": src,
                    "ann_date": ad.isoformat() if ad is not None else None,
                    "ann_date_est": chosen["ann_date_est"].isoformat() if pd.notna(chosen.get("ann_date_est")) else None,
                },
                "prev_end_date": prev_end_date.isoformat() if prev_end_date else None,
                "diff_summary": diff_sum,
            }

        latest_asset_snap: dict[str, Any] | None = None
        if not asset_dedup.empty:
            max_ad = asset_dedup["end_date"].max()
            sub_a = asset_dedup[asset_dedup["end_date"] == max_ad].copy()
            sub_a["ratio_num"] = pd.to_numeric(sub_a["ratio"], errors="coerce")
            sub_a = sub_a.dropna(subset=["ratio_num"]).sort_values("ratio_num", ascending=False)
            if not sub_a.empty:
                latest_asset_snap = {
                    "end_date": max_ad.isoformat() if isinstance(max_ad, date) else str(max_ad),
                    "items": [
                        {"asset_type": str(ar["asset_type"]), "ratio": round(float(ar["ratio_num"]), 2)}
                        for _, ar in sub_a.iterrows()
                    ],
                }

        b_curr, b_prev, b_src = _CACHE.get_or_set(
            ("bond_hold_prev", tc, mc), lambda: fetch_bond_holdings_with_prev(tc, main_code=mc), ttl=600,
        )
        bond_rows, bond_meta = compute_bond_holdings_diff(_df_records(b_curr.head(20)), _df_records(b_prev.head(20)))
        return {
            "ts_code": tc,
            "asset": {
                "src_code": a_src, "has_leverage_gt_100": has_leverage,
                "latest_snapshot": latest_asset_snap,
                "stacked": _pivot_stacked(asset_dedup, "asset_type", "ratio"),
                "rows": _df_records(asset_dedup.sort_values(["end_date", "asset_type"], ascending=[False, True])) if not asset_dedup.empty else [],
            },
            "industry": {
                "src_code": i_src, "top_n": top_n,
                "stacked": _pivot_stacked(ind_area, "industry", "nav_ratio"),
                "rows": _df_records(idf.sort_values(["end_date", "nav_ratio"], ascending=[False, False]).head(300)) if not idf.empty else [],
            },
            "stock_periods": _df_records(periods_df.head(40)),
            "top10": top10_rows, "exited_top10": exited_top10, "top10_meta": top10_meta,
            "bonds": {"src_code": b_src, "rows": bond_rows, "meta": bond_meta},
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)


async def api_fund_scale_managers(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)

    def _work():
        as_of = resolve_snapshot(None)
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        mc = prof.get("main_code")
        raw_sc = _CACHE.get_or_set(("scale_grp", tc, mc), lambda: fetch_group_scale_series(tc, main_code=mc), ttl=600)
        sc_df = compute_merged_scale_series(raw_sc, self_ts_code=tc) if not raw_sc.empty else pd.DataFrame()
        is_quarterly = bool(sc_df["is_quarterly"].iloc[0]) if (not sc_df.empty and "is_quarterly" in sc_df.columns) else True

        close_d = prof.get("delist_date") or prof.get("due_date") if prof.get("status") == "D" else None
        is_money = is_money_like_fund(tc, prof.get("fund_type"))
        is_unrel = bool(prof.get("is_adj_unreliable"))
        mgr_df = _CACHE.get_or_set(("managers", tc), lambda: fetch_fund_managers(tc), ttl=600)
        nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)
        m7d_df = _build_money_7d_merged(tc, nav_df)[0] if is_money else pd.DataFrame()
        tenure_map = compute_manager_tenure_returns(
            mgr_df, nav_df, as_of_date=as_of, close_date=close_d,
            is_money=is_money, is_adj_unreliable=is_unrel, money_7d_df=m7d_df,
        )
        tl_df, null_begin_cnt = (
            prepare_manager_timeline(mgr_df, as_of_date=as_of, fund_close_date=close_d)
            if not mgr_df.empty else (pd.DataFrame(), 0)
        )
        mgr_recs = _df_records(mgr_df)
        for m in mgr_recs:
            st = tenure_map.get(manager_stint_key(m.get("name"), m.get("begin_date"), m.get("end_date")), {})
            m.update(st)
        tl_recs = _df_records(tl_df)
        for t in tl_recs:
            st = (
                tenure_map.get(manager_stint_key(t.get("name"), t.get("begin_date"), None if t.get("is_current") else t.get("plot_end")))
                or tenure_map.get(manager_stint_key(t.get("name"), t.get("begin_date"), None))
                or {}
            )
            t.update(st)
        holder_df, h_src = _CACHE.get_or_set(
            ("holder_struct", tc, mc), lambda: fetch_fund_holder_structure(tc, main_code=mc), ttl=600,
        )
        return {
            "ts_code": tc, "is_quarterly": is_quarterly, "is_money": is_money,
            "scale": _df_records(sc_df), "managers": mgr_recs,
            "manager_timeline": tl_recs, "null_begin_count": int(null_begin_cnt),
            "holder_structure": {"src_code": h_src, "rows": _df_records(holder_df)},
            "as_of_date": as_of.isoformat(), "close_date": close_d.isoformat() if close_d else None,
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)


async def api_fund_fees_dq(request: Request) -> Response:
    tc = _sanitize_code(request.path_params.get("ts_code", ""))
    if not tc:
        return _json_response({"error": "Invalid ts_code"}, status_code=400)

    def _work():
        prof = _CACHE.get_or_set(("profile", tc), lambda: fetch_fund_profile(tc), ttl=600)
        if not prof:
            return None
        fees_df = _CACHE.get_or_set(("fees", tc), lambda: fetch_fund_fees(tc), ttl=600)
        raw_fee_recs = _df_records(fees_df)
        sibs = prof.get("siblings") or []
        sib_codes = tuple(str(s["ts_code"]) for s in sibs if s.get("ts_code"))
        sib_fee_map, sib_basic_map = (
            _CACHE.get_or_set(("sib_fees", sib_codes), lambda: fetch_sibling_fees_batch(sib_codes), ttl=600)
            if len(sib_codes) > 1 else ({}, {})
        )
        fee_summary, deduped_fees = summarize_fee_and_ac_breakeven(
            tc, raw_fee_recs, prof.get("m_fee"), prof.get("c_fee"),
            siblings=sibs, sibling_fees_by_code=sib_fee_map, sibling_basic_by_code=sib_basic_map,
        )

        divs_df, _ = _CACHE.get_or_set(("events", tc), lambda: fetch_fund_events(tc), ttl=600)
        div_recs = _df_records(divs_df)
        div_summary: dict[str, Any] = {
            "total_count": len(div_recs), "recent_1y_count": 0,
            "total_cash_div": None, "latest_ex_date": None, "rows": [],
        }
        if div_recs:
            nav_df = _CACHE.get_or_set(("nav_series", tc), lambda: fetch_fund_nav_series(tc), ttl=600)
            cut_1y = (date.today() - timedelta(days=366)).isoformat()
            sorted_divs = sorted(div_recs, key=lambda x: str(x.get("ex_date") or x.get("ann_date") or ""), reverse=True)
            cash_vals = [float(x["div_cash"]) for x in sorted_divs if x.get("div_cash") is not None]
            div_summary = {
                "total_count": len(sorted_divs),
                "recent_1y_count": sum(1 for x in sorted_divs if str(x.get("ex_date") or x.get("ann_date") or "") >= cut_1y),
                "total_cash_div": round(sum(cash_vals), 4) if cash_vals else None,
                "latest_ex_date": sorted_divs[0].get("ex_date") or sorted_divs[0].get("ann_date"),
                "rows": enrich_dividends_with_100k_est(sorted_divs[:60], nav_df),
            }

        dq_det, dq_sum, dq_tot = _CACHE.get_or_set(("dq_fund", tc), lambda: fetch_fund_dq_issues(tc, limit=500), ttl=300)
        lineage, history = _CACHE.get_or_set(("lin_hist", tc), lambda: fetch_fund_lineage_and_history(tc), ttl=600)
        return {
            "ts_code": tc, "fees": deduped_fees, "fee_summary": fee_summary,
            "dividends_summary": div_summary, "basic_m_fee": prof.get("m_fee"), "basic_c_fee": prof.get("c_fee"),
            "dq_total": int(dq_tot), "dq_shown": len(dq_det),
            "dq_summary": _df_records(dq_sum), "dq_detail": _df_records(dq_det),
            "lineage": lineage, "history": history,
        }

    res = await run_in_threadpool(_work)
    return _json_response({"error": f"Fund {tc} not found"}, status_code=404) if res is None else _json_response(res)
