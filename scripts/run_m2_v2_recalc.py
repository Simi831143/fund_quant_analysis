"""Recalculate `fund_nav_adj` (calc_version='v2', retaining 'v1') and run full M2 validation."""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from fund_quant.calc.nav_adj import CALC_VERSION_V2, calculate_nav_adj_all
from fund_quant.calc.validate_m2 import validate_m2_all
from fund_quant.config import ROOT
from fund_quant.db import get_engine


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


def main() -> int:
    day = datetime.now().strftime("%Y%m%d")
    log_path = ROOT / "logs" / f"m2_v2_recalc_{day}.log"
    setup_logging(log_path)
    log = logging.getLogger("m2_v2")
    t_all = time.time()

    eng = get_engine()
    log.info("Clearing stale v1 data_quality_issue rows before fresh v2 computation + validation...")
    with eng.begin() as c:
        c.execute(text("DELETE FROM data_quality_issue"))

    t0 = time.time()
    res_adj = calculate_nav_adj_all(calc_version=CALC_VERSION_V2)
    log.info("DONE nav_adj v2 in %.1fs: %s", time.time() - t0, json.dumps(res_adj, ensure_ascii=False))

    t0 = time.time()
    res_val = validate_m2_all(calc_version=CALC_VERSION_V2)
    log.info("DONE validate_m2 v2 in %.1fs: %s", time.time() - t0, json.dumps(res_val, ensure_ascii=False))

    log.info("Running VACUUM ANALYZE on fund_nav_adj and data_quality_issue...")
    t0 = time.time()
    eng_auto = eng.execution_options(isolation_level="AUTOCOMMIT")
    with eng_auto.connect() as c:
        c.execute(text("VACUUM ANALYZE fund_nav_adj"))
        c.execute(text("VACUUM ANALYZE data_quality_issue"))
        c.execute(text("VACUUM ANALYZE fund_split"))
    log.info("VACUUM ANALYZE done in %.1fs", time.time() - t0)

    log.info("M2 v2 RECALC + VALIDATION COMPLETE in %.1fs (%.2fm)", time.time() - t_all, (time.time() - t_all) / 60.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
