"""Offline unit tests for Milestone 6 visualization transforms, charts & read-only guardrails.

Zero DB access and zero network calls.
"""
from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fund_quant.dashboard.charts import (
    fig_asset_allocation,
    fig_compare_drawdown,
    fig_compare_money_7d,
    fig_compare_nav,
    fig_compare_yearly_bar,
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
from fund_quant.dashboard.transforms import (
    MAX_COMPARE_FUNDS,
    QUICK_LENSES,
    build_compare_matrix_html,
    build_screener_where_sql,
    clamp_compare_codes,
    compute_drawdown_curve,
    compute_merged_scale_series,
    compute_money_7d_frame,
    compute_return_correlation_matrix,
    compute_rolling_1y_return,
    compute_top10_display_table,
    date_range_preset,
    deduplicate_allocation_sources,
    escape_ilike,
    truncate_fund_name,
    format_pct,
    format_rank,
    format_ratio,
    format_yi,
    normalize_nav_series,
    prepare_industry_area_frame,
    prepare_manager_timeline,
    resolve_sort_sql,
    value_tone,
)

ROOT = Path(__file__).resolve().parent.parent


def test_formatting_helpers_handle_none_nan_and_units():
    assert format_pct(0.1234, 2, signed=True) == "+12.34%"
    assert format_pct(-0.05, 2, signed=True) == "-5.00%"
    assert format_pct(1.4, 2, already_pct=True) == "1.40%"
    assert format_pct(None) == "—"
    assert format_pct(float("nan")) == "—"
    assert format_pct(float("inf")) == "—"
    assert format_ratio(1.23456, 3) == "1.235"
    assert format_ratio(pd.NA) == "—"
    assert format_yi(708_152_403_144.52, 2) == "7,081.52 亿"
    assert format_yi(None) == "—"
    assert format_rank(5, 100, 0.05) == "5 / 100（前 5.0%）"
    assert format_rank(None, 100) == "—"


def test_compute_drawdown_curve_matches_hand_calculation():
    ds = [date(2025, 1, 1) + timedelta(days=i) for i in range(6)]
    navs = [1.0, 1.2, 0.9, 1.08, 1.2, 1.14]
    ddf, summ = compute_drawdown_curve(ds, navs)
    assert len(ddf) == 6
    assert summ is not None
    assert summ["max_drawdown"] == pytest.approx(-0.25)
    assert summ["peak_date"] == ds[1]
    assert summ["trough_date"] == ds[2]
    assert summ["recovery_date"] == ds[4]
    assert summ["current_drawdown"] == pytest.approx(1.14 / 1.2 - 1.0)
    fig = fig_drawdown_curve(ddf, summ)
    assert len(fig.data) >= 2


def test_compute_rolling_1y_return_and_blackout_guard():
    # Regular daily-ish series spanning 400 days (step=10d)
    ds = [date(2024, 1, 1) + timedelta(days=i * 10) for i in range(41)]
    navs = [1.0 * (1.005 ** i) for i in range(41)]
    rdf = compute_rolling_1y_return(ds, navs, window_days=365, max_lag_days=45)
    assert not rdf.empty
    # At t = day 370 (index 37), target = day 5 -> latest <= day 5 is day 0 (index 0, lag=5 <= 45)
    row0 = rdf.iloc[0]
    assert row0["nav_date"] == ds[37]
    assert row0["start_date"] == ds[0]
    assert row0["rolling_return"] == pytest.approx(navs[37] / navs[0] - 1.0)

    # 8-year blackout (006083.OF-style): must emit ZERO rolling 1y points!
    ds_gap = [date(2018, 12, 31), date(2026, 11, 30), date(2026, 12, 1)]
    rdf_gap = compute_rolling_1y_return(ds_gap, [1.0, 1.01, 1.02])
    assert rdf_gap.empty


def test_normalize_nav_series_common_start_and_no_ffill():
    # Fund A starts 2024-01-01; Fund B starts 2024-06-01 (and skips 2024-07-01)
    df_a = pd.DataFrame({
        "nav_date": [date(2024, 1, 1), date(2024, 6, 1), date(2024, 7, 1), date(2024, 12, 1)],
        "nav": [1.0, 2.0, 2.2, 2.5],
    })
    df_b = pd.DataFrame({
        "nav_date": [date(2024, 6, 1), date(2024, 12, 1)],
        "nav": [10.0, 12.0],
    })
    nmap, eff_s, eff_e = normalize_nav_series({"A": df_a, "B": df_b}, common_start=True, base=1.0)
    assert eff_s == date(2024, 6, 1)
    assert eff_e == date(2024, 12, 1)
    assert len(nmap["A"]) == 3
    assert len(nmap["B"]) == 2  # strictly NO forward-fill!
    assert nmap["A"]["norm"].iloc[0] == pytest.approx(1.0)
    assert nmap["A"]["norm"].iloc[-1] == pytest.approx(1.25)
    assert nmap["B"]["cum_return"].iloc[-1] == pytest.approx(0.20)

    # Non-overlapping series gracefully falls back to individual starts
    df_c = pd.DataFrame({"nav_date": [date(2020, 1, 1), date(2020, 6, 1)], "nav": [1.0, 1.1]})
    nmap2, _, _ = normalize_nav_series({"B": df_b, "C": df_c}, common_start=True)
    assert len(nmap2) == 2
    assert nmap2["C"]["norm"].iloc[0] == pytest.approx(1.0)


def test_clamp_compare_codes_enforces_max_five():
    raw = ["000001.OF", "110011.OF", "000001.OF", "510300.SH", "510500.SH", "513100.SH", "159920.SZ"]
    out = clamp_compare_codes(raw)
    assert len(out) == MAX_COMPARE_FUNDS == 5
    assert out == ["000001.OF", "110011.OF", "510300.SH", "510500.SH", "513100.SH"]


def test_screener_where_sql_defaults_exclude_delisted_and_whitelist_sort():
    where, params = build_screener_where_sql()
    assert params["statuses"] == ["L"]
    assert "IS NULL" not in where

    where_d, params_d = build_screener_where_sql(
        include_delisted=True,
        include_unknown_status=True,
        max_drawdown_pct=20.0,
        min_scale_yi=10.0,
        min_age_years=3.0,
        snapshot_date=date(2026, 12, 2),
        search="沪深300",
    )
    assert params_d["statuses"] == ["L", "D"]
    assert "IS NULL" in where_d
    assert params_d["min_mdd"] == pytest.approx(-0.20)
    assert params_d["min_na"] == pytest.approx(1e9)
    assert params_d["min_age_d"] == int(round(3.0 * 365.25))
    assert params_d["q"] == "%沪深300%"

    # SQL injection attempt on sort_by falls back strictly to allow-listed column
    assert resolve_sort_sql("total_return; DROP TABLE fund;--", ascending=False).startswith("m.latest_net_asset DESC")
    assert resolve_sort_sql("peer_percentile", ascending=True) == "m.peer_percentile ASC NULLS LAST, f.ts_code ASC"


def test_deduplicate_allocation_and_top_n_industry():
    df = pd.DataFrame({
        "end_date": [date(2026, 9, 30)] * 4,
        "ann_date": [None, None, None, None],
        "source": ["akshare_xq", "akshare_xq", "akshare_cninfo", "akshare_cninfo"],
        "asset_type": ["股票", "债券", "股票", "债券"],
        "ratio": [80.0, 15.0, 79.5, 15.5],
    })
    dedup = deduplicate_allocation_sources(df)
    assert len(dedup) == 2
    assert set(dedup["source"]) == {"akshare_xq"}
    assert dedup["ratio"].sum() == pytest.approx(95.0)

    ind_df = pd.DataFrame({
        "end_date": [date(2026, 9, 30)] * 5,
        "source": ["akshare"] * 5,
        "industry": ["A", "B", "C", "D", "E"],
        "nav_ratio": [30.0, 20.0, 15.0, 5.0, 3.0],
    })
    area = prepare_industry_area_frame(ind_df, top_n=3)
    assert set(area["industry"]) == {"A", "B", "C", "其他行业"}
    other_v = float(area.loc[area["industry"] == "其他行业", "nav_ratio"].iloc[0])
    assert other_v == pytest.approx(8.0)


def test_top10_display_table_uses_merged_na_and_suppresses_ts_feeder():
    df_h = pd.DataFrame({
        "rank": [1, 2],
        "symbol": ["600519.SH", "300750.SZ"],
        "stock_name": ["贵州茅台", "宁德时代"],
        "mkv": [10_000_000.0, 6_000_000.0],  # 16M RMB
        "amount": [1000.0, 2000.0],
        "amount_unit": ["股", "股"],
        "stk_mkv_ratio": [50.0, 30.0],
        "source": ["tushare", "tushare"],
    })
    # Regular fund with 40M merged NAV -> 25% + 15% = 40%
    disp, tot, note = compute_top10_display_table(df_h, merged_net_asset=40_000_000.0, fund_name="测试混合-A")
    assert tot == pytest.approx(40.0)
    assert note is None
    assert disp["calc_nav_pct"].tolist() == [25.0, 15.0]

    # ETF feeder fund -> suppressed with clear note
    disp_f, tot_f, note_f = compute_top10_display_table(df_h, merged_net_asset=40_000_000.0, fund_name="华夏中证500ETF联接-A")
    assert tot_f is None
    assert disp_f["calc_nav_pct"].isna().all()
    assert note_f is not None and "联接" in note_f


def test_merged_scale_series_bridges_tushare_regime_shift():
    df_g = pd.DataFrame({
        "ts_code": [
            "001052.OF", "006382.OF", "022958.OF",
            "001052.OF", "006382.OF", "022958.OF",
        ],
        "end_date": [
            date(2026, 3, 31), date(2026, 3, 31), date(2026, 3, 31),
            date(2026, 6, 30), date(2026, 6, 30), date(2026, 6, 30),
        ],
        "net_asset": [
            1.8e9, 0.4e9, 0.2e9,  # per-share -> sum = 2.4e9 (24亿)
            2.5e9, 2.5e9, 2.5e9,  # merged -> max = 2.5e9 (25亿)
        ],
        "fd_share": [100_000.0, 20_000.0, 10_000.0, 105_000.0, 25_000.0, 12_000.0],  # 万份
    })
    sc = compute_merged_scale_series(df_g, self_ts_code="006382.OF")
    assert len(sc) == 2
    assert sc["merged_net_asset_yi"].tolist() == pytest.approx([24.0, 25.0])
    assert sc["self_share_yi"].tolist() == pytest.approx([2.0, 2.5])


def test_manager_timeline_excludes_null_begin_without_fabricating():
    df_m = pd.DataFrame({
        "name": ["张三", "李四", "王五"],
        "person_key": ["张三|A", "李四|A", "王五|A"],
        "begin_date": [date(2020, 1, 1), None, date(2024, 1, 1)],
        "end_date": [date(2023, 12, 31), None, None],
        "edu": ["硕士", "博士", "硕士"],
        "gender": ["M", "F", "M"],
    })
    tl, null_cnt = prepare_manager_timeline(df_m, as_of_date=date(2026, 12, 2))
    assert null_cnt == 1
    assert len(tl) == 2
    assert bool(tl.loc[tl["name"] == "王五", "is_current"].iloc[0]) is True
    assert bool(tl.loc[tl["name"] == "张三", "is_current"].iloc[0]) is False

    # Delisted fund closes open-ended manager bar at close_date
    tl_d, _ = prepare_manager_timeline(df_m, as_of_date=date(2026, 12, 2), fund_close_date=date(2025, 6, 30))
    row_w = tl_d[tl_d["name"] == "王五"].iloc[0]
    assert row_w["plot_end"] == date(2025, 6, 30)
    assert bool(row_w["is_current"]) is False


def test_plotly_chart_builders_smoke():
    ds = [date(2025, 1, 1) + timedelta(days=i * 30) for i in range(6)]
    ndf = pd.DataFrame({"nav_date": ds, "nav": [1.0, 1.05, 1.02, 1.1, 1.15, 1.12]})
    nm, _, _ = normalize_nav_series({"A": ndf, "B": ndf.assign(nav=ndf["nav"] * 1.02)})
    assert fig_nav_curve(nm["A"], fund_label="A", nav_col_label="复权", bmk_df=nm["B"], bmk_label="沪深300", normalized=True, log_scale=True).data
    assert fig_money_7d_curve(compute_money_7d_frame(
        [date(2026, 5, 1) + timedelta(days=i) for i in range(20)],
        10000.0 * (1.00005 ** np.arange(20)),
    ), fund_label="000198.OF").data
    assert fig_rolling_1y_return(pd.DataFrame({"nav_date": ds[:2], "start_date": ds[:2], "rolling_return": [0.1, -0.05]})).data
    assert fig_yearly_return_bar(pd.DataFrame({
        "year": [2024, 2025], "is_full_year": [True, False], "total_return": [0.12, -0.03],
        "peer_rank": [10, None], "peer_count": [100, None], "peer_percentile": [0.1, None],
    })).data
    assert fig_etf_premium_discount(pd.DataFrame({
        "trade_date": ds[:2], "premium_rate": [0.005, 0.35], "is_outlier": [False, True],
    })).data
    assert fig_asset_allocation(pd.DataFrame({"end_date": [ds[0], ds[0]], "asset_type": ["股票", "现金"], "ratio": [85.0, 15.0]})).data
    assert fig_industry_allocation(pd.DataFrame({"end_date": [ds[0], ds[0]], "industry": ["电子", "其他行业"], "nav_ratio": [40.0, 20.0]})).data
    assert fig_scale_and_share(pd.DataFrame({"end_date": ds[:2], "merged_net_asset_yi": [10.0, 12.0], "self_share_yi": [8.0, 9.0]})).data
    tl, _ = prepare_manager_timeline(pd.DataFrame({
        "name": ["张三"], "person_key": ["张三|A"], "begin_date": [ds[0]], "end_date": [None], "edu": ["硕士"], "gender": ["M"],
    }), as_of_date=ds[-1])
    assert fig_manager_timeline(tl).data
    assert fig_compare_nav(nm, {"A": "基金A", "B": "指数B"}, show_pct=True, bmk_key="B").data
    assert fig_compare_drawdown({"A": pd.DataFrame({"nav_date": ds, "drawdown": [0.0, 0.0, -0.03, 0.0, 0.0, -0.02]})}, {"A": "基金A"}).data
    assert fig_compare_yearly_bar(pd.DataFrame({"ts_code": ["A"], "year": [2025], "is_money_fund": [False], "total_return": [0.1]}), ["A"], {"A": "基金A"}).data
    assert fig_dq_summary_bar(pd.DataFrame({"table_name": ["fund_nav"], "rule": ["missing_nav_daily"], "issue_count": [100]})).data
    assert date_range_preset(date(2026, 12, 2), "今年以来") == date(2025, 12, 31)
    assert date_range_preset(date(2026, 12, 2), "全部") is None


def test_dashboard_static_readonly_and_no_collector_imports():
    """Verify zero collector/source imports and zero SQL write verbs in dashboard code."""
    forbidden_roots = {"tushare", "akshare", "requests"}
    forbidden_sub = ("fund_quant.collect", "fund_quant.sources", "tushare_client", "akshare_client")
    py_files = [ROOT / "app.py", *sorted((ROOT / "fund_quant" / "dashboard").rglob("*.py"))]
    assert len(py_files) >= 8
    for p in py_files:
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots, f"{p}: forbidden import {alias.name}"
                    assert not any(fs in alias.name for fs in forbidden_sub), f"{p}: forbidden import {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod.split(".")[0] not in forbidden_roots, f"{p}: forbidden from-import {mod}"
                assert not any(fs in mod for fs in forbidden_sub), f"{p}: forbidden from-import {mod}"
                for alias in node.names:
                    assert alias.name not in ("upsert", "tushare_client", "akshare_client"), f"{p}: forbidden symbol {alias.name}"


def test_escape_ilike_and_delisted_active_age_sql():
    assert escape_ilike(r"100%_test\x") == r"100\%\_test\\x"
    where, params = build_screener_where_sql(search="50%_ETF", min_age_years=2.0, snapshot_date=date(2026, 12, 2))
    assert params["q"] == r"%50\%\_ETF%"
    assert "ESCAPE '\\'" in where
    assert "f.status = 'D'" in where and "delist_date" in where and "due_date" in where


def test_merged_scale_series_non_quarter_fallback_and_downsample():
    # Newly launched ETF with only non-quarter-end daily shares -> must NOT return empty!
    ds = [date(2026, 10, 8) + timedelta(days=i) for i in range(15)]
    df_new = pd.DataFrame({
        "ts_code": ["158030.SZ"] * len(ds),
        "end_date": ds,
        "net_asset": [None] * len(ds),
        "fd_share": [50_000.0 + i * 100.0 for i in range(len(ds))],  # 万份
    })
    sc = compute_merged_scale_series(df_new, self_ts_code="158030.SZ")
    assert len(sc) == len(ds)
    assert bool(sc["is_quarterly"].iloc[0]) is False
    assert sc["self_share_yi"].iloc[0] == pytest.approx(5.0)

    # Long (> 120 pts) non-quarter-end daily series -> downsamples cleanly to month-ends + bounds
    ds_long = [
        d for i in range(260)
        if ((d := date(2025, 1, 2) + timedelta(days=i)).month, d.day) not in {(3, 31), (6, 30), (9, 30), (12, 31)}
    ]
    df_long = pd.DataFrame({
        "ts_code": ["159999.SZ"] * len(ds_long),
        "end_date": ds_long,
        "net_asset": [None] * len(ds_long),
        "fd_share": [10_000.0] * len(ds_long),
    })
    sc_long = compute_merged_scale_series(df_long, self_ts_code="159999.SZ")
    assert 8 <= len(sc_long) <= 15
    assert sc_long["end_date"].iloc[0] == ds_long[0]
    assert sc_long["end_date"].iloc[-1] == ds_long[-1]


def test_fig_compare_money_7d_and_yearly_money_bar():
    ds = [date(2026, 5, 1) + timedelta(days=i) for i in range(25)]
    y_a = compute_money_7d_frame(ds, 10000.0 * (1.00004 ** np.arange(len(ds))))
    y_b = compute_money_7d_frame(ds, 10000.0 * (1.00005 ** np.arange(len(ds))))
    fig = fig_compare_money_7d({"A": y_a, "B": y_b}, {"A": "货基A", "B": "货基B"})
    assert len(fig.data) == 2

    yr_m = pd.DataFrame({
        "ts_code": ["A", "B"],
        "year": [2025, 2025],
        "is_money_fund": [True, True],
        "money_7d_yield_mean": [0.015, 0.018],
    })
    fig_ym = fig_compare_yearly_bar(yr_m, ["A", "B"], {"A": "货基A", "B": "货基B"}, is_money=True)
    assert len(fig_ym.data) == 2


def test_render_page_header_html_escapes_and_zero_unused_imports(monkeypatch):
    from fund_quant.dashboard import style as style_mod

    captured: list[str] = []
    monkeypatch.setattr(style_mod.st, "markdown", lambda body, **kw: captured.append(body))
    style_mod.render_page_header("<script>alert(1)</script>", "S&P 500 <b>raw</b>", badges=[("A&B", "blue")])
    assert captured and "<script>" not in captured[0] and "&lt;script&gt;" in captured[0]
    assert "S&amp;P 500 &lt;b&gt;raw&lt;/b&gt;" in captured[0]
    assert "A&amp;B" in captured[0]

    # Zero unused imports across all dashboard/web modules & app.py (HANDOFF §8)
    py_files = [
        ROOT / "app.py",
        *sorted((ROOT / "fund_quant" / "dashboard").rglob("*.py")),
        *sorted((ROOT / "fund_quant" / "web").rglob("*.py")),
    ]
    for p in py_files:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        imports = {}
        exported: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    imports[a.asname or a.name.split(".")[0]] = n.lineno
            elif isinstance(n, ast.ImportFrom) and n.module != "__future__":
                for a in n.names:
                    imports[a.asname or a.name] = n.lineno
            elif isinstance(n, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets):
                    if isinstance(n.value, (ast.List, ast.Tuple)):
                        for elt in n.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                exported.add(elt.value)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | exported
        unused = [f"{k}@L{ln}" for k, ln in imports.items() if k not in used and not k.startswith("_")]
        assert not unused, f"{p}: unused imports {unused}"


def test_quick_lenses_and_compare_matrix_html_escaping_and_extremes():
    # Every quick lens must map strictly to deterministic filter keys (zero scoring)
    allowed_lens_keys = {"fund_types", "markets", "min_scale_yi", "max_fee_pct", "min_age_years"}
    assert "全部" in QUICK_LENSES and "非货主力" in QUICK_LENSES and len(QUICK_LENSES) >= 8
    for lname, cfg in QUICK_LENSES.items():
        assert set(cfg.keys()).issubset(allowed_lens_keys), f"Unexpected lens keys in {lname}: {cfg}"

    assert value_tone(0.05) == "pos"
    assert value_tone(-0.02) == "neg"
    assert value_tone(0.0) == ""
    assert value_tone(None) == "muted"

    html_out = build_compare_matrix_html(
        ["A", "B"],
        {"A": "基金<A>&1", "B": "基金B"},
        ("#1E56A0", "#C87D20"),
        [
            ("收益", [
                {"label": "区间收益", "texts": ["+10.00%", "-5.00%"], "nums": [0.10, -0.05], "extreme": "max", "signed_color": True},
                {"label": "费率", "texts": ["1.20%", "0.50%"], "nums": [1.20, 0.50], "extreme": "min"},
            ]),
        ],
        full_labels={"A": "基金<A>&1完整全称", "B": "基金B完整全称"},
    )
    assert "&lt;A&gt;&amp;1" in html_out and "<A>" not in html_out
    assert 'title="基金&lt;A&gt;&amp;1完整全称 (A)"' in html_out
    assert 'class="best pos"' in html_out
    assert 'class="neg"' in html_out
    assert '<td class="best">0.50%</td>' in html_out

    assert truncate_fund_name("华夏成长混合", 10) == "华夏成长混合"
    assert truncate_fund_name("易方达优质精选混合(QDII)", 12) == "易方达优质精选混合…"
    assert truncate_fund_name("华泰柏瑞沪深300ETF", 5) == "华泰柏瑞沪…"
    assert truncate_fund_name("嘉实沪深300ETF联接（LOF）A", 13) == "嘉实沪深300ETF联接…"


def test_web_api_readonly_helpers_and_ast_guardrails():
    from decimal import Decimal
    from fund_quant.web import api as web_api

    # JSON scalar sanitizer strips NaN/Inf/Decimal/date into strict JSON-safe primitives
    assert web_api._clean_scalar(float("nan")) is None
    assert web_api._clean_scalar(float("inf")) is None
    assert web_api._clean_scalar(Decimal("12.34")) == pytest.approx(12.34)
    assert web_api._clean_scalar(date(2026, 12, 2)) == "2026-12-02"
    assert web_api._sanitize_code(" 510300.sh ") == "510300.SH"
    assert web_api._sanitize_code("../../etc/passwd") == ""
    assert web_api._sanitize_code("'; DROP TABLE fund;--") == ""
    assert web_api._norm_preset("1m") == "近1月"
    assert web_api._norm_preset("3y") == "近3年"
    assert web_api._norm_preset("all") == "全部"
    assert date_range_preset(date(2026, 12, 2), "近1月") == date(2026, 11, 1)
    assert date_range_preset(date(2026, 12, 2), "近3月") == date(2026, 9, 1)
    assert len(web_api._downsample_floats(list(range(200)), target=30)) == 30

    # Every API route must be strictly GET-only (HEAD auto-added by Starlette)
    for r in web_api.app.routes:
        methods = getattr(r, "methods", set()) or set()
        assert methods.issubset({"GET", "HEAD"}), f"Non-readonly route method {methods} on {r}"

    # Zero collector/network/streamlit/sqlalchemy imports & zero unused imports inside fund_quant/web/
    banned = {"tushare", "akshare", "requests", "urllib3", "httpx", "aiohttp", "streamlit", "sqlalchemy"}
    for p in sorted((ROOT / "fund_quant" / "web").rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        imports = {}
        exported: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    assert a.name.split(".")[0] not in banned, f"Banned import {a.name} in {p}"
                    imports[a.asname or a.name.split(".")[0]] = n.lineno
            elif isinstance(n, ast.ImportFrom) and n.module != "__future__":
                mod = n.module or ""
                assert mod.split(".")[0] not in banned, f"Banned import {mod} in {p}"
                assert set(mod.split(".")).isdisjoint({"sources", "collect"}), f"Collector import {mod} in {p}"
                for a in n.names:
                    imports[a.asname or a.name] = n.lineno
            elif isinstance(n, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets):
                    if isinstance(n.value, (ast.List, ast.Tuple)):
                        for elt in n.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                exported.add(elt.value)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | exported
        unused = [f"{k}@L{ln}" for k, ln in imports.items() if k not in used and not k.startswith("_")]
        assert not unused, f"{p}: unused imports {unused}"


def test_return_correlation_matrix_exact_and_no_ffill():
    # Build 30 shared dates with exact +1.0 and -1.0 daily-return pairs, plus a sparse series (<20 overlap)
    ds = [date(2026, 1, 2) + timedelta(days=i) for i in range(30)]
    rets_a = np.array([0.01 if i % 2 == 0 else -0.008 for i in range(29)], dtype=float)
    nav_a = np.concatenate([[1.0], np.cumprod(1.0 + rets_a)])
    nav_same = np.concatenate([[2.0], 2.0 * np.cumprod(1.0 + rets_a)])
    nav_opp = np.concatenate([[1.0], np.cumprod(1.0 - rets_a)])
    smap = {
        "A": pd.DataFrame({"nav_date": ds, "nav": nav_a}),
        "B": pd.DataFrame({"nav_date": ds, "nav": nav_same}),
        "C": pd.DataFrame({"nav_date": ds, "nav": nav_opp}),
        "SPARSE": pd.DataFrame({"nav_date": ds[:8], "nav": nav_a[:8]}),
    }
    res = compute_return_correlation_matrix(smap, ["A", "B", "C", "SPARSE"], min_overlap=20)
    m = res["matrix"]
    assert m[0][0] == pytest.approx(1.0)
    assert m[0][1] == pytest.approx(1.0, abs=1e-4)
    assert m[0][2] == pytest.approx(-1.0, abs=1e-4)
    assert m[0][3] is None  # < 20 overlapping daily returns -> strictly None (no forward-fill!)
    assert res["overlap_days"][0][1] == 29
    assert res["overlap_days"][0][3] == 7


def test_top10_period_diff_and_streak_counting():
    from fund_quant.dashboard.transforms import compute_top10_period_diff

    cur = [
        {"symbol": "600519.SH", "stock_name": "贵州茅台", "ratio_pct": 8.50},
        {"symbol": "300750.SZ", "stock_name": "宁德时代", "ratio_pct": 5.20},
        {"symbol": "000858.SZ", "stock_name": "五粮液", "ratio_pct": 4.10},
        {"symbol": "300308.SZ", "stock_name": "中际旭创", "ratio_pct": 3.80},
    ]
    prev = [
        {"symbol": "600519", "stock_name": "贵州茅台", "ratio_pct": 7.00},
        {"symbol": "300750.SZ", "stock_name": "宁德时代", "ratio_pct": 6.00},
        {"symbol": "000858.SZ", "stock_name": "五粮液", "ratio_pct": 4.12},
        {"symbol": "002594.SZ", "stock_name": "比亚迪", "ratio_pct": 3.20},
    ]
    hist_sets = [
        {"600519", "300750", "000858", "300308"},
        {"600519", "300750", "000858", "002594"},
        {"600519", "000858"},
    ]
    enriched, exited, summary = compute_top10_period_diff(cur, prev, hist_sets)
    by_sym = {r["symbol"]: r for r in enriched}
    assert by_sym["600519.SH"]["diff_status"] == "up"
    assert by_sym["600519.SH"]["delta_ratio_pct"] == pytest.approx(1.50)
    assert by_sym["600519.SH"]["streak_q"] == 3
    assert by_sym["300750.SZ"]["diff_status"] == "down"
    assert by_sym["300750.SZ"]["delta_ratio_pct"] == pytest.approx(-0.80)
    assert by_sym["300750.SZ"]["streak_q"] == 2
    assert by_sym["000858.SZ"]["diff_status"] == "flat"
    assert by_sym["300308.SZ"]["diff_status"] == "new"
    assert by_sym["300308.SZ"]["streak_q"] == 1
    assert len(exited) == 1 and exited[0]["symbol"] == "002594.SZ"
    assert summary["new_count"] == 1 and summary["up_count"] == 1 and summary["down_count"] == 1 and summary["exited_count"] == 1


def test_holdings_overlap_matrix_and_shared_stocks():
    from fund_quant.dashboard.transforms import compute_holdings_overlap

    hmap = {
        "A": [
            {"symbol": "600519.SH", "stock_name": "贵州茅台", "ratio_pct": 8.0},
            {"symbol": "300750.SZ", "stock_name": "宁德时代", "ratio_pct": 5.0},
        ],
        "B": [
            {"symbol": "600519", "stock_name": "贵州茅台", "ratio_pct": 6.5},
            {"symbol": "000858.SZ", "stock_name": "五粮液", "ratio_pct": 4.0},
        ],
        "C": [
            {"symbol": "000333.SZ", "stock_name": "美的集团", "ratio_pct": 7.0},
        ],
    }
    res = compute_holdings_overlap(hmap, ["A", "B", "C"])
    assert res["count_matrix"] == [[2, 1, 0], [1, 2, 0], [0, 0, 1]]
    assert res["weight_matrix"][0][1] == pytest.approx(6.5)  # min(8.0, 6.5)
    assert res["weight_matrix"][0][2] == pytest.approx(0.0)
    assert len(res["shared_stocks"]) == 1
    assert res["shared_stocks"][0]["stock_name"] == "贵州茅台"
    assert res["shared_stocks"][0]["held_count"] == 2
    assert res["shared_stocks"][0]["weights"] == {"A": 8.0, "B": 6.5, "C": None}


def test_slice_nav_anchored_matches_m5_weekend_anchor():
    from fund_quant.dashboard.transforms import m5_aligned_preset_start, slice_nav_anchored

    df = pd.DataFrame({
        "nav_date": [date(2023, 12, 7), date(2023, 12, 8), date(2023, 12, 11), date(2026, 12, 9)],
        "adj_nav": [5.149, 5.091253, 5.181477, 6.86134],
    })
    cut = m5_aligned_preset_start(date(2026, 12, 9), "近3年")
    assert cut == date(2023, 12, 9)  # Saturday
    sliced = slice_nav_anchored(df, cut, date_col="nav_date", max_lag_days=15)
    assert sliced["nav_date"].iloc[0] == date(2023, 12, 8)  # Friday anchor, matching M5!
    ret = sliced["adj_nav"].iloc[-1] / sliced["adj_nav"].iloc[0] - 1.0
    assert ret == pytest.approx(6.86134 / 5.091253 - 1.0, rel=1e-6)


def test_fee_dedup_and_ac_holding_period_breakeven():
    from fund_quant.dashboard.transforms import summarize_fee_and_ac_breakeven

    a_fees = [
        {"id": 1, "fee_type": "管理费", "cond_raw": "年费率", "rate": 0.40, "fixed_fee": None, "source": "akshare"},
        {"id": 2, "fee_type": "管理费", "cond_raw": "年费率", "rate": 0.40, "fixed_fee": None, "source": "tushare"},
        {"id": 3, "fee_type": "托管费", "cond_raw": "年费率", "rate": 0.15, "fixed_fee": None, "source": "akshare"},
        {"id": 4, "fee_type": "销售服务费", "cond_raw": "年费率", "rate": 0.0, "fixed_fee": None, "source": "akshare"},
        {"id": 5, "fee_type": "申购费_前端", "cond_raw": "小于100万元", "rate": 0.80, "fixed_fee": None, "source": "akshare"},
        {"id": 6, "fee_type": "赎回费", "cond_raw": "小于7天", "rate": 1.50, "fixed_fee": None, "source": "akshare"},
        {"id": 7, "fee_type": "赎回费", "cond_raw": "大于等于60天", "rate": 0.0, "fixed_fee": None, "source": "akshare"},
    ]
    c_fees = [
        {"id": 10, "fee_type": "销售服务费", "cond_raw": "年费率", "rate": 0.40, "fixed_fee": None, "source": "akshare"},
        {"id": 11, "fee_type": "赎回费", "cond_raw": "小于7天", "rate": 1.50, "fixed_fee": None, "source": "akshare"},
    ]
    sibs = [
        {"ts_code": "003504.OF", "name": "景顺长城景颐丰利债券-A"},
        {"ts_code": "003505.OF", "name": "景顺长城景颐丰利债券-C"},
    ]
    summary, deduped = summarize_fee_and_ac_breakeven(
        "003504.OF",
        a_fees,
        0.40,
        0.15,
        siblings=sibs,
        sibling_fees_by_code={"003504.OF": a_fees, "003505.OF": c_fees},
        sibling_basic_by_code={"003504.OF": (0.40, 0.15), "003505.OF": (0.40, 0.15)},
    )
    assert len(deduped) == 6  # duplicate 管理费 merged into 1 row with akshare/tushare
    assert deduped[0]["source"] == "akshare/tushare"
    assert summary["operating_total_pct"] == pytest.approx(0.55)
    assert summary["penalty_7d_pct"] == pytest.approx(1.50)
    assert summary["free_redemption_cond"] == "大于等于60天"
    ac = summary["ac_compare"]
    assert ac is not None
    assert ac["breakeven_days_10pct"] == 73
    assert ac["breakeven_days_std"] == 730
