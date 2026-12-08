"""Repeatable read-only Milestone 5 acceptance check (HANDOFF §7 M5 & docs/metrics.md).

Exits 0 iff all 17 strict assertions pass; exits 1 otherwise.
Zero database writes, zero external network calls.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import text

from fund_quant.calc.metrics import DEFAULT_CALC_VERSION, max_start_lag_days, window_target_start
from fund_quant.db import get_engine

ROOT = Path(__file__).resolve().parent.parent

# M2 audited baseline invariants (must remain 100% untouched)
M2_FUND_NAV_COUNT = 38_961_474
M2_FUND_NAV_SUM_UNIT = "54895406.961828"
M2_FUND_NAV_SUM_ACCUM = "49710064.696508"
M2_FUND_NAV_MAX_FETCH = "2026-12-03 11:27:05.668844+08"
M2_V2_COUNT = 38_961_474
M2_V2_NONNULL = 34_624_308
M2_V2_SUM_ADJ = "49623666.465027"


def main() -> int:
    t0 = time.time()
    ver = DEFAULT_CALC_VERSION
    eng = get_engine()
    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str) -> None:
        checks.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    with eng.connect() as c:
        print("=== 1. M5 table row counts & snapshot date ===")
        fm_cnt = int(c.execute(text("SELECT count(*) FROM fund_metrics WHERE calc_version = :v"), {"v": ver}).scalar())
        fy_cnt = int(c.execute(text("SELECT count(*) FROM fund_yearly_return WHERE calc_version = :v"), {"v": ver}).scalar())
        snap_date = c.execute(text("SELECT max(end_date) FROM fund_metrics WHERE calc_version = :v"), {"v": ver}).scalar()
        print(f"  fund_metrics (v1)       : {fm_cnt:12,d} (latest end_date={snap_date})")
        print(f"  fund_yearly_return (v1) : {fy_cnt:12,d}")

        print("\n=== 2. fund_metrics coverage by window ===")
        w_rows = c.execute(text("""
            SELECT "window",
                   count(*) AS total,
                   count(*) FILTER (WHERE is_complete AND NOT is_money_fund) AS nav_comp,
                   count(*) FILTER (WHERE is_complete AND is_money_fund) AS mon_comp,
                   count(*) FILTER (WHERE peer_rank IS NOT NULL) AS ranked
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed
            GROUP BY "window"
            ORDER BY array_position(ARRAY['1w','1m','3m','6m','ytd','1y','2y','3y','5y','inception'], "window")
        """), {"v": ver, "ed": snap_date}).fetchall()
        print(f"  {'window':10s} {'total':>8s} {'nav_comp':>9s} {'mon_comp':>9s} {'ranked':>8s}")
        for w, tot, nc, mc, rk in w_rows:
            print(f"  {w:10s} {tot:8d} {nc:9d} {mc:9d} {rk:8d}")

        print("\n=== 3. Benchmark sample funds (1y / 3y / inception) ===")
        for tc in ("000001.OF", "110011.OF", "510300.SH", "000198.OF"):
            rows = c.execute(text("""
                SELECT "window", start_date, as_of_nav_date, total_return, ann_return,
                       volatility, max_drawdown, sharpe, beta, benchmark_code,
                       peer_rank, peer_count, money_7d_yield_mean, money_7d_yield_latest,
                       total_fee_rate_pct, top10_holding_ratio, mgr_tenure_years
                FROM fund_metrics
                WHERE ts_code = :tc AND calc_version = :v AND end_date = :ed
                  AND "window" IN ('1y', '3y', 'inception')
                ORDER BY array_position(ARRAY['1y','3y','inception'], "window")
            """), {"tc": tc, "v": ver, "ed": snap_date}).fetchall()
            for r in rows:
                if tc == "000198.OF":
                    print(f"  {tc} {r.window:9s} [{r.start_date}..{r.as_of_nav_date}] "
                          f"y7d_mean={float(r.money_7d_yield_mean)*100:.3f}% latest={float(r.money_7d_yield_latest)*100:.3f}% "
                          f"rank={r.peer_rank}/{r.peer_count}")
                else:
                    tr = f"{float(r.total_return)*100:+.2f}%" if r.total_return is not None else "NULL"
                    ar = f"{float(r.ann_return)*100:+.2f}%" if r.ann_return is not None else "NULL"
                    md = f"{float(r.max_drawdown)*100:.2f}%" if r.max_drawdown is not None else "NULL"
                    sh = f"{float(r.sharpe):.3f}" if r.sharpe is not None else "NULL"
                    bt = f"{float(r.beta):.3f}" if r.beta is not None else "NULL"
                    t10 = f"{float(r.top10_holding_ratio)*100:.2f}%" if r.top10_holding_ratio is not None else "NULL"
                    print(f"  {tc} {r.window:9s} [{r.start_date}..{r.as_of_nav_date}] R={tr} ann={ar} mdd={md} "
                          f"sh={sh} beta={bt}({r.benchmark_code}) rank={r.peer_rank}/{r.peer_count} top10={t10} fee={r.total_fee_rate_pct}%")

        print("\n=== 4. Strict M5 acceptance assertions ===")

        # 1. M2 invariants untouched
        fn = c.execute(text("""
            SELECT count(*)::bigint AS cnt,
                   sum(unit_nav)::text AS su,
                   sum(accum_nav)::text AS sa,
                   to_char(max(fetched_at) AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM-DD HH24:MI:SS.US') || '+08' AS mf
            FROM fund_nav
        """)).one()
        v2 = c.execute(text("""
            SELECT count(*)::bigint AS cnt,
                   count(adj_nav)::bigint AS nn,
                   sum(adj_nav)::text AS sa
            FROM fund_nav_adj WHERE calc_version = 'v2'
        """)).one()
        ok1 = (
            fn.cnt == M2_FUND_NAV_COUNT and fn.su == M2_FUND_NAV_SUM_UNIT
            and fn.sa == M2_FUND_NAV_SUM_ACCUM and fn.mf == M2_FUND_NAV_MAX_FETCH
            and v2.cnt == M2_V2_COUNT and v2.nn == M2_V2_NONNULL and v2.sa == M2_V2_SUM_ADJ
        )
        record("1. M2 raw fund_nav & fund_nav_adj(v2) invariants untouched", ok1,
               f"fund_nav={fn.cnt}, v2={v2.cnt}(nonnull={v2.nn}, sum={v2.sa})")

        # 2. Both M5 tables populated & all 10 windows complete per fund
        bad_win_cnt = int(c.execute(text("""
            SELECT count(*) FROM (
                SELECT ts_code FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed
                GROUP BY ts_code HAVING count(*) != 10
            ) s
        """), {"v": ver, "ed": snap_date}).scalar())
        dist_f = int(c.execute(text("""
            SELECT count(DISTINCT ts_code) FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed
        """), {"v": ver, "ed": snap_date}).scalar())
        record("2. fund_metrics & fund_yearly_return populated (10 windows/fund)",
               fm_cnt >= 300_000 and fy_cnt >= 150_000 and bad_win_cnt == 0 and dist_f >= 31_000,
               f"metrics={fm_cnt:,d} ({dist_f:,d} funds x 10), yearly={fy_cnt:,d}, bad_win_funds={bad_win_cnt}")

        # 3. calc_params recorded on 100% of rows
        null_params = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics
            WHERE calc_version = :v AND (calc_params IS NULL OR calc_params->>'rf_tenor' != '3m'
                                         OR calc_params->>'nav_adj_version' != 'v2')
        """), {"v": ver}).scalar())
        record("3. calc_params JSONB populated on all fund_metrics rows",
               null_params == 0, f"missing_or_invalid_params={null_params}")

        # 4. All 1,063 M2-isolated adj_unreliable funds strictly excluded from non-money NAV metrics
        leaked_unrel = int(c.execute(text("""
            SELECT count(DISTINCT m.ts_code)
            FROM fund_metrics m
            JOIN data_quality_issue q
              ON q.ts_code = m.ts_code AND q.rule = 'adj_unreliable'
            WHERE m.calc_version = :v AND m.is_money_fund = false AND m.total_return IS NOT NULL
        """), {"v": ver}).scalar())
        record("4. M2 adj_unreliable isolated funds excluded from NAV metrics",
               leaked_unrel == 0, f"leaked_unreliable_funds={leaked_unrel}")

        # 5. Money funds have ZERO NAV metrics & populated 7d yields (incl. 001041.OF)
        mon = c.execute(text("""
            SELECT count(DISTINCT ts_code) AS mon_funds,
                   count(*) FILTER (WHERE total_return IS NOT NULL OR ann_return IS NOT NULL
                                       OR volatility IS NOT NULL OR sharpe IS NOT NULL
                                       OR max_drawdown IS NOT NULL OR benchmark_code IS NOT NULL) AS bad_nav_cols,
                   count(DISTINCT ts_code) FILTER (WHERE "window"='inception' AND money_7d_yield_mean IS NOT NULL) AS with_y7d
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND is_money_fund = true
        """), {"v": ver, "ed": snap_date}).one()
        is_1041_mon = bool(c.execute(text("""
            SELECT bool_and(is_money_fund) FROM fund_metrics
            WHERE ts_code = '001041.OF' AND calc_version = :v AND end_date = :ed
        """), {"v": ver, "ed": snap_date}).scalar())
        record("5. Money funds exclude NAV metrics & populate 7d yield (incl. 001041.OF)",
               mon.mon_funds >= 1190 and mon.bad_nav_cols == 0 and mon.with_y7d >= 1150 and is_1041_mon,
               f"mon_funds={mon.mon_funds}, with_y7d={mon.with_y7d}, bad_nav_cols={mon.bad_nav_cols}, 001041_is_money={is_1041_mon}")

        # 6. Incomplete windows return NULL (zero fabricated partial windows)
        bad_incomp = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND is_complete = false
              AND (total_return IS NOT NULL OR ann_return IS NOT NULL OR volatility IS NOT NULL
                   OR max_drawdown IS NOT NULL OR sharpe IS NOT NULL OR money_7d_yield_mean IS NOT NULL
                   OR peer_rank IS NOT NULL)
        """), {"v": ver, "ed": snap_date}).scalar())
        record("6. Incomplete windows strictly return NULL & unranked",
               bad_incomp == 0, f"bad_incomplete_rows={bad_incomp}")

        # 7. Sub-year windows (1w/1m/3m/6m) & cal_days<365 ytd/inception NEVER annualized
        bad_ann = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed
              AND (
                  ("window" IN ('1w','1m','3m','6m') AND (ann_return IS NOT NULL OR sharpe IS NOT NULL OR sortino IS NOT NULL OR calmar IS NOT NULL OR alpha IS NOT NULL OR info_ratio IS NOT NULL))
                  OR ("window" IN ('ytd','inception') AND cal_days < 365 AND ann_return IS NOT NULL)
              )
        """), {"v": ver, "ed": snap_date}).scalar())
        record("7. Sub-year windows never annualized", bad_ann == 0, f"bad_annualized_rows={bad_ann}")

        # 8. Drawdown bounds & date ordering invariants
        bad_dd = c.execute(text("""
            SELECT count(*) FILTER (WHERE max_drawdown > 0 OR max_drawdown < -1) AS bad_mdd_rng,
                   count(*) FILTER (WHERE current_drawdown > 0 OR current_drawdown < max_drawdown - 0.0000001) AS bad_cur_dd,
                   count(*) FILTER (WHERE mdd_peak_date > mdd_trough_date) AS bad_pt,
                   count(*) FILTER (WHERE max_drawdown < 0 AND mdd_recovery_date IS NOT NULL AND mdd_recovery_date <= mdd_trough_date) AS bad_rec
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND max_drawdown IS NOT NULL
        """), {"v": ver, "ed": snap_date}).one()
        record("8. Drawdown bounds & peak<=trough<recovery ordering",
               bad_dd.bad_mdd_rng == 0 and bad_dd.bad_cur_dd == 0 and bad_dd.bad_pt == 0 and bad_dd.bad_rec == 0,
               dict(bad_dd._mapping).__repr__())

        # 9. Exact formula checks across ENTIRE table (relative error <= 1e-4 accounts for 8-dp rounding
        #    on ultra-low-vol bond funds where denominator ~ 0.0001 gives theoretical rounding bound 5e-5)
        bad_form = c.execute(text("""
            SELECT count(*) FILTER (WHERE sharpe IS NOT NULL AND volatility > 0.0001
                                      AND abs(sharpe - ((ann_return - rf_ann_mean) / volatility)) / GREATEST(abs(sharpe), 1) > 0.0001) AS bad_sh,
                   count(*) FILTER (WHERE sortino IS NOT NULL AND downside_vol > 0.0001
                                      AND abs(sortino - ((ann_return - rf_ann_mean) / downside_vol)) / GREATEST(abs(sortino), 1) > 0.0001) AS bad_so,
                   count(*) FILTER (WHERE calmar IS NOT NULL AND abs(max_drawdown) > 0.0001
                                      AND abs(calmar - (ann_return / abs(max_drawdown))) / GREATEST(abs(calmar), 1) > 0.0001) AS bad_ca,
                   count(*) FILTER (WHERE monthly_win_rate IS NOT NULL AND (monthly_win_rate < 0 OR monthly_win_rate > 1)) AS bad_wr,
                   count(*) FILTER (WHERE volatility < 0 OR downside_vol < 0 OR tracking_error < 0) AS neg_vol
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed
        """), {"v": ver, "ed": snap_date}).one()
        record("9. Formula identities (sharpe/sortino/calmar/win_rate/non-neg vol)",
               bad_form.bad_sh == 0 and bad_form.bad_so == 0 and bad_form.bad_ca == 0
               and bad_form.bad_wr == 0 and bad_form.neg_vol == 0,
               repr(dict(bad_form._mapping)))

        # 10. Delisted funds preserved (§0.8) & excluded from live trailing peer rankings
        del_s = c.execute(text("""
            SELECT count(DISTINCT m.ts_code) FILTER (WHERE m."window"='inception' AND m.is_complete) AS del_inception,
                   count(*) FILTER (WHERE m.is_money_fund = false AND m.is_stale = true AND m.peer_rank IS NOT NULL) AS stale_ranked
            FROM fund_metrics m
            JOIN fund f ON f.ts_code = m.ts_code
            WHERE m.calc_version = :v AND m.end_date = :ed AND f.status = 'D'
        """), {"v": ver, "ed": snap_date}).one()
        del_yr = int(c.execute(text("""
            SELECT count(DISTINCT y.ts_code)
            FROM fund_yearly_return y JOIN fund f ON f.ts_code = y.ts_code
            WHERE y.calc_version = :v AND f.status = 'D' AND y.is_full_year = true AND y.peer_rank IS NOT NULL
        """), {"v": ver}).scalar())
        record("10. Survivorship-bias free: delisted retained & excluded from stale live ranks",
               del_s.del_inception >= 4000 and del_s.stale_ranked == 0 and del_yr >= 3500,
               f"delisted_inception={del_s.del_inception}, stale_ranked={del_s.stale_ranked}, delisted_yearly_ranked={del_yr}")

        # 11. Peer ranking consistency (rank in 1..count, exact peer_percentile = rank/count, no partial yearly ranked)
        pr = c.execute(text("""
            SELECT count(*) FILTER (WHERE peer_rank < 1 OR peer_rank > peer_count) AS bad_rng,
                   count(*) FILTER (WHERE peer_percentile IS DISTINCT FROM round(peer_rank::numeric / peer_count::numeric, 8)) AS bad_pct,
                   count(*) FILTER (WHERE (peer_rank IS NULL) != (peer_count IS NULL)) AS bad_pair
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND (peer_rank IS NOT NULL OR peer_count IS NOT NULL)
        """), {"v": ver, "ed": snap_date}).one()
        yr_part_rk = int(c.execute(text("""
            SELECT count(*) FROM fund_yearly_return
            WHERE calc_version = :v AND is_full_year = false AND peer_rank IS NOT NULL
        """), {"v": ver}).scalar())
        record("11. Peer rankings exact (rank in 1..count, pct=rank/count, 0 partial-year ranked)",
               pr.bad_rng == 0 and pr.bad_pct == 0 and pr.bad_pair == 0 and yr_part_rk == 0,
               f"bad_rng={pr.bad_rng}, bad_pct={pr.bad_pct}, bad_pair={pr.bad_pair}, partial_yr_ranked={yr_part_rk}")

        # 12. 510300.SH (CSI 300 ETF) tracker sanity vs 000300.SH: beta ~1.0, low tracking error, 1y sharpe non-null
        etf300 = c.execute(text("""
            SELECT "window", beta, tracking_error, sharpe, ann_return
            FROM fund_metrics
            WHERE ts_code = '510300.SH' AND calc_version = :v AND end_date = :ed
              AND "window" IN ('1y', '3y', '5y')
        """), {"v": ver, "ed": snap_date}).fetchall()
        m300 = {r.window: r for r in etf300}
        ok12 = (
            all(w in m300 and m300[w].sharpe is not None for w in ("1y", "3y", "5y"))
            and 0.95 <= float(m300["3y"].beta) <= 1.05
            and float(m300["3y"].tracking_error) < 0.03
        )
        record("12. 510300.SH tracker sanity vs 000300.SH (beta~1.0, TE<3%, 1y/3y/5y sharpe present)",
               ok12,
               f"1y_sh={m300['1y'].sharpe}, 3y_beta={m300['3y'].beta}, 3y_te={float(m300['3y'].tracking_error)*100:.2f}%")

        # 13. 000198.OF (Yu'e Bao) 7d yield sanity (between 0.5% and 3.0% recent 1y)
        yb = c.execute(text("""
            SELECT money_7d_yield_mean, money_7d_yield_latest, as_of_nav_date
            FROM fund_metrics
            WHERE ts_code = '000198.OF' AND calc_version = :v AND end_date = :ed AND "window" = '1y'
        """), {"v": ver, "ed": snap_date}).one()
        ok13 = yb is not None and 0.005 <= float(yb.money_7d_yield_mean) <= 0.030 and 0.005 <= float(yb.money_7d_yield_latest) <= 0.030
        record("13. 000198.OF (Yu'e Bao) 1y 7d annualized yield sanity",
               ok13,
               f"as_of={yb.as_of_nav_date}, mean={float(yb.money_7d_yield_mean)*100:.3f}%, latest={float(yb.money_7d_yield_latest)*100:.3f}%")

        # 14. PIT descriptive fields sanity & top10 ratio cross-check vs AkShare official % of NAV
        desc_bad = c.execute(text("""
            SELECT count(*) FILTER (WHERE top10_holding_ratio < 0 OR top10_holding_ratio > 1.0) AS bad_t10,
                   count(*) FILTER (WHERE total_fee_rate_pct < 0 OR total_fee_rate_pct > 10) AS bad_fee,
                   count(*) FILTER (WHERE mgr_tenure_years < 0 OR mgr_tenure_years > 40) AS bad_ten,
                   count(*) FILTER (WHERE latest_net_asset <= 0) AS bad_na,
                   count(*) FILTER (WHERE latest_scale_date IS NOT NULL AND latest_net_asset IS NULL) AS nulled_mega_na,
                   count(*) FILTER (WHERE top10_report_date > end_date OR latest_scale_date > end_date) AS pit_leak,
                   count(DISTINCT ts_code) FILTER (WHERE total_fee_rate_pct IS NOT NULL) AS fee_funds,
                   count(DISTINCT ts_code) FILTER (WHERE top10_holding_ratio IS NOT NULL) AS t10_funds,
                   count(DISTINCT ts_code) FILTER (WHERE mgr_tenure_years IS NOT NULL) AS mgr_funds,
                   count(DISTINCT ts_code) FILTER (WHERE latest_net_asset IS NOT NULL) AS na_funds
            FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
        """), {"v": ver, "ed": snap_date}).one()
        t10_chk = {
            r[0]: float(r[1]) for r in c.execute(text("""
                SELECT ts_code, top10_holding_ratio FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
                  AND ts_code IN ('000001.OF', '510300.SH', '110011.OF')
            """), {"v": ver, "ed": snap_date}).fetchall()
        }
        # Expected from AkShare 2026-09-30: 000001 ~39.93%, 510300 ~22.51%, 110011 ~62.72%
        ok_t10 = (
            abs(t10_chk.get("000001.OF", -1) - 0.3993) < 0.005
            and abs(t10_chk.get("510300.SH", -1) - 0.2251) < 0.005
            and abs(t10_chk.get("110011.OF", -1) - 0.6272) < 0.005
        )
        # Mega-funds (>= 1,000 亿 RMB) must never be truncated to NULL
        mega_na = {
            r[0]: float(r[1]) for r in c.execute(text("""
                SELECT ts_code, latest_net_asset FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
                  AND ts_code IN ('000198.OF', '510300.SH') AND latest_net_asset IS NOT NULL
            """), {"v": ver, "ed": snap_date}).fetchall()
        }
        ok_mega = mega_na.get("000198.OF", 0) > 5e11 and mega_na.get("510300.SH", 0) > 1e11
        record("14. PIT descriptive bounds, 0 look-ahead, mega-funds intact & top10 <= 100%",
               desc_bad.bad_t10 == 0 and desc_bad.bad_fee == 0 and desc_bad.bad_ten == 0
               and desc_bad.bad_na == 0 and desc_bad.nulled_mega_na == 0
               and desc_bad.pit_leak == 0 and ok_t10 and ok_mega,
               f"fee={desc_bad.fee_funds}, t10={desc_bad.t10_funds}, mgr={desc_bad.mgr_funds}, na={desc_bad.na_funds}, "
               f"nulled_mega={desc_bad.nulled_mega_na}, pit_leak={desc_bad.pit_leak}, "
               f"000001={t10_chk.get('000001.OF',0)*100:.2f}%, 510300={t10_chk.get('510300.SH',0)*100:.2f}%, 110011={t10_chk.get('110011.OF',0)*100:.2f}%, "
               f"000198_na={mega_na.get('000198.OF',0)/1e8:.1f}亿")

        # 15. Every benchmark_code referenced exists in index_basic & index_daily
        bad_bmk = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT m.benchmark_code FROM fund_metrics m
                LEFT JOIN index_basic b ON b.ts_code = m.benchmark_code
                WHERE m.calc_version = :v AND m.benchmark_code IS NOT NULL AND b.ts_code IS NULL
            """), {"v": ver}).fetchall()
        ]
        bmk_dist = dict(c.execute(text("""
            SELECT COALESCE(benchmark_code, 'NONE'), count(*)
            FROM fund_metrics WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
            GROUP BY 1 ORDER BY 2 DESC
        """), {"v": ver, "ed": snap_date}).fetchall())
        record("15. All benchmark_code references valid in index_basic",
               not bad_bmk, f"bad={bad_bmk}, dist={bmk_dist}")

        # 17 (DB-side adversarial self-audit invariants) — recorded after Alembic check below
        # Check every master `fund` row with non-null v2 adj_nav > 0 is present in `fund_metrics`
        # (excludes the 58 legacy non-`fund_basic` `!1`/renamed orphan codes in `fund_nav_adj`).
        unmapped_codes = [
            r[0] for r in c.execute(text("""
                SELECT f.ts_code FROM fund f
                LEFT JOIN fund_metrics m
                  ON m.ts_code = f.ts_code AND m.end_date = :ed AND m.calc_version = :v AND m."window" = 'inception'
                WHERE m.ts_code IS NULL
            """), {"ed": snap_date, "v": ver}).fetchall()
        ]
        miss_v2 = int(c.execute(text("""
            SELECT count(DISTINCT ts_code) FROM fund_nav_adj
            WHERE ts_code = ANY(:codes)
              AND calc_version = 'v2' AND nav_date <= :ed
              AND adj_nav IS NOT NULL AND adj_nav > 0
        """), {"codes": unmapped_codes, "ed": snap_date}).scalar()) if unmapped_codes else 0

        ytd_diff = int(c.execute(text("""
            SELECT count(*)
            FROM fund_metrics m
            JOIN fund_yearly_return y
              ON y.ts_code = m.ts_code AND y.year = EXTRACT(YEAR FROM m.end_date)::int AND y.calc_version = m.calc_version
            WHERE m.calc_version = :v AND m.end_date = :ed AND m."window" = 'ytd'
              AND m.is_money_fund = false AND m.is_complete = true
              AND (m.start_date IS DISTINCT FROM y.start_date
                   OR m.as_of_nav_date IS DISTINCT FROM y.end_date
                   OR m.total_return IS DISTINCT FROM y.total_return
                   OR m.volatility IS DISTINCT FROM y.volatility
                   OR m.max_drawdown IS DISTINCT FROM y.max_drawdown)
        """), {"ed": snap_date, "v": ver}).scalar())

        # Start-date blackout lag on trailing fund_metrics (NAV + money)
        bad_nav_lag = 0
        for w in ("1w", "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y"):
            tgt = window_target_start(snap_date, w)
            lim = max_start_lag_days(w)
            bad_nav_lag += int(c.execute(text("""
                SELECT count(*) FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed AND "window" = :w
                  AND is_money_fund = false AND is_complete = true
                  AND (:tgt - start_date) > :lim
            """), {"v": ver, "ed": snap_date, "w": w, "tgt": tgt, "lim": lim}).scalar())

        mon_rows_chk = c.execute(text("""
            SELECT "window", start_date, as_of_nav_date FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND is_money_fund = true
              AND is_complete = true AND "window" != 'inception'
        """), {"v": ver, "ed": snap_date}).fetchall()
        bad_mon_lag = sum(
            1 for w, sd, asof in mon_rows_chk
            if (sd - window_target_start(asof, w)).days > max_start_lag_days(w)
        )

        # Yearly blackout lags (NAV prior-year-end > 45d & money full-year late start > 45d)
        bad_yr_lag = int(c.execute(text("""
            SELECT count(*) FROM fund_yearly_return
            WHERE calc_version = :v AND (
                (is_money_fund = false AND start_date < make_date(year - 1, 12, 31) - 45)
                OR (is_money_fund = true AND is_full_year = true AND start_date > make_date(year, 1, 1) + 45)
            )
        """), {"v": ver}).scalar())

        # Delisted funds closed strictly before end_date must have NULL mgr_tenure_years & mgr_count
        ghost_mgr = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics m
            JOIN fund f ON f.ts_code = m.ts_code
            WHERE m.calc_version = :v AND m.end_date = :ed AND m."window" = 'inception'
              AND f.status = 'D'
              AND COALESCE(LEAST(f.delist_date, f.due_date), date '1900-01-01') < :ed
              AND (m.mgr_tenure_years IS NOT NULL OR m.mgr_count IS NOT NULL)
        """), {"v": ver, "ed": snap_date}).scalar())

        # ETF feeder funds (%联接%) should not carry bogus Tushare top-10 ratios; also unified sibling YoY check
        feeder_t10 = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics m
            JOIN fund f ON f.ts_code = m.ts_code
            WHERE m.calc_version = :v AND m.end_date = :ed AND m."window" = 'inception'
              AND f.name LIKE '%联接%' AND m.top10_holding_ratio IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM fund_stock_holding h
                  WHERE h.ts_code = m.ts_code AND h.end_date = m.top10_report_date
                    AND h.source = 'akshare' AND h.is_top10 = true
              )
        """), {"v": ver, "ed": snap_date}).scalar())

        sib_yoy_cnt = int(c.execute(text("""
            SELECT count(DISTINCT scale_change_yoy) FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
              AND ts_code IN ('001052.OF', '006382.OF', '022958.OF')
        """), {"v": ver, "ed": snap_date}).scalar())

        bad_fee_id = int(c.execute(text("""
            SELECT count(*) FROM fund_metrics
            WHERE calc_version = :v AND end_date = :ed AND "window" = 'inception'
              AND total_fee_rate_pct IS NOT NULL
              AND total_fee_rate_pct IS DISTINCT FROM round(mgmt_fee_pct + cust_fee_pct + COALESCE(sales_fee_pct, 0), 4)
        """), {"v": ver, "ed": snap_date}).scalar())

        # Independent SQL peer-rank verification (fund_metrics NAV & money + fund_yearly_return NAV & money)
        rk_diff_nav = int(c.execute(text("""
            WITH exp AS (
                SELECT ts_code, "window",
                       RANK() OVER (PARTITION BY "window", peer_group ORDER BY total_return DESC) AS rnk,
                       COUNT(*) OVER (PARTITION BY "window", peer_group) AS cnt
                FROM fund_metrics
                WHERE calc_version = :v AND end_date = :ed
                  AND is_money_fund = false AND is_complete = true AND is_stale = false AND total_return IS NOT NULL
            )
            SELECT count(*) FROM fund_metrics m
            LEFT JOIN exp e ON e.ts_code = m.ts_code AND e."window" = m."window"
            WHERE m.calc_version = :v AND m.end_date = :ed AND m.is_money_fund = false
              AND (m.peer_rank IS DISTINCT FROM e.rnk OR m.peer_count IS DISTINCT FROM e.cnt)
        """), {"v": ver, "ed": snap_date}).scalar())

        rk_diff_mon = int(c.execute(text("""
            WITH ref AS (
                SELECT (percentile_disc(0.5) WITHIN GROUP (ORDER BY m.as_of_nav_date) - 45) AS cutoff
                FROM fund_metrics m JOIN fund f ON f.ts_code = m.ts_code
                WHERE m.calc_version = :v AND m.end_date = :ed AND m."window" = 'inception'
                  AND m.is_money_fund = true AND f.status = 'L' AND m.as_of_nav_date IS NOT NULL
            ),
            exp AS (
                SELECT m.ts_code, m."window",
                       RANK() OVER (PARTITION BY m."window", m.peer_group ORDER BY m.money_7d_yield_mean DESC) AS rnk,
                       COUNT(*) OVER (PARTITION BY m."window", m.peer_group) AS cnt
                FROM fund_metrics m, ref
                WHERE m.calc_version = :v AND m.end_date = :ed
                  AND m.is_money_fund = true AND m.is_complete = true
                  AND m.money_7d_yield_mean IS NOT NULL AND m.as_of_nav_date >= ref.cutoff
            )
            SELECT count(*) FROM fund_metrics m
            LEFT JOIN exp e ON e.ts_code = m.ts_code AND e."window" = m."window"
            WHERE m.calc_version = :v AND m.end_date = :ed AND m.is_money_fund = true
              AND (m.peer_rank IS DISTINCT FROM e.rnk OR m.peer_count IS DISTINCT FROM e.cnt)
        """), {"v": ver, "ed": snap_date}).scalar())

        rk_diff_yr = int(c.execute(text("""
            WITH exp AS (
                SELECT ts_code, year,
                       CASE WHEN is_money_fund
                            THEN RANK() OVER (PARTITION BY year, peer_group, is_money_fund ORDER BY money_7d_yield_mean DESC)
                            ELSE RANK() OVER (PARTITION BY year, peer_group, is_money_fund ORDER BY total_return DESC)
                       END AS rnk,
                       COUNT(*) OVER (PARTITION BY year, peer_group, is_money_fund) AS cnt
                FROM fund_yearly_return
                WHERE calc_version = :v AND is_full_year = true
                  AND ((is_money_fund = false AND total_return IS NOT NULL)
                       OR (is_money_fund = true AND money_7d_yield_mean IS NOT NULL))
            )
            SELECT count(*) FROM fund_yearly_return y
            LEFT JOIN exp e ON e.ts_code = y.ts_code AND e.year = y.year
            WHERE y.calc_version = :v
              AND (y.peer_rank IS DISTINCT FROM e.rnk OR y.peer_count IS DISTINCT FROM e.cnt)
        """), {"v": ver}).scalar())

    # 16. Alembic ORM <-> DB zero drift
    alembic_exe = Path(sys.executable).parent / ("alembic.exe" if sys.platform == "win32" else "alembic")
    r_al = subprocess.run([str(alembic_exe), "check"], cwd=str(ROOT), capture_output=True, text=True)
    record("16. Alembic ORM <-> DB schema zero drift (`alembic check`)",
           r_al.returncode == 0, f"returncode={r_al.returncode}")

    ok17 = (
        miss_v2 == 0 and ytd_diff == 0 and bad_nav_lag == 0 and bad_mon_lag == 0
        and bad_yr_lag == 0 and ghost_mgr == 0 and feeder_t10 == 0 and sib_yoy_cnt == 1
        and bad_fee_id == 0 and rk_diff_nav == 0 and rk_diff_mon == 0 and rk_diff_yr == 0
    )
    record(
        "17. Audit invariants (0 miss_v2, ytd==2026, 0 blackout lags, 0 ghost mgr, 0 TS feeder top10, merged YoY, exact SQL ranks)",
        ok17,
        f"miss_v2={miss_v2}, ytd_diff={ytd_diff}, nav_lag={bad_nav_lag}, mon_lag={bad_mon_lag}, "
        f"yr_lag={bad_yr_lag}, ghost_mgr={ghost_mgr}, feeder_t10={feeder_t10}, sib_yoy_distinct={sib_yoy_cnt}, "
        f"fee_id={bad_fee_id}, rk_diff=({rk_diff_nav},{rk_diff_mon},{rk_diff_yr})",
    )

    elapsed = time.time() - t0
    failed = [n for n, ok, _ in checks if not ok]
    print()
    if failed:
        print(f"M5 CHECK FAILED ({len(failed)}/{len(checks)} failed) in {elapsed:.1f}s: {failed}")
        return 1
    print(f"M5 CHECK PASSED: ALL {len(checks)} ASSERTIONS SUCCEEDED in {elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
