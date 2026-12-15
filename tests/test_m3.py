"""Unit tests for Milestone 3 deterministic logic (offline — zero DB / network calls)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from fund_quant.calc.m3_meta import (
    add_workdays,
    assign_main_codes_df,
    assign_person_keys_df,
    estimate_ann_date,
    parse_fee_condition,
    parse_fee_rate,
    parse_quarter_label,
    strip_share_suffix,
)
from fund_quant.collect import master, reports
from fund_quant.exceptions import TushareAuthError
from fund_quant.sources import tushare_client as tsc


def test_manager_rejects_end_before_begin():
    raw = pd.DataFrame([
        {"ts_code": "025701.OF", "name": "Manager A", "begin_date": "20251010", "end_date": "20200606"},
        {"ts_code": "026435.OF", "name": "Manager B", "begin_date": "20260804", "end_date": None},
        {"ts_code": "000001.OF", "name": "Manager C", "begin_date": None, "end_date": "20200606"},
    ])
    rows = master._prepare_manager_rows(raw)
    assert rows["ts_code"].tolist() == ["026435.OF", "000001.OF"]
    assert rows["begin_date"].iloc[0] == date(2026, 8, 4)


def test_estimate_ann_date_statutory_deadlines():
    # Synthetic SSE calendar after 2025-03-31 (skipping Qingming 2025-04-04)
    sse = [
        date(2025, 4, 1), date(2025, 4, 2), date(2025, 4, 3),
        date(2025, 4, 7), date(2025, 4, 8), date(2025, 4, 9), date(2025, 4, 10), date(2025, 4, 11),
        date(2025, 4, 14), date(2025, 4, 15), date(2025, 4, 16), date(2025, 4, 17), date(2025, 4, 18),
        date(2025, 4, 21), date(2025, 4, 22), date(2025, 4, 23),
    ]
    assert add_workdays(date(2025, 3, 31), 15, sse) == date(2025, 4, 22)
    assert estimate_ann_date(date(2025, 3, 31), sse, report_type="auto") == date(2025, 4, 22)
    assert estimate_ann_date(date(2025, 6, 30), sse, report_type="auto") == date(2025, 8, 31)
    assert estimate_ann_date(date(2025, 12, 31), sse, report_type="auto") == date(2026, 3, 31)
    # Non-quarter-end returns None in default auto mode, or +N workdays when non_quarter_workdays given
    assert estimate_ann_date(date(2025, 5, 15), sse, report_type="auto") is None
    assert estimate_ann_date(date(2025, 4, 1), sse, report_type="auto", non_quarter_workdays=15) == date(2025, 4, 23)
    # Explicit weekday fallback when no calendar provided
    q3_est = estimate_ann_date(date(2025, 9, 30), None, report_type="quarter")
    assert q3_est == date(2025, 10, 21)


def test_parse_quarter_label():
    assert parse_quarter_label("2025年1季度债券投资明细") == (date(2025, 3, 31), 1)
    assert parse_quarter_label("2025年2季度股票投资明细") == (date(2025, 6, 30), 2)
    assert parse_quarter_label("2025年3季度股票投资明细") == (date(2025, 9, 30), 3)
    assert parse_quarter_label("2025年4季度债券投资明细") == (date(2025, 12, 31), 4)
    assert parse_quarter_label("无效文本") == (None, None)


def test_parse_fee_rate_and_condition():
    assert parse_fee_rate("1.20%（每年）") == (Decimal("1.20"), None)
    assert parse_fee_rate("0.15%") == (Decimal("0.15"), None)
    assert parse_fee_rate("1.50% | 0.15%") == (Decimal("1.50"), None)
    assert parse_fee_rate("0.30%\xa0|\xa00.03%") == (Decimal("0.30"), None)
    assert parse_fee_rate("每笔1000元") == (None, Decimal("1000"))
    assert parse_fee_rate("免费") == (Decimal("0"), None)
    assert parse_fee_rate("---") == (None, None)
    assert parse_fee_rate("---（每年）") == (None, None)
    # Floating / REIT EBITDA prose clauses must return (None, None), NOT scrape bogus percentages!
    reit_prose = "浮动运营管理费=(当期实际净运营收入-目标净运营收入)*20%，不超过基础管理费的80%"
    assert parse_fee_rate(reit_prose) == (None, None)
    assert parse_fee_rate("本基金根据基金总规模设置阶梯式管理费率，封闭期内按1.0%计提基础管理费") == (None, None)

    assert parse_fee_condition("小于7天") == (None, Decimal("7"), "天")
    assert parse_fee_condition("大于等于7天，小于30天") == (Decimal("7"), Decimal("30"), "天")
    assert parse_fee_condition("大于等于2年") == (Decimal("2"), None, "年")
    # Mixed holding-period time units normalized to '天' so cond_min < cond_max
    assert parse_fee_condition("大于等于7天，小于1年") == (Decimal("7"), Decimal("365"), "天")
    assert parse_fee_condition("大于等于30天，小于3个月") == (Decimal("30"), Decimal("90"), "天")
    assert parse_fee_condition("大于等于6个月，小于1年") == (Decimal("180"), Decimal("365"), "天")
    assert parse_fee_condition("小于100万元") == (None, Decimal("100"), "万元")
    assert parse_fee_condition("大于等于100万元，小于500万元") == (Decimal("100"), Decimal("500"), "万元")
    assert parse_fee_condition("100万元≤M<500万元") == (Decimal("100"), Decimal("500"), "万元")
    assert parse_fee_condition("大于等于1亿元") == (Decimal("10000"), None, "万元")
    assert parse_fee_condition("---") == (None, None, None)


def test_strip_share_suffix_preserves_product_names():
    assert strip_share_suffix("华夏成长混合-A") == ("华夏成长混合", "A")
    assert strip_share_suffix("华夏成长混合-C") == ("华夏成长混合", "C")
    assert strip_share_suffix("华宝标普油气(QDII-LOF)-A-USD") == ("华宝标普油气(QDII-LOF)", "A-USD")
    assert strip_share_suffix("易方达沪深300ETF联接A") == ("易方达沪深300ETF联接", "A")
    # Must NOT strip ETF/LOF/FOF/A50/300
    assert strip_share_suffix("华泰柏瑞沪深300ETF") == ("华泰柏瑞沪深300ETF", "")
    assert strip_share_suffix("招商中证A50ETF") == ("招商中证A50ETF", "")
    assert strip_share_suffix("易方达优质精选") == ("易方达优质精选", "")


def test_assign_main_codes_deterministic_and_null_on_ambiguity():
    df = pd.DataFrame([
        # Multi-share group where C & E added years after A -> distinct tags -> A wins
        {"ts_code": "000042.OF", "name": "财通ESG增强-A", "management": "财通基金", "fund_type": "股票型", "found_date": date(2013, 3, 22)},
        {"ts_code": "003184.OF", "name": "财通ESG增强-C", "management": "财通基金", "fund_type": "股票型", "found_date": date(2017, 4, 14)},
        {"ts_code": "019999.OF", "name": "财通ESG增强-E", "management": "财通基金", "fund_type": "股票型", "found_date": date(2024, 1, 5)},
        # Cross-market same 6-digit prefix
        {"ts_code": "161725.SZ", "name": "招商中证白酒-A", "management": "招商基金", "fund_type": "股票型", "found_date": date(2015, 5, 27)},
        {"ts_code": "161725.OF", "name": "招商中证白酒-A", "management": "招商基金", "fund_type": "股票型", "found_date": date(2015, 5, 27)},
        {"ts_code": "012414.OF", "name": "招商中证白酒-C", "management": "招商基金", "fund_type": "股票型", "found_date": date(2021, 5, 18)},
        # USD share loses to RMB A share
        {"ts_code": "001481.OF", "name": "华宝油气-A-USD", "management": "华宝基金", "fund_type": "股票型", "found_date": date(2015, 9, 1)},
        {"ts_code": "162411.SZ", "name": "华宝油气-A", "management": "华宝基金", "fund_type": "股票型", "found_date": date(2011, 9, 29)},
        # Ambiguous collision: same management, same base, SAME tag 'A', DIFFERENT 6-digit codes & found_dates -> NULL!
        {"ts_code": "000111.OF", "name": "某重名基金-A", "management": "某基金", "fund_type": "混合型", "found_date": date(2015, 1, 1)},
        {"ts_code": "000222.OF", "name": "某重名基金-A", "management": "某基金", "fund_type": "混合型", "found_date": date(2020, 1, 1)},
        # Missing management -> NULL
        {"ts_code": "000333.OF", "name": "缺失管理人", "management": None, "fund_type": "混合型", "found_date": date(2022, 1, 1)},
        # Standalone fund -> self
        {"ts_code": "110011.OF", "name": "易方达优质精选", "management": "易方达基金", "fund_type": "混合型", "found_date": date(2008, 6, 19)},
    ])
    out = assign_main_codes_df(df).set_index("ts_code")
    assert out.loc["000042.OF", "main_code"] == "000042.OF"
    assert out.loc["003184.OF", "main_code"] == "000042.OF"
    assert out.loc["019999.OF", "main_code"] == "000042.OF"
    assert out.loc["003184.OF", "main_code_rule"] == "mgmt_base_distinct_tags"

    assert out.loc["161725.OF", "main_code"] == "161725.OF"
    assert out.loc["161725.SZ", "main_code"] == "161725.OF"
    assert out.loc["012414.OF", "main_code"] == "161725.OF"

    assert out.loc["001481.OF", "main_code"] == "162411.SZ"
    assert pd.isna(out.loc["000111.OF", "main_code"])
    assert pd.isna(out.loc["000222.OF", "main_code"])
    assert pd.isna(out.loc["000333.OF", "main_code"])
    assert out.loc["110011.OF", "main_code"] == "110011.OF"
    assert out.loc["110011.OF", "main_code_rule"] == "singleton_self"


def test_assign_person_keys_separates_homonyms_by_birth_year_and_gender():
    mdf = pd.DataFrame([
        # Same male manager moving 华夏 -> 易方达 keeps first company
        {"id": 1, "ts_code": "000001.OF", "name": "张伟", "gender": "M", "birth_year": "1980", "begin_date": date(2010, 1, 1)},
        {"id": 2, "ts_code": "000002.OF", "name": "张伟", "gender": "M", "birth_year": "1980", "begin_date": date(2016, 5, 1)},
        # Female homonym with different company
        {"id": 3, "ts_code": "000003.OF", "name": "张伟", "gender": "F", "birth_year": "1990", "begin_date": date(2018, 3, 1)},
        # NULL birth_year homonyms of opposite gender at DIFFERENT companies
        {"id": 4, "ts_code": "000004.OF", "name": "吴昊", "gender": "M", "birth_year": None, "begin_date": date(2012, 4, 1)},
        {"id": 5, "ts_code": "000005.OF", "name": "吴昊", "gender": "F", "birth_year": None, "begin_date": date(2019, 6, 1)},
        # NULL birth_year homonyms of opposite gender starting at the SAME company -> (M)/(F) disambiguation
        {"id": 6, "ts_code": "000006.OF", "name": "李明", "gender": "M", "birth_year": None, "begin_date": date(2015, 1, 1)},
        {"id": 7, "ts_code": "000007.OF", "name": "李明", "gender": "F", "birth_year": None, "begin_date": date(2020, 1, 1)},
    ])
    fmap = {
        "000001.OF": "华夏基金", "000002.OF": "易方达基金", "000003.OF": "南方基金",
        "000004.OF": "招商基金", "000005.OF": "博时基金",
        "000006.OF": "嘉实基金", "000007.OF": "嘉实基金",
    }
    out = assign_person_keys_df(mdf, fmap).set_index("id")
    assert out.loc[1, "person_key"] == "张伟@华夏基金"
    assert out.loc[2, "person_key"] == "张伟@华夏基金"
    assert out.loc[3, "person_key"] == "张伟@南方基金"
    assert out.loc[4, "person_key"] == "吴昊@招商基金"
    assert out.loc[5, "person_key"] == "吴昊@博时基金"
    assert out.loc[6, "person_key"] == "李明(M)@嘉实基金"
    assert out.loc[7, "person_key"] == "李明(F)@嘉实基金"
    assert bool(out["person_key_inferred"].all())


def test_query_with_bisect_splits_on_offset_error_and_aborts_on_auth(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_query(api, *, paged=False, page_size=None, **params):
        calls.append((api, params))
        codes = params["ts_code"].split(",")
        if len(codes) > 2:
            raise Exception("参数校验失败, offset")
        return pd.DataFrame({"ts_code": codes})

    monkeypatch.setattr(tsc, "query", fake_query)
    total = reports._query_ts_codes_with_bisect(
        "fund_portfolio", ["A.OF", "B.OF", "C.OF", "D.OF"], page_size=8000, extra_params={"start_date": "20141231"},
    )
    assert total == 4
    assert len(calls) == 3  # [4] failed -> [2] ok + [2] ok

    # Fatal auth error must propagate immediately without bisecting
    def fake_auth(api, **params):
        raise TushareAuthError("Tushare token 失效")

    monkeypatch.setattr(tsc, "query", fake_auth)
    with pytest.raises(TushareAuthError):
        reports._query_ts_codes_with_bisect("fund_portfolio", ["A.OF", "B.OF"], page_size=8000)


def test_validation_error_not_retried_by_tushare_client():
    assert not tsc._is_retryable_tushare_error(Exception("参数校验失败, offset"))
    assert tsc._is_retryable_tushare_error(TimeoutError("read timed out"))


def test_single_fund_year_split_fallback_on_offset_error(monkeypatch):
    seen_ranges: list[tuple[str | None, str | None]] = []

    def fake_query(api, *, paged=False, page_size=None, **params):
        sd, ed = params.get("start_date"), params.get("end_date")
        seen_ranges.append((sd, ed))
        if ed is None or int(ed[:4]) - int(sd[:4]) > 2:
            raise Exception("参数校验失败, offset")
        return pd.DataFrame({"ts_code": [params["ts_code"]] * 5})

    monkeypatch.setattr(tsc, "query", fake_query)
    total = reports._query_ts_codes_with_bisect(
        "fund_portfolio",
        ["512100.SH"],
        page_size=8000,
        extra_params={"start_date": "20210101"},
        year_fallback_range=(2021, 2026),
    )
    assert total == 10  # split 2021..2023 (5 rows) + 2024..2026 (5 rows)
    assert ("20210101", "20231231") in seen_ranges
    assert ("20240101", "20261231") in seen_ranges


def test_parse_operating_and_tiered_fee_dataframes():
    op_df = pd.DataFrame([["管理费率", "1.20%（每年）", "托管费率", "0.20%（每年）", "销售服务费率", "---"]])
    op_recs = reports._parse_operating_fee_df("000001.OF", op_df)
    assert len(op_recs) == 2
    assert {r["fee_type"]: r["rate"] for r in op_recs} == {"管理费": Decimal("1.20"), "托管费": Decimal("0.20")}

    floating = "管理费根据持有期间的业绩确定。" * 20
    row_fees = pd.DataFrame([
        ["管理费率", floating],
        ["托管费率", "0.20%（每年）"],
        ["销售服务费率", "0.60%（每年）"],
    ])
    parsed = {r["fee_type"]: r for r in reports._parse_operating_fee_df("000001.OF", row_fees)}
    assert parsed["管理费"]["raw_rate"] == floating
    assert parsed["管理费"]["rate"] is None
    assert parsed["托管费"]["rate"] == Decimal("0.20")
    assert parsed["销售服务费"]["rate"] == Decimal("0.60")

    tier_df = pd.DataFrame({
        "适用期限": ["小于7天", "大于等于7天，小于30天", "大于等于2年"],
        "赎回费率": ["1.50%", "0.50%", "0.00%"],
    })
    t_recs = reports._parse_tiered_fee_df("000001.OF", "赎回费", tier_df)
    assert len(t_recs) == 3
    assert (t_recs[0]["cond_min"], t_recs[0]["cond_max"], t_recs[0]["cond_unit"], t_recs[0]["rate"]) == (
        None, Decimal("7"), "天", Decimal("1.50")
    )
    assert (t_recs[1]["cond_min"], t_recs[1]["cond_max"], t_recs[1]["cond_unit"], t_recs[1]["rate"]) == (
        Decimal("7"), Decimal("30"), "天", Decimal("0.50")
    )
    assert (t_recs[2]["cond_min"], t_recs[2]["cond_max"], t_recs[2]["cond_unit"], t_recs[2]["rate"]) == (
        Decimal("2"), None, "年", Decimal("0.00")
    )


def test_akshare_invalid_param_not_retried():
    from fund_quant.sources import akshare_client as akc

    class InvalidParameterError(Exception):
        pass

    assert not akc._is_retryable_ak_error(InvalidParameterError("没有“申购费率”"))
    assert not akc._is_retryable_ak_error(Exception("基金 000001 的购买信息里没有“运作费用”"))
    assert akc._is_retryable_ak_error(ConnectionError("reset by peer"))


def test_scd2_sync_initial_idempotent_and_version_change(monkeypatch):
    """End-to-end execution of sync_fund_history_scd2: initial -> idempotent -> tracked field change."""
    from datetime import datetime, timezone
    from sqlalchemy import create_engine, text
    from fund_quant.calc import m3_meta

    eng = create_engine("sqlite:///:memory:")
    with eng.begin() as c:
        c.execute(text("""
            CREATE TABLE fund_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts_code VARCHAR(16) NOT NULL,
                name VARCHAR(128), management VARCHAR(128), custodian VARCHAR(128),
                fund_type VARCHAR(32), invest_type VARCHAR(32), type VARCHAR(32),
                market VARCHAR(4), status VARCHAR(2),
                found_date DATE, delist_date DATE,
                m_fee NUMERIC(10,4), c_fee NUMERIC(10,4), benchmark TEXT,
                valid_from TEXT NOT NULL, valid_to TEXT,
                is_current BOOLEAN NOT NULL DEFAULT 1,
                change_fields TEXT, source VARCHAR(16) NOT NULL DEFAULT 'tushare',
                recorded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (ts_code, valid_from)
            )
        """))

    def fake_upsert(table, df, conflict_cols, update=True, conn=None):
        cols = list(df.columns)
        ph = ", ".join(f":{k}" for k in cols)
        recs = []
        for r in df.to_dict("records"):
            rec = {}
            for k, v in r.items():
                if isinstance(v, Decimal):
                    rec[k] = float(v)
                elif isinstance(v, datetime):
                    rec[k] = v.isoformat()
                elif isinstance(v, date):
                    rec[k] = v.isoformat()
                elif pd.isna(v):
                    rec[k] = None
                else:
                    rec[k] = v
            recs.append(rec)
        conn.execute(text(f"INSERT OR IGNORE INTO {table.name} ({', '.join(cols)}) VALUES ({ph})"), recs)
        return len(recs)

    monkeypatch.setattr(m3_meta, "upsert", fake_upsert)

    t1 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    df1 = pd.DataFrame([{
        "ts_code": "000001.OF", "name": "华夏成长混合", "management": "华夏基金",
        "custodian": "建设银行", "fund_type": "混合型", "invest_type": "灵活配置型",
        "type": "契约型开放式", "market": "O", "status": "L",
        "found_date": "2001-12-18", "delist_date": None,
        "m_fee": Decimal("1.5000"), "c_fee": Decimal("0.2500"), "benchmark": "基准A",
    }])
    # 1. Initial insert
    s1 = m3_meta.sync_fund_history_scd2(df1, engine=eng, observed_at=t1)
    assert s1 == {"input_rows": 1, "initial_inserted": 1, "versions_changed": 0, "unchanged": 0}
    # 2. Idempotent rerun with equivalent Decimal('1.5')
    df1_same = df1.copy()
    df1_same["m_fee"] = Decimal("1.5")
    s2 = m3_meta.sync_fund_history_scd2(df1_same, engine=eng, observed_at=t1)
    assert s2 == {"input_rows": 1, "initial_inserted": 0, "versions_changed": 0, "unchanged": 1}
    # 3. Fee cut + rename -> closes old version & inserts new active version
    df2 = df1.copy()
    df2["name"] = "华夏成长混合A"
    df2["m_fee"] = Decimal("1.2000")
    s3 = m3_meta.sync_fund_history_scd2(df2, engine=eng, observed_at=t2)
    assert s3 == {"input_rows": 1, "initial_inserted": 0, "versions_changed": 1, "unchanged": 0}
    with eng.connect() as c:
        hist = c.execute(text(
            "SELECT name, m_fee, valid_from, valid_to, is_current, change_fields FROM fund_history ORDER BY id"
        )).fetchall()
    assert len(hist) == 2
    assert hist[0][0] == "华夏成长混合" and hist[0][3] is not None and not bool(hist[0][4]) and hist[0][5] == "initial"
    assert hist[1][0] == "华夏成长混合A" and hist[1][3] is None and bool(hist[1][4]) and hist[1][5] == "name,m_fee"
    # 4. Subsequent identical refresh is again idempotent (0 new rows)
    s4 = m3_meta.sync_fund_history_scd2(df2, engine=eng, observed_at=t2)
    assert s4 == {"input_rows": 1, "initial_inserted": 0, "versions_changed": 0, "unchanged": 1}
    # Verify _norm_scd2_val edge cases
    assert m3_meta._norm_scd2_val(Decimal("1.2000")) == m3_meta._norm_scd2_val(Decimal("1.2"))
    assert m3_meta._norm_scd2_val(Decimal("0.0000")) == m3_meta._norm_scd2_val(0.0)
    assert m3_meta._norm_scd2_val("  华夏成长 ") == "华夏成长"
    assert m3_meta._norm_scd2_val("") is None
    assert m3_meta._norm_scd2_val(float("nan")) is None
    eng.dispose()


def test_backfill_3y_found_date_skip_and_circuit_breaker():
    import importlib.util
    from pathlib import Path
    from fund_quant.exceptions import AkShareCircuitBreakerError

    spec = importlib.util.spec_from_file_location(
        "run_m3_akshare_backfill_3y",
        Path("scripts/run_m3_akshare_backfill_3y.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)

    # Year / quarter filtering skips periods strictly before found_date
    assert mod.filter_years_by_found_date(date(2025, 3, 10)) == ["2025", "2026"]
    assert mod.filter_years_by_found_date(date(2026, 1, 1)) == ["2026"]
    assert mod.filter_years_by_found_date(None) == ["2024", "2025", "2026"]
    assert mod.filter_quarters_by_found_date(date(2025, 7, 1)) == ["20251231", "20260930"]
    assert mod.filter_quarters_by_found_date(date(2025, 6, 30)) == ["20250630", "20251231", "20260930"]

    # JSONDecodeError inherits from ValueError — must NOT be mistaken for expected empty table
    import json
    jde = json.JSONDecodeError("Expecting value", "<html>403</html>", 0)
    assert not mod.is_expected_empty_error(jde)
    assert mod.is_network_or_ban_error(jde)
    assert mod.is_expected_empty_error(KeyError("data"))
    assert mod.is_expected_empty_error(Exception("基金 000001 没有“运作费用”"))

    # Circuit breaker resets on success and trips on N consecutive network/429/403 errors
    brk = mod.ConsecutiveFailureBreaker(threshold=3)
    brk.record_failure(ConnectionError("429 Too Many Requests"), stage="fee_op", key="000001.OF")
    brk.record_failure(TimeoutError("read timed out"), stage="fee_op", key="000002.OF")
    assert brk.streak == 2
    brk.record_success()
    assert brk.streak == 0
    brk.record_failure(Exception("HTTP 403 Forbidden"), stage="fee_op", key="000003.OF")
    brk.record_failure(jde, stage="fee_op", key="000004.OF")
    with pytest.raises(AkShareCircuitBreakerError):
        brk.record_failure(ConnectionError("reset"), stage="fee_op", key="000005.OF")
