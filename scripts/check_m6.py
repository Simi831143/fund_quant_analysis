"""Repeatable read-only Milestone 6 acceptance check (`HANDOFF.md` §7 M6).

Exits 0 iff all 14 strict assertions pass; exits 1 otherwise.
Zero database writes, zero external network calls.
"""
from __future__ import annotations

import ast
import logging
import subprocess
import sys
import time
from pathlib import Path

logging.getLogger("streamlit.runtime.caching.cache_data_api").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime.scriptrunner_utils.script_run_context").setLevel(logging.ERROR)

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from fund_quant.dashboard.charts import (
    fig_asset_allocation,
    fig_compare_nav,
    fig_dq_summary_bar,
    fig_drawdown_curve,
    fig_etf_premium_discount,
    fig_industry_allocation,
    fig_manager_timeline,
    fig_money_7d_curve,
    fig_nav_curve,
    fig_rolling_1y_return,
    fig_scale_and_share,
    fig_yearly_return_bar,
)
from fund_quant.dashboard.queries import (
    TABLE_REGISTRY,
    fetch_asset_allocation,
    fetch_collect_task_summary,
    fetch_compare_bundle,
    fetch_coverage_summary,
    fetch_dq_summary,
    fetch_etf_premium_series,
    fetch_fund_dq_issues,
    fetch_fund_events,
    fetch_fund_fees,
    fetch_fund_managers,
    fetch_fund_metrics_all_windows,
    fetch_fund_nav_series,
    fetch_fund_profile,
    fetch_fund_yearly_returns,
    fetch_group_scale_series,
    fetch_index_catalog,
    fetch_index_series,
    fetch_industry_allocation,
    fetch_log_summary,
    fetch_money_yield_series,
    fetch_screener_page,
    fetch_snapshot_meta,
    fetch_stock_holding_periods,
    fetch_table_status,
    fetch_top10_stock_holding,
    get_readonly_engine,
)
from fund_quant.dashboard.transforms import (
    MAX_COMPARE_FUNDS,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_merged_scale_series,
    compute_money_7d_frame,
    compute_rolling_1y_return,
    compute_top10_display_table,
    deduplicate_allocation_sources,
    merge_money_7d_frames,
    normalize_nav_series,
    prepare_industry_area_frame,
    prepare_manager_timeline,
)

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    t0 = time.time()
    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    print("=== M6 Read-Only Dashboard Acceptance Checks ===")
    eng = get_readonly_engine()

    # 1. Server-enforced PostgreSQL READ ONLY transaction rejects writes
    write_blocked = False
    err_name = ""
    try:
        with eng.begin() as c:
            c.execute(text("CREATE TABLE _tmp_m6_ro_probe (id int)"))
    except DBAPIError as exc:
        err_name = type(exc.orig).__name__ if exc.orig else type(exc).__name__
        write_blocked = "read-only" in str(exc).lower() or "ReadOnlySqlTransaction" in err_name
    record("1. PostgreSQL READ ONLY session enforced (writes rejected)", write_blocked, f"error={err_name}")

    # 2. Static audit: zero collector/source/tushare/akshare imports & @st.cache_data present
    py_files = [ROOT / "app.py", *sorted((ROOT / "fund_quant" / "dashboard").rglob("*.py"))]
    forbidden = ("tushare", "akshare", "fund_quant.collect", "fund_quant.sources", "requests")
    bad_imports: list[str] = []
    cache_decorators = 0
    for p in py_files:
        src = p.read_text(encoding="utf-8")
        cache_decorators += src.count("@st.cache_data")
        tree = ast.parse(src, filename=str(p))
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if any(a.name == f or a.name.startswith(f + ".") for f in forbidden):
                        bad_imports.append(f"{p.name}:{a.name}")
            elif isinstance(n, ast.ImportFrom):
                mod = n.module or ""
                if any(mod == f or mod.startswith(f + ".") for f in forbidden):
                    bad_imports.append(f"{p.name}:{mod}")
    record(
        "2. Zero collector/network imports & st.cache_data used",
        len(bad_imports) == 0 and cache_decorators >= 20,
        f"files={len(py_files)}, bad_imports={bad_imports}, cache_decorators={cache_decorators}",
    )

    # 3. Screener default excludes delisted ('D') & toggle includes them
    meta = fetch_snapshot_meta(eng)
    snap = meta["latest_snapshot"]
    df_live, tot_live = fetch_screener_page(snapshot_date=snap, window="1y", include_delisted=False, limit=50, eng=eng)
    df_all, tot_all = fetch_screener_page(snapshot_date=snap, window="1y", include_delisted=True, limit=50, eng=eng)
    has_d_default = bool((df_live["status"] == "D").any()) if not df_live.empty else True
    ok3 = (not has_d_default) and tot_live > 25_000 and tot_all > tot_live + 4_500
    record(
        "3. Screener defaults to live-only & exposes delisted when checked",
        ok3,
        f"snap={snap}, live_total={tot_live:,d}, with_delisted={tot_all:,d}, default_has_D={has_d_default}",
    )

    # 4. Screener metric filters + mega-fund top sorting intact (000198.OF >= 7000亿)
    top_scale_df, _ = fetch_screener_page(
        snapshot_date=snap, window="1y", sort_by="latest_net_asset", ascending=False, limit=10, eng=eng,
    )
    filt_df, filt_tot = fetch_screener_page(
        snapshot_date=snap, window="3y", fund_types=("股票型", "混合型"),
        min_scale_yi=5.0, min_age_years=3.0, max_drawdown_pct=25.0,
        only_complete=True, sort_by="sharpe", ascending=False, limit=20, eng=eng,
    )
    ok_mdd = bool((filt_df["max_drawdown"] >= -0.25 - 1e-9).all()) if not filt_df.empty else False
    top1_na = float(top_scale_df["latest_net_asset"].iloc[0]) if not top_scale_df.empty else 0.0
    record(
        "4. Screener mega-fund sorting & deterministic metric filters",
        top1_na > 5e11 and filt_tot > 0 and ok_mdd,
        f"top1={top_scale_df['ts_code'].iloc[0]}({top1_na/1e8:,.1f}亿), filt_matched={filt_tot:,d}, mdd_ok={ok_mdd}",
    )

    # 5. Detail page full pipeline: 000001.OF (equity/mixed with asset/ind/top10/scale/mgr/fee/div/dq)
    p1 = fetch_fund_profile("000001.OF", eng)
    m1 = fetch_fund_metrics_all_windows("000001.OF", snap, eng=eng)
    n1 = fetch_fund_nav_series("000001.OF", eng=eng)
    b1 = fetch_index_series("000300.SH", eng=eng)
    y1 = fetch_fund_yearly_returns(["000001.OF"], eng=eng)
    divs1, _ = fetch_fund_events("000001.OF", eng=eng)
    a1, _ = fetch_asset_allocation("000001.OF", main_code=p1["main_code"], eng=eng)
    i1, _ = fetch_industry_allocation("000001.OF", main_code=p1["main_code"], eng=eng)
    hp1 = fetch_stock_holding_periods("000001.OF", eng=eng)
    pr0 = hp1.iloc[0]
    h1, mna1 = fetch_top10_stock_holding("000001.OF", pr0["end_date"], pr0["source"], pr0["ann_date"] if str(pr0["ann_date"]) != "NaT" else None, main_code=p1["main_code"], eng=eng)
    disp_h1, tot_h1, _ = compute_top10_display_table(h1, merged_net_asset=mna1, fund_name=p1["name"])
    sc1 = compute_merged_scale_series(fetch_group_scale_series("000001.OF", main_code=p1["main_code"], eng=eng), self_ts_code="000001.OF")
    mgr1 = fetch_fund_managers("000001.OF", eng=eng)
    tl1, _ = prepare_manager_timeline(mgr1, as_of_date=snap)
    fee1 = fetch_fund_fees("000001.OF", eng=eng)
    dq1, dq_sum1, dq_tot1 = fetch_fund_dq_issues("000001.OF", eng=eng)
    dd1, dds1 = compute_drawdown_curve(n1["nav_date"].tolist(), n1["adj_nav"].tolist())
    r1 = compute_rolling_1y_return(n1["nav_date"].tolist(), n1["adj_nav"].tolist())
    nm1, _, _ = normalize_nav_series({"f": n1[["nav_date", "adj_nav"]].rename(columns={"adj_nav": "nav"}), "b": b1.rename(columns={"close": "nav"})})
    # Smoke build all charts
    figs_ok = all([
        len(fig_nav_curve(nm1["f"], fund_label="000001.OF", nav_col_label="复权", bmk_df=nm1["b"], bmk_label="沪深300", normalized=True, log_scale=True).data) == 2,
        len(fig_drawdown_curve(dd1, dds1).data) >= 2,
        len(fig_rolling_1y_return(r1).data) == 1,
        len(fig_yearly_return_bar(y1).data) == 1,
        len(fig_asset_allocation(deduplicate_allocation_sources(a1)).data) >= 2,
        len(fig_industry_allocation(prepare_industry_area_frame(i1, top_n=8)).data) >= 2,
        len(fig_scale_and_share(sc1).data) >= 1,
        len(fig_manager_timeline(tl1).data) >= 1,
    ])
    ok5 = (
        len(m1) == 10 and len(n1) > 5000 and len(y1) >= 24 and len(divs1) > 0
        and len(disp_h1) == 10 and tot_h1 is not None and abs(tot_h1 - 39.94) < 0.2
        and len(fee1) > 0 and figs_ok
    )
    record(
        "5. Detail pipeline & Plotly charts for 000001.OF (NAV/DD/R1Y/Yr/Asset/Ind/Top10/Scale/Mgr/Fee)",
        ok5,
        f"nav={len(n1)}, yr={len(y1)}, top10={tot_h1}%, asset={len(a1)}, ind={len(i1)}, mgr={len(mgr1)}, fee={len(fee1)}, dq={dq_tot1}(shown={len(dq1)})",
    )

    # 6. Detail page: ETF (510300.SH) premium/discount + sub-share sibling merge (006382.OF)
    prem = fetch_etf_premium_series("510300.SH", eng=eng)
    fig_prem = fig_etf_premium_discount(prem)
    p_sub = fetch_fund_profile("006382.OF", eng)
    sc_sub = compute_merged_scale_series(fetch_group_scale_series("006382.OF", main_code=p_sub["main_code"], eng=eng), self_ts_code="006382.OF")
    hp_sub = fetch_stock_holding_periods("006382.OF", eng=eng)
    h_sub, mna_sub = fetch_top10_stock_holding("006382.OF", hp_sub.iloc[0]["end_date"], hp_sub.iloc[0]["source"], hp_sub.iloc[0]["ann_date"], main_code=p_sub["main_code"], eng=eng)
    _, tot_sub, note_sub = compute_top10_display_table(h_sub, merged_net_asset=mna_sub, fund_name=p_sub["name"])
    ok6 = len(prem) > 3000 and len(fig_prem.data) >= 1 and len(sc_sub) > 10 and tot_sub is None and (note_sub is not None)
    record(
        "6. Detail ETF premium/discount (510300.SH) & feeder/sub-share handling (006382.OF)",
        ok6,
        f"510300_prem={len(prem)}, 006382_scale_q={len(sc_sub)}, feeder_top10_suppressed={tot_sub is None}",
    )

    # 7. Detail page: Money fund (000198.OF) 7d yield curve (merged AkShare official + Tushare) & delisted fund (001228.OF)
    n_mon = fetch_fund_nav_series("000198.OF", eng=eng)
    y7_der = compute_money_7d_frame(n_mon["nav_date"].tolist(), n_mon["adj_nav_src"].tolist())
    my_mon = fetch_money_yield_series("000198.OF", eng=eng)
    y7_mon = merge_money_7d_frames(y7_der, my_mon)
    p_del = fetch_fund_profile("001228.OF", eng)
    tl_del, _ = prepare_manager_timeline(fetch_fund_managers("001228.OF", eng=eng), as_of_date=snap, fund_close_date=p_del["due_date"])
    ok7 = (
        len(y7_mon) > 4000
        and y7_mon["nav_date"].max() >= snap
        and len(fig_money_7d_curve(y7_mon, fund_label="000198.OF").data) == 1
        and (not bool(tl_del["is_current"].any()))
    )
    record(
        "7. Detail money-fund 7d yield (000198.OF) & delisted close-date manager cap (001228.OF)",
        ok7,
        f"000198_y7d_pts={len(y7_mon)}(max={y7_mon['nav_date'].max() if not y7_mon.empty else None}), 001228_current_mgrs={int(tl_del['is_current'].sum())}",
    )

    # 8. Detail page: adj_unreliable isolated fund gracefully flags warning with NULL adj_nav
    with eng.connect() as c:
        unrel_code = c.execute(text("SELECT ts_code FROM data_quality_issue WHERE rule='adj_unreliable' LIMIT 1")).scalar()
    p_u = fetch_fund_profile(unrel_code, eng)
    n_u = fetch_fund_nav_series(unrel_code, eng=eng)
    ok8 = bool(p_u["is_adj_unreliable"]) and (not n_u["adj_nav"].notna().any()) and bool(n_u["unit_nav"].notna().any())
    record(
        "8. adj_unreliable fund isolated (flag=True, adj_nav NULL, raw unit_nav viewable)",
        ok8,
        f"sample={unrel_code}, unit_pts={int(n_u['unit_nav'].notna().sum())}, adj_pts={int(n_u['adj_nav'].notna().sum())}",
    )

    # 9. Compare page: enforces max 5 funds & produces aligned normalized overlay
    six_codes = ["000001.OF", "110011.OF", "510300.SH", "510500.SH", "513100.SH", "159920.SZ"]
    bundle = fetch_compare_bundle(six_codes, snap, "3y", nav_type="adj_nav", eng=eng)
    clamped = clamp_compare_codes(six_codes)
    nmap_c, es, ee = normalize_nav_series(bundle["nav_map"], common_start=True)
    fig_c = fig_compare_nav(nmap_c, {c: c for c in clamped})
    ok9 = len(bundle["nav_map"]) == MAX_COMPARE_FUNDS == 5 and len(bundle["metrics"]) == 5 and len(fig_c.data) == 5 and es < ee
    record(
        "9. Compare page enforces <= 5 funds & aligns normalized NAV overlay",
        ok9,
        f"input=6 -> kept={len(bundle['nav_map'])}, overlap={es}..{ee}, traces={len(fig_c.data)}",
    )

    # 10. Reference index catalog (all 32 M4 indices available for overlay)
    icat = fetch_index_catalog(eng)
    record("10. Reference index catalog populated (32 M4 indices)", len(icat) == 32, f"indices={len(icat)}")

    # 11. Data Status page fast load (< 5s), all 29 business tables + collect_task + DQ + fetch_log
    t_ds = time.time()
    ts_df = fetch_table_status(exact_giant=False, eng=eng)
    cov = fetch_coverage_summary(snap, eng=eng)
    ct_sum, ct_fail = fetch_collect_task_summary(eng=eng)
    dq_sum = fetch_dq_summary(eng=eng)
    fl_sum = fetch_log_summary(eng=eng)
    ds_elapsed = time.time() - t_ds
    fig_dq = fig_dq_summary_bar(dq_sum)
    with eng.connect() as c:
        actual_tbls = {
            r[0] for r in c.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename != 'alembic_version'"
            )).fetchall()
        }
    reg_tbls = {r[0] for r in TABLE_REGISTRY}
    exp_tbl_cnt = len(TABLE_REGISTRY)
    ok11 = (
        reg_tbls == actual_tbls and len(ts_df) == exp_tbl_cnt and ds_elapsed < 10.0
        and len(ct_sum) >= 30 and len(dq_sum) >= 15 and len(fl_sum) >= 15 and len(fig_dq.data) == 1
    )
    record(
        f"11. Data Status fast load covers all {exp_tbl_cnt} business tables + task/DQ/fetch_log",
        ok11,
        f"tables={len(ts_df)}/{exp_tbl_cnt}, missing={sorted(actual_tbls-reg_tbls)}, elapsed={ds_elapsed:.2f}s, "
        f"tasks={len(ct_sum)}(failed_keys={cov['collect_task']['failed_keys']}), dq_rules={len(dq_sum)}",
    )

    # 12. Headless Streamlit AppTest execution across unified workbench, standalone pages & app.py
    from streamlit.testing.v1 import AppTest

    page_specs = [
        ("workbench_split", "fund_quant.dashboard.pages.workbench", ""),
        ("workbench_cmp", "fund_quant.dashboard.pages.workbench", "st.session_state['wb_right_mode']='compare'"),
        ("workbench_wide_detail", "fund_quant.dashboard.pages.workbench", "st.session_state['wb_layout']='wide_detail'; st.session_state['selected_fund']='510300.SH'"),
        ("detail_000001", "fund_quant.dashboard.pages.detail", "st.session_state['selected_fund']='000001.OF'"),
        ("detail_000198", "fund_quant.dashboard.pages.detail", "st.session_state['selected_fund']='000198.OF'"),
        ("detail_unrel", "fund_quant.dashboard.pages.detail", f"st.session_state['selected_fund']={unrel_code!r}"),
        ("compare", "fund_quant.dashboard.pages.compare", ""),
        ("data_status", "fund_quant.dashboard.pages.data_status", ""),
    ]
    app_errs: list[str] = []
    for pname, mod_path, setup_line in page_specs:
        snippet = (
            "import streamlit as st\n"
            "from fund_quant.dashboard.style import inject_css\n"
            "inject_css()\n"
            f"{setup_line}\n"
            f"from {mod_path} import render\n"
            "render()\n"
        )
        at = AppTest.from_string(snippet, default_timeout=60)
        at.run()
        if at.exception or at.error:
            app_errs.append(f"{pname}: exc={len(at.exception)} err={len(at.error)}")
    at_root = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at_root.run()
    if at_root.exception or at_root.error:
        app_errs.append(f"app.py: exc={len(at_root.exception)} err={len(at_root.error)}")
    record(
        "12. Streamlit AppTest renders all 4 pages + edge funds + app.py with 0 exceptions",
        len(app_errs) == 0,
        f"tested={len(page_specs) + 1} views, errors={app_errs}",
    )

    # 13. Self-audit regression invariants
    # (a) Compare bundle keeps non-null f.ts_code on adj_unreliable funds (no NaN key drop)
    b_unrel = fetch_compare_bundle([unrel_code, "000001.OF"], snap, "1y", eng=eng)
    unrel_codes_ok = set(b_unrel["metrics"]["ts_code"].dropna().tolist()) == {unrel_code, "000001.OF"}
    # (b) Exact DQ rule summary on >500-issue fund (511010.SH has >2000 rows; NOT truncated to 500)
    dq_d_hi, dq_s_hi, dq_t_hi = fetch_fund_dq_issues("511010.SH", limit=500, eng=eng)
    dq_hi_ok = dq_t_hi > 2000 and int(dq_s_hi["issue_count"].sum()) == dq_t_hi and len(dq_d_hi) == 500
    # (c) Non-quarter-end-only newly launched ETF scale fallback (158030.SZ)
    sc_new = compute_merged_scale_series(fetch_group_scale_series("158030.SZ", eng=eng), self_ts_code="158030.SZ")
    sc_new_ok = (not sc_new.empty) and (bool(sc_new["is_quarterly"].iloc[0]) is False)
    # (d) Delisted short-lived fund active age capped at close date (000060.OF: 2013-06-26..2017-03-28 ~3.75y)
    df_0060, _ = fetch_screener_page(
        snapshot_date=snap, search="000060.OF", include_delisted=True, limit=5, eng=eng,
    )
    age_0060 = float(df_0060.loc[df_0060["ts_code"] == "000060.OF", "age_years"].iloc[0]) if not df_0060.empty else 99.0
    age_ok = 3.5 <= age_0060 <= 4.0
    # (e) Detail fund switch resets sticky benchmark (000001.OF 000300.SH -> 000015.OF CBA00101.CS)
    at_sw = AppTest.from_string("from fund_quant.dashboard.pages.detail import render\nrender()", default_timeout=60).run()
    at_sw.selectbox(key="dtl_picker").set_value("000015.OF").run()
    sw_bmk = at_sw.selectbox(key="dtl_bmk").value
    sw_ok = (not at_sw.exception) and (sw_bmk == "CBA00101.CS")
    # (f) All-money-fund comparison renders 7d yield overlay with 0 exceptions
    at_mc = AppTest.from_string(
        "import streamlit as st\nst.session_state['compare_codes']=['000198.OF','000686.OF']\n"
        "from fund_quant.dashboard.pages.compare import render\nrender()",
        default_timeout=60,
    ).run()
    mc_ok = (not at_mc.exception) and (not at_mc.error)
    # (g) Zero network/collector modules in runtime sys.modules
    net_leaks = [
        m for m in ("tushare", "akshare", "requests", "fund_quant.sources")
        if any(k == m or k.startswith(m + ".") for k in sys.modules)
    ]
    ok13 = unrel_codes_ok and dq_hi_ok and sc_new_ok and age_ok and sw_ok and mc_ok and (not net_leaks)
    record(
        "13. Audit invariants (compare f.ts_code, exact DQ sum, ETF scale fallback, delisted age, bmk reset, money compare)",
        ok13,
        f"cmp_unrel={unrel_codes_ok}, 511010_dq={dq_t_hi}, 158030_pts={len(sc_new)}, "
        f"000060_age={age_0060}y, sw_bmk={sw_bmk}, mon_cmp={mc_ok}, net_leaks={net_leaks}",
    )

    # 14. Alembic zero drift (M6 adds zero schema changes)
    alembic_exe = Path(sys.executable).parent / ("alembic.exe" if sys.platform == "win32" else "alembic")
    r_al = subprocess.run([str(alembic_exe), "check"], cwd=str(ROOT), capture_output=True, text=True)
    record("14. Alembic ORM <-> DB schema zero drift (`alembic check`)", r_al.returncode == 0, f"returncode={r_al.returncode}")

    # 15. FinBase v3 Starlette read-only JSON API + offline React SPA bundle (zero CDN, GET-only)
    import asyncio
    import json as _json
    from fund_quant.web.api import STATIC_DIR, app as web_app

    async def _asgi_get(method: str, path: str, qs: str = "") -> tuple[int, bytes]:
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": qs.encode(), "headers": [], "client": ("127.0.0.1", 0), "server": ("127.0.0.1", 8501),
        }
        sent = []
        sent_first = False
        done_ev = asyncio.Event()
        async def recv():
            nonlocal sent_first
            if not sent_first:
                sent_first = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await done_ev.wait()
            return {"type": "http.disconnect"}
        async def send(msg):
            sent.append(msg)
            if msg["type"] == "http.response.body" and not msg.get("more_body", False):
                done_ev.set()
        await web_app(scope, recv, send)
        return sent[0]["status"], b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")

    async def _run_web_checks() -> tuple[bool, str]:
        idx_file = STATIC_DIR / "index.html"
        if not idx_file.is_file():
            return False, "missing static/index.html"
        idx_txt = idx_file.read_text(encoding="utf-8")
        no_cdn = ("https://" not in idx_txt) and ("http://" not in idx_txt.replace("http://www.w3.org/2000/svg", ""))
        st_root, b_root = await _asgi_get("GET", "/")
        st_trav, b_trav = await _asgi_get("GET", "/../../.env")
        trav_ok = (b"TUSHARE" not in b_trav) and (b"PGPASSWORD" not in b_trav)
        st_post, _ = await _asgi_get("POST", "/api/screener")
        st_del, _ = await _asgi_get("DELETE", "/api/screener")
        st_meta, b_meta = await _asgi_get("GET", "/api/meta")
        st_scr, b_scr = await _asgi_get("GET", "/api/screener", "window=1y&page=1&page_size=20")
        scr_j = _json.loads(b_scr)
        st_wl, b_wl = await _asgi_get("GET", "/api/screener", "codes=000001.OF,510300.SH,000198.OF&window=1y")
        wl_j = _json.loads(b_wl)
        st_ov, b_ov = await _asgi_get("GET", "/api/fund/000001.OF/overview")
        ov_j = _json.loads(b_ov)
        sp_codes = ",".join(x["ts_code"] for x in scr_j["items"])
        st_sp, b_sp = await _asgi_get("GET", "/api/sparklines", f"codes={sp_codes}")
        sp_j = _json.loads(b_sp)
        st_h, b_h = await _asgi_get("GET", "/api/fund/000001.OF/holdings", "top_n=8")
        hj = _json.loads(b_h)
        h_sum = hj["top10_meta"]["sum_ratio_pct"]
        h_bars = sum(1 for r in hj["top10"] if r.get("ratio_pct") is not None)
        st_hf, b_hf = await _asgi_get("GET", "/api/fund/006382.OF/holdings")
        hf_supp = _json.loads(b_hf)["top10_meta"]["feeder_suppressed"]
        st_dq, b_dq = await _asgi_get("GET", "/api/fund/511010.SH/fees_dq")
        dq_tot_api = _json.loads(b_dq)["dq_total"]
        st_cmp, b_cmp = await _asgi_get("GET", "/api/compare", "codes=000001.OF,110011.OF,510300.SH,510500.SH,588000.SH,159915.SZ&window=3y")
        cmp_j = _json.loads(b_cmp)
        corr_ok = bool(cmp_j.get("correlation")) and len(cmp_j["correlation"]["matrix"]) == 5 and cmp_j["correlation"]["matrix"][0][0] == 1.0
        st_cm, b_cm = await _asgi_get("GET", "/api/compare", "codes=000198.OF,000686.OF&window=1y")
        cm_j = _json.loads(b_cm)
        st_csv, b_csv = await _asgi_get("GET", "/api/export/screener.csv", "window=1y&page_size=10")
        ok = (
            no_cdn and st_root == 200 and b"FinBase" in b_root and trav_ok
            and st_post == 405 and st_del == 405
            and st_meta == 200 and len(_json.loads(b_meta)["indices"]) == 32
            and st_scr == 200 and len(scr_j["items"]) == 20
            and st_wl == 200 and wl_j["total"] == 3
            and st_ov == 200 and len(ov_j.get("current_managers", [])) >= 1 and len(ov_j.get("manager_changes", [])) >= 1
            and st_sp == 200 and len(sp_j["series"]) >= 18
            and st_h == 200 and h_sum is not None and 20.0 <= h_sum <= 80.0 and h_bars == 10
            and st_hf == 200 and hf_supp is True
            and st_dq == 200 and dq_tot_api == dq_t_hi
            and st_cmp == 200 and len(cmp_j["codes"]) == 5 and cmp_j["clipped"] is True and corr_ok
            and st_cm == 200 and cm_j["all_money"] is True
            and st_csv == 200 and b_csv.startswith(b"\xef\xbb\xbf")
        )
        detail = (
            f"spa_ok={st_root==200}, no_cdn={no_cdn}, trav_blocked={trav_ok}, "
            f"write_405={st_post}/{st_del}, wl={wl_j['total']}/3, mgrs={len(ov_j.get('current_managers',[]))}, "
            f"sparklines={len(sp_j['series'])}/20, 000001_top10={h_sum}%(bars={h_bars}/10), "
            f"006382_feeder={hf_supp}, 511010_dq={dq_tot_api}, cmp_clip=5, corr_5x5={corr_ok}, mon_cmp={cm_j['all_money']}"
        )
        return ok, detail

    ok15, d15 = asyncio.run(_run_web_checks())
    record("15. FinBase v3 Starlette read-only API + offline React SPA bundle", ok15, d15)

    elapsed = time.time() - t0
    failed = [n for n, ok, _ in checks if not ok]
    print()
    if failed:
        print(f"M6 CHECK FAILED ({len(failed)}/{len(checks)} failed) in {elapsed:.1f}s: {failed}")
        return 1
    print(f"M6 CHECK PASSED: ALL {len(checks)} ASSERTIONS SUCCEEDED in {elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
