"""One-off M7 probe for AkShare market-wide daily NAV endpoints via `akshare_client.call`."""
from __future__ import annotations

import logging
import sys
import time

from fund_quant.sources import akshare_client as akc

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)


def main() -> int:
    for api in ("fund_open_nav_em", "fund_exchange_nav_em", "fund_money_yield_em"):
        t0 = time.time()
        try:
            df = akc.call(api)
            print(f"\n=== {api}: rows={len(df)}, elapsed={time.time()-t0:.2f}s ===")
            print("COLUMNS:", list(df.columns))
            print(df.head(5).to_string())
        except Exception as exc:  # noqa: BLE001
            print(f"\n=== {api} FAILED ({time.time()-t0:.2f}s): {type(exc).__name__}: {exc} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
