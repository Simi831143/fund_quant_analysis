"""Read-only cross-fund research queries: multi-fund compare, manager drilldown & stock reverse-lookup."""
from __future__ import annotations

from datetime import date
from typing import Sequence

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from ...domain import DEFAULT_CALC_VERSION, DEFAULT_NAV_ADJ_VERSION, is_etf_feeder_name, is_money_like_fund
from ..transforms import MAX_COMPARE_FUNDS, clamp_compare_codes
from .base import get_readonly_engine, query_df, stock_name_join_sql
from .detail import fetch_fund_yearly_returns, fetch_money_yield_series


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
            "money_yield_map": {},
            "yearly": pd.DataFrame(),
        }
    e = eng or get_readonly_engine()

    profiles = query_df(e, """
        SELECT f.ts_code, f.name, f.fund_type, f.invest_type, f.market, f.status,
               f.management, f.found_date,
               EXISTS (
                   SELECT 1 FROM data_quality_issue q
                   WHERE q.ts_code = f.ts_code AND q.rule = 'adj_unreliable'
               ) AS is_adj_unreliable
        FROM fund f
        WHERE f.ts_code = ANY(:codes)
    """, {"codes": codes})

    metrics = query_df(e, """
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
    money_yield_map: dict[str, pd.DataFrame] = {}
    ft_lookup = dict(zip(profiles["ts_code"], profiles["fund_type"])) if not profiles.empty else {}
    for tc in codes:
        if nav_col == "adj_nav":
            ndf = query_df(e, """
                SELECT nav_date, adj_nav::float8 AS nav
                FROM fund_nav_adj
                WHERE ts_code = :tc AND calc_version = :nver AND adj_nav IS NOT NULL AND adj_nav > 0
                ORDER BY nav_date
            """, {"tc": tc, "nver": DEFAULT_NAV_ADJ_VERSION})
        else:
            ndf = query_df(e, f"""
                SELECT nav_date, {nav_col}::float8 AS nav
                FROM fund_nav
                WHERE ts_code = :tc AND {nav_col} IS NOT NULL AND {nav_col} > 0
                ORDER BY nav_date
            """, {"tc": tc})
        nav_map[tc] = ndf
        if is_money_like_fund(tc, ft_lookup.get(tc)):
            money_src_map[tc] = query_df(e, """
                SELECT nav_date, adj_nav_src::float8 AS adj_nav_src
                FROM fund_nav
                WHERE ts_code = :tc AND adj_nav_src IS NOT NULL AND adj_nav_src > 0
                ORDER BY nav_date
            """, {"tc": tc})
            money_yield_map[tc] = fetch_money_yield_series(tc, eng=e)

    return {
        "profiles": profiles,
        "metrics": metrics,
        "nav_map": nav_map,
        "money_src_map": money_src_map,
        "money_yield_map": money_yield_map,
        "yearly": fetch_fund_yearly_returns(codes, calc_version=calc_version, eng=e),
    }


def fetch_manager_drilldown(
    person_key: str | None,
    name: str | None,
    snapshot_date: date,
    *,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> dict | None:
    """Read-only manager cross-fund drill-down: bio, career tenure, deduplicated AUM & all managed funds."""
    pk = (person_key or "").strip() or None
    nm = (name or "").strip() or None
    if not pk and not nm:
        return None
    e = eng or get_readonly_engine()
    where_col = "fm.person_key = :pk" if pk else "fm.name = :nm"
    df = query_df(e, f"""
        SELECT fm.ts_code, fm.name AS mgr_name, fm.person_key, fm.person_key_inferred,
               fm.gender, fm.birth_year, fm.edu, fm.begin_date, fm.end_date, fm.resume,
               f.name AS fund_name, f.fund_type, f.market, f.status, f.management, f.main_code,
               f.found_date, f.delist_date, f.due_date,
               m1.total_return::float8 AS ret_1y,
               m1.money_7d_yield_mean::float8 AS y7d_1y,
               m1.max_drawdown::float8 AS mdd_1y,
               m1.sharpe::float8 AS sharpe_1y,
               m1.peer_rank AS rank_1y,
               m1.peer_count AS count_1y,
               m1.peer_percentile::float8 AS pct_1y,
               m3.ann_return::float8 AS ann_3y,
               mi.total_return::float8 AS ret_inc,
               mi.latest_net_asset::float8 AS latest_net_asset,
               mi.latest_scale_date
        FROM fund_manager fm
        JOIN fund f ON f.ts_code = fm.ts_code
        LEFT JOIN fund_metrics m1
          ON m1.ts_code = fm.ts_code AND m1.end_date = :ed AND m1."window" = '1y' AND m1.calc_version = :ver
        LEFT JOIN fund_metrics m3
          ON m3.ts_code = fm.ts_code AND m3.end_date = :ed AND m3."window" = '3y' AND m3.calc_version = :ver
        LEFT JOIN fund_metrics mi
          ON mi.ts_code = fm.ts_code AND mi.end_date = :ed AND mi."window" = 'inception' AND mi.calc_version = :ver
        WHERE {where_col}
        ORDER BY (CASE WHEN fm.end_date IS NULL AND COALESCE(f.status, 'L') <> 'D' THEN 0 ELSE 1 END),
                 mi.latest_net_asset DESC NULLS LAST,
                 fm.begin_date DESC NULLS LAST,
                 fm.ts_code
    """, {"pk": pk, "nm": nm, "ed": snapshot_date, "ver": calc_version})
    if df.empty:
        return None

    resumes = [str(x).strip() for x in df["resume"].dropna().tolist() if str(x).strip()]
    best_resume = max(resumes, key=len) if resumes else None
    first_nn = lambda col: next((str(x).strip() for x in df[col].dropna().tolist() if str(x).strip()), None)
    valid_begins = [d for d in df["begin_date"].dropna().tolist() if isinstance(d, date)]
    first_begin = min(valid_begins) if valid_begins else None

    active_funds: list[dict] = []
    past_funds: list[dict] = []
    active_aum_by_group: dict[str, float] = {}
    active_main_groups: set[str] = set()
    companies: list[str] = []

    for _, r in df.iterrows():
        st = r.get("status")
        bd_d = r.get("begin_date") if isinstance(r.get("begin_date"), date) else None
        ed_d = r.get("end_date") if isinstance(r.get("end_date"), date) else None
        is_delisted = st == "D"
        is_active = (ed_d is None) and (not is_delisted)
        close_d = r.get("delist_date") or r.get("due_date")
        eff_end = ed_d or (close_d if (is_delisted and isinstance(close_d, date)) else snapshot_date)
        tenure_y = round(max(0.0, (eff_end - bd_d).days / 365.25), 2) if (bd_d and eff_end) else None

        mgmt = str(r.get("management") or "").strip()
        if mgmt and mgmt not in companies:
            companies.append(mgmt)

        na = float(r["latest_net_asset"]) if pd.notna(r.get("latest_net_asset")) else None
        grp_k = str(r.get("main_code") or r["ts_code"])
        if is_active:
            active_main_groups.add(grp_k)
            if na is not None and na > 0 and na > active_aum_by_group.get(grp_k, -1.0):
                active_aum_by_group[grp_k] = na

        rec = {
            "ts_code": str(r["ts_code"]),
            "fund_name": str(r.get("fund_name") or r["ts_code"]),
            "fund_type": str(r.get("fund_type") or "未知"),
            "market": str(r.get("market") or ""),
            "status": str(st) if pd.notna(st) else "UNKNOWN",
            "management": mgmt,
            "main_code": str(r["main_code"]) if pd.notna(r.get("main_code")) else None,
            "is_main_share": (not pd.notna(r.get("main_code"))) or (str(r["main_code"]) == str(r["ts_code"])),
            "is_money": is_money_like_fund(str(r["ts_code"]), r.get("fund_type")),
            "begin_date": bd_d.isoformat() if bd_d else None,
            "end_date": ed_d.isoformat() if ed_d else None,
            "tenure_years": tenure_y,
            "latest_net_asset": na,
            "ret_1y": float(r["ret_1y"]) if pd.notna(r.get("ret_1y")) else None,
            "y7d_1y": float(r["y7d_1y"]) if pd.notna(r.get("y7d_1y")) else None,
            "mdd_1y": float(r["mdd_1y"]) if pd.notna(r.get("mdd_1y")) else None,
            "sharpe_1y": float(r["sharpe_1y"]) if pd.notna(r.get("sharpe_1y")) else None,
            "rank_1y": int(r["rank_1y"]) if pd.notna(r.get("rank_1y")) else None,
            "count_1y": int(r["count_1y"]) if pd.notna(r.get("count_1y")) else None,
            "pct_1y": float(r["pct_1y"]) if pd.notna(r.get("pct_1y")) else None,
            "ann_3y": float(r["ann_3y"]) if pd.notna(r.get("ann_3y")) else None,
            "ret_inc": float(r["ret_inc"]) if pd.notna(r.get("ret_inc")) else None,
        }
        (active_funds if is_active else past_funds).append(rec)

    return {
        "name": first_nn("mgr_name") or nm or pk,
        "person_key": first_nn("person_key") or pk,
        "person_key_inferred": bool(df["person_key_inferred"].iloc[0]) if "person_key_inferred" in df.columns else True,
        "gender": first_nn("gender"),
        "birth_year": first_nn("birth_year"),
        "edu": first_nn("edu"),
        "companies": companies,
        "resume": best_resume,
        "snapshot_date": snapshot_date.isoformat(),
        "first_begin_date": first_begin.isoformat() if first_begin else None,
        "career_years": round(max(0.0, (snapshot_date - first_begin).days / 365.25), 2) if first_begin else None,
        "active_share_count": len(active_funds),
        "active_fund_group_count": len(active_main_groups),
        "past_share_count": len(past_funds),
        "active_merged_aum": round(sum(active_aum_by_group.values()), 2) if active_aum_by_group else None,
        "active_funds": active_funds,
        "past_funds": past_funds,
    }


def fetch_manager_search_catalog(eng: Engine | None = None) -> list[dict]:
    """Load deduplicated manager search index (~4.5k rows) for sub-millisecond in-memory Ctrl+K search."""
    e = eng or get_readonly_engine()
    with e.connect() as c:
        rows = c.execute(text("""
            SELECT COALESCE(fm.person_key, fm.name) AS pk,
                   MAX(fm.name) AS name,
                   MAX(f.management) FILTER (WHERE fm.end_date IS NULL AND COALESCE(f.status, 'L') <> 'D') AS active_co,
                   MAX(f.management) AS any_co,
                   COUNT(DISTINCT COALESCE(f.main_code, fm.ts_code))
                     FILTER (WHERE fm.end_date IS NULL AND COALESCE(f.status, 'L') <> 'D')::int AS active_cnt,
                   COUNT(DISTINCT COALESCE(f.main_code, fm.ts_code))::int AS total_cnt
            FROM fund_manager fm
            JOIN fund f ON f.ts_code = fm.ts_code
            WHERE fm.name IS NOT NULL AND fm.name <> ''
            GROUP BY COALESCE(fm.person_key, fm.name)
            ORDER BY active_cnt DESC, total_cnt DESC
        """)).fetchall()
    return [
        {
            "person_key": str(r[0]),
            "name": str(r[1]),
            "company": str(r[2] or r[3] or ""),
            "active_cnt": int(r[4] or 0),
            "total_cnt": int(r[5] or 0),
        }
        for r in rows
    ]


def fetch_latest_top10_report_date(eng: Engine | None = None) -> date | None:
    """Return latest full-market quarterly report date (>= 500 top-10 holding rows) in <2ms."""
    e = eng or get_readonly_engine()
    today = date.today()
    q_ends = [
        date(yr, m, d)
        for yr in range(today.year, today.year - 4, -1)
        for m, d in ((12, 31), (9, 30), (6, 30), (3, 31))
        if date(yr, m, d) <= today
    ]
    with e.connect() as c:
        for qd in q_ends:
            hit = c.execute(
                text("SELECT 1 FROM fund_stock_holding WHERE end_date = :d AND is_top10 = true OFFSET 500 LIMIT 1"),
                {"d": qd},
            ).scalar()
            if hit is not None:
                return qd
    return None


def _candidate_stock_symbols(raw_symbol: str) -> list[str]:
    s = (raw_symbol or "").strip().upper()
    if not s:
        return []
    out = [s]
    bare = s.split(".")[0]
    if bare and bare != s:
        out.append(bare)
    if bare.isdigit():
        if len(bare) == 6:
            out.extend(f"{bare}{suf}" for suf in (".SH", ".SZ", ".BJ") if f"{bare}{suf}" not in out)
        elif len(bare) in (4, 5):
            for b in (bare.zfill(5), bare.lstrip("0").zfill(4)):
                for cand in (f"{b}.HK", b):
                    if cand not in out:
                        out.append(cand)
    return out


def fetch_stock_top10_holders(
    symbol: str,
    snapshot_date: date,
    *,
    report_date: date | None = None,
    limit: int = 80,
    calc_version: str = DEFAULT_CALC_VERSION,
    eng: Engine | None = None,
) -> dict | None:
    """Reverse-lookup live funds whose latest quarterly top-10 holdings include `symbol`."""
    e = eng or get_readonly_engine()
    syms = _candidate_stock_symbols(symbol)
    if not syms:
        return None
    rep_d = report_date or fetch_latest_top10_report_date(eng=e)
    if rep_d is None:
        return None

    sb_join = stock_name_join_sql("h.symbol", "NULLIF(btrim(h.stock_name), '')")
    df = query_df(e, f"""
        SELECT h.ts_code, h.symbol,
               COALESCE(NULLIF(btrim(h.stock_name), ''), sb.name, sb2.name) AS stock_name,
               h.mkv::float8 AS mkv, h.mkv_unit,
               h.amount::float8 AS amount, h.amount_unit,
               h.stk_mkv_ratio::float8 AS stk_mkv_ratio,
               h.rank, h.source, h.ann_date,
               f.name AS fund_name, f.fund_type, f.market, f.management, f.main_code,
               m1.total_return::float8 AS ret_1y,
               m1.max_drawdown::float8 AS mdd_1y,
               m1.sharpe::float8 AS sharpe_1y,
               mi.latest_net_asset::float8 AS latest_net_asset
        FROM fund_stock_holding h
        JOIN fund f ON f.ts_code = h.ts_code
        {sb_join}
        LEFT JOIN fund_metrics m1
          ON m1.ts_code = h.ts_code AND m1.end_date = :ed AND m1."window" = '1y' AND m1.calc_version = :ver
        LEFT JOIN fund_metrics mi
          ON mi.ts_code = h.ts_code AND mi.end_date = :ed AND mi."window" = 'inception' AND mi.calc_version = :ver
        WHERE h.end_date = :rd AND h.is_top10 = true
          AND h.symbol = ANY(:syms) AND COALESCE(f.status, 'L') = 'L'
    """, {"rd": rep_d, "syms": syms, "ed": snapshot_date, "ver": calc_version})
    if df.empty:
        with e.connect() as c:
            sb_nm = c.execute(text("""
                SELECT name FROM stock_basic
                WHERE ts_code = ANY(:syms) OR symbol = ANY(:syms)
                ORDER BY (list_status = 'L') DESC, ts_code LIMIT 1
            """), {"syms": syms}).scalar()
        return {
            "symbol": symbol.strip().upper(),
            "stock_name": str(sb_nm).strip() if sb_nm else None,
            "report_date": rep_d.isoformat(),
            "holder_count": 0,
            "total_mkv_yi": 0.0,
            "items": [],
        }

    by_grp: dict[str, dict] = {}
    stock_names: list[str] = []
    canonical_sym: str | None = None
    for _, r in df.iterrows():
        tc = str(r["ts_code"])
        fname = str(r.get("fund_name") or tc)
        if is_etf_feeder_name(fname):
            continue
        mc = str(r["main_code"]) if pd.notna(r.get("main_code")) and str(r.get("main_code")).strip() else tc
        ann_ord = r["ann_date"].toordinal() if isinstance(r.get("ann_date"), date) else 0
        rank_tuple = (0 if tc == mc else 1, 0 if str(r.get("source") or "") == "tushare" else 1, -ann_ord)

        raw_sym = str(r.get("symbol") or "").strip() if pd.notna(r.get("symbol")) else ""
        if raw_sym and (canonical_sym is None or "." in raw_sym):
            canonical_sym = raw_sym
        sn = str(r["stock_name"]).strip() if pd.notna(r.get("stock_name")) else ""
        if sn and sn.lower() not in ("nan", "none", "null"):
            stock_names.append(sn)

        mkv_raw = float(r["mkv"]) if pd.notna(r.get("mkv")) else None
        mkv_yuan = (mkv_raw * 1e4 if str(r.get("mkv_unit") or "元").strip() == "万元" else mkv_raw) if (mkv_raw and mkv_raw > 0) else None
        na = float(r["latest_net_asset"]) if pd.notna(r.get("latest_net_asset")) else None
        stk_r = float(r["stk_mkv_ratio"]) if pd.notna(r.get("stk_mkv_ratio")) else None
        ratio_pct = None
        if stk_r is not None and 0.0 < stk_r <= 15.0:
            ratio_pct = round(stk_r, 2)
        elif mkv_yuan is not None and na and na > 0:
            calc_r = (mkv_yuan / na) * 100.0
            if 0.0 < calc_r <= 15.0:
                ratio_pct = round(calc_r, 2)

        prev = by_grp.get(mc)
        if prev is not None and rank_tuple >= prev["_prio"]:
            continue
        by_grp[mc] = {
            "_prio": rank_tuple,
            "_mkv_yuan": mkv_yuan or 0.0,
            "ts_code": tc,
            "fund_name": fname,
            "fund_type": str(r.get("fund_type") or "未知"),
            "market": str(r.get("market") or ""),
            "management": str(r.get("management") or ""),
            "rank_in_fund": int(r["rank"]) if pd.notna(r.get("rank")) else None,
            "ratio_pct": ratio_pct,
            "mkv_wan": round(mkv_yuan / 1e4, 2) if mkv_yuan is not None else None,
            "latest_net_asset": na,
            "ret_1y": float(r["ret_1y"]) if pd.notna(r.get("ret_1y")) else None,
            "mdd_1y": float(r["mdd_1y"]) if pd.notna(r.get("mdd_1y")) else None,
            "sharpe_1y": float(r["sharpe_1y"]) if pd.notna(r.get("sharpe_1y")) else None,
        }

    all_items = sorted(
        by_grp.values(),
        key=lambda x: (-(x["ratio_pct"] if x["ratio_pct"] is not None else -1.0), -x["_mkv_yuan"], x["ts_code"]),
    )
    return {
        "symbol": canonical_sym or symbol.strip().upper(),
        "stock_name": max(set(stock_names), key=stock_names.count) if stock_names else None,
        "report_date": rep_d.isoformat(),
        "holder_count": len(all_items),
        "total_mkv_yi": round(sum(x["_mkv_yuan"] for x in all_items) / 1e8, 2),
        "items": [{k: v for k, v in it.items() if not k.startswith("_")} for it in all_items[:limit]],
    }


def fetch_stock_search_catalog(
    report_date: date | None = None,
    eng: Engine | None = None,
) -> tuple[str | None, list[dict]]:
    """Load latest-quarter top-10 stock search catalog using `ix_fund_stock_holding_top10_end_sym`."""
    e = eng or get_readonly_engine()
    rep_d = report_date or fetch_latest_top10_report_date(eng=e)
    if rep_d is None:
        return None, []
    sb_join = stock_name_join_sql("a.symbol", "a.stock_name")
    with e.connect() as c:
        rows = c.execute(text(f"""
            WITH agg AS (
                SELECT h.symbol,
                       MAX(NULLIF(btrim(h.stock_name), '')) AS stock_name,
                       COUNT(DISTINCT h.ts_code)::int AS fund_cnt
                FROM fund_stock_holding h
                WHERE h.end_date = :rd AND h.is_top10 = true
                  AND h.symbol IS NOT NULL AND h.symbol <> ''
                GROUP BY h.symbol
            )
            SELECT a.symbol, COALESCE(a.stock_name, sb.name, sb2.name) AS stock_name, a.fund_cnt
            FROM agg a
            {sb_join}
            ORDER BY a.fund_cnt DESC
        """), {"rd": rep_d}).fetchall()

    by_bare: dict[str, dict] = {}
    for sym, sname, cnt in rows:
        raw = str(sym).strip().upper()
        bare = raw.split(".")[0]
        if not bare:
            continue
        nm = str(sname or "").strip()
        cur = by_bare.get(bare)
        if cur is None:
            by_bare[bare] = {"symbol": raw, "bare": bare, "stock_name": nm, "fund_cnt": int(cnt or 0)}
        else:
            cur["fund_cnt"] += int(cnt or 0)
            if "." in raw and "." not in cur["symbol"]:
                cur["symbol"] = raw
            if nm and not cur["stock_name"]:
                cur["stock_name"] = nm
    return rep_d.isoformat(), sorted(by_bare.values(), key=lambda x: (-x["fund_cnt"], x["symbol"]))
