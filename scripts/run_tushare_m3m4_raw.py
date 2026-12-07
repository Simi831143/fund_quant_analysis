"""Background Tushare raw archive backfill for remaining M3 & M4 endpoints (A3).

Archives 100% of raw responses to `data/raw/tushare/<api>/...json.gz` and records
`fetch_log` + `collect_task` checkpoints WITHOUT modifying M3/M4 database schema yet.
Runs strictly one Tushare task at a time (<= settings.tushare_workers threads).
"""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select

from fund_quant.collect.checkpoint import run_resumable
from fund_quant.config import ROOT, settings
from fund_quant.db import get_engine
from fund_quant.models import Fund
from fund_quant.sources import tushare_client as tsc

INDEX_MARKETS = ["SSE", "SZSE", "CSI", "SW", "MSCI", "CICC", "OTH"]

CORE_INDICES = [
    # A-share core benchmarks (HANDOFF M4)
    "000300.SH",  # 沪深300
    "000905.SH",  # 中证500
    "000852.SH",  # 中证1000
    "000906.SH",  # 中证800
    "000001.SH",  # 上证指数
    "399001.SZ",  # 深证成指
    "399006.SZ",  # 创业板指
    "000016.SH",  # 上证50
    "000688.SH",  # 科创50
    "399005.SZ",  # 中小100
    "000985.CSI", # 中证全指
    # Bond / convertible bond benchmarks
    "H11001.CSI", # 中证全债
    "H11009.CSI", # 中证综合债
    "000012.SH",  # 上证国债
    "000011.SH",  # 上证基金指数
    "000832.CSI", # 中证转债
    "930950.CSI", # 中证10年国债
    "399975.SZ",  # 中证全指证券
]

GLOBAL_INDICES = [
    "HSI",     # 恒生指数
    "SPX",     # 标普500
    "IXIC",    # 纳斯达克综合
    "DJI",     # 道琼斯工业
    "HSTECH",  # 恒生科技
    "N225",    # 日经225
    "FTSE",    # 富时100
    "GDAXI",   # 德国DAX
    "FCHI",    # 法国CAC40
    "CSX5P",   # 欧洲斯托克50
]


def setup_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(fh)
    root.addHandler(sh)


def quarter_periods(start_year: int = 1998, end_date: date | None = None) -> list[str]:
    today = end_date or date.today()
    out = []
    for y in range(start_year, today.year + 1):
        for mmdd in ("0331", "0630", "0930", "1231"):
            d = date(y, int(mmdd[:2]), int(mmdd[2:]))
            if d <= today:
                out.append(f"{y}{mmdd}")
    return out


def _run_with_retry(task: str, keys: list[str], fn, *, workers: int, log_every: int = 500) -> dict:
    res = run_resumable(task, keys, fn, workers=workers, log_every=log_every)
    if res["failed_count"] > 0:
        res_retry = run_resumable(task, keys, fn, workers=workers, retry_failed_only=True, log_every=log_every)
        res["retry"] = {k: v for k, v in res_retry.items() if k != "failed"}
        res["failed_after_retry"] = res_retry["failed_count"]
    return res


def main() -> int:
    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"tushare_m3m4_raw_{day}.log"
    setup_logging(log_path)
    log = logging.getLogger("tushare_m3m4_raw")
    log.info("Starting A3 M3/M4 Tushare raw archive backfill, log=%s", log_path)

    eng = get_engine()
    with eng.connect() as c:
        all_codes = [r[0] for r in c.execute(select(Fund.ts_code).order_by(Fund.ts_code))]
        ex_codes = [r[0] for r in c.execute(select(Fund.ts_code).where(Fund.market == "E").order_by(Fund.ts_code))]

    today_str = date.today().strftime("%Y%m%d")
    w = settings.tushare_workers
    summary = []
    t0_all = time.time()

    def step(name: str, fn):
        t0 = time.time()
        log.info("=== START %s ===", name)
        res = fn()
        dt = time.time() - t0
        compact = {**res, "failed": res["failed"][:20]} if isinstance(res, dict) and "failed" in res else res
        log.info("=== DONE %s in %.1fs: %s ===", name, dt, json.dumps(compact, ensure_ascii=False, default=str))
        summary.append({"name": name, "elapsed_s": round(dt, 1), "result": compact})

    # 1. Shibor full history
    step("raw_m4_shibor", lambda: _run_with_retry(
        "raw_m4_shibor", ["all"],
        lambda _k: len(tsc.query("shibor", paged=True, start_date="20060101", end_date=today_str)),
        workers=1, log_every=1,
    ))

    # 2. Index basic across markets
    step("raw_m4_index_basic", lambda: _run_with_retry(
        "raw_m4_index_basic", INDEX_MARKETS,
        lambda m: len(tsc.query("index_basic", paged=True, market=m)),
        workers=min(w, len(INDEX_MARKETS)), log_every=5,
    ))

    # 3. Core A-share & bond index_daily
    step("raw_m4_index_daily", lambda: _run_with_retry(
        "raw_m4_index_daily", CORE_INDICES,
        lambda code: len(tsc.query("index_daily", paged=True, ts_code=code, start_date="19900101", end_date=today_str)),
        workers=min(w, len(CORE_INDICES)), log_every=10,
    ))

    # 4. Global indices
    step("raw_m4_index_global", lambda: _run_with_retry(
        "raw_m4_index_global", GLOBAL_INDICES,
        lambda code: len(tsc.query("index_global", paged=True, ts_code=code, start_date="19900101", end_date=today_str)),
        workers=min(w, len(GLOBAL_INDICES)), log_every=10,
    ))

    # 5. Exchange fund daily quotes (M4)
    step("raw_m4_fund_daily", lambda: _run_with_retry(
        "raw_m4_fund_daily", ex_codes,
        lambda code: len(tsc.query("fund_daily", paged=True, ts_code=code)),
        workers=w, log_every=500,
    ))

    # 6. Exchange fund adj factors (M4)
    step("raw_m4_fund_adj", lambda: _run_with_retry(
        "raw_m4_fund_adj", ex_codes,
        lambda code: len(tsc.query("fund_adj", paged=True, ts_code=code)),
        workers=w, log_every=500,
    ))

    # 7. Fund stock holdings by quarter period (M3)
    periods = quarter_periods(1998)
    step("raw_m3_fund_portfolio", lambda: _run_with_retry(
        "raw_m3_fund_portfolio", periods,
        lambda p: len(tsc.query("fund_portfolio", paged=True, period=p)),
        workers=w, log_every=20,
    ))

    # 8. Fund shares for all 33,594 funds (M3)
    step("raw_m3_fund_share", lambda: _run_with_retry(
        "raw_m3_fund_share", all_codes,
        lambda code: len(tsc.query("fund_share", paged=True, ts_code=code)),
        workers=w, log_every=500,
    ))

    dt_all = time.time() - t0_all
    log.info("A3 M3/M4 RAW ARCHIVE BACKFILL COMPLETE in %.1fs (%.2fh)", dt_all, dt_all / 3600.0)
    log.info("SUMMARY: %s", json.dumps(summary, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
