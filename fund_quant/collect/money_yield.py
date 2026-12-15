"""Official money-market fund daily yield collector (AkShare).

Stores raw AkShare/Eastmoney 7-day annualized yields (`yield_7d_pct` in %) and income per
10,000 units (`income_per_10k` in CNY) into the dedicated `fund_money_yield` table — strictly
separate from `fund_nav` (HANDOFF §0.9) so synthetic rows are never fabricated into `fund_nav`.

Endpoints (all routed through `akshare_client.call` for `.json.gz` archiving, `fetch_log`,
and global `_throttle()` rate limiting):
- `fund_open_fund_info_em(symbol, indicator="7日年化收益率" | "每万份收益")`:
  1 HTTP call per indicator fetching the full 10+ year history (`pingzhongdata/{c6}.js`).
- `fund_money_yield_em()`:
  1 bulk market-wide call returning the latest 2 trading days for ~550 open money funds.
"""
from __future__ import annotations

import logging
import math
import re
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

import pandas as pd
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from ..db import get_engine
from ..domain import KNOWN_AMORTIZED_CODES, MONEY_FUND_TYPES
from ..exceptions import AkShareCircuitBreakerError
from ..models import CollectTask, FundMoneyYield
from ..sources import akshare_client as akc
from ..sources.tushare_client import redact_secret
from .checkpoint import record_task_result, run_resumable

log = logging.getLogger(__name__)

AMORTIZED_COST_FUND_TYPES = MONEY_FUND_TYPES
MONEY_YIELD_HIST_TASK = "m7_ak_money_yield_hist"
MONEY_YIELD_DAILY_TASK = "m7_daily_ak_money_yield"
_KNOWN_EXTRA_MONEY_CODES = tuple(sorted(KNOWN_AMORTIZED_CODES))

_MONEY_Y7D_COL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-7日年化%?$")
_MONEY_INC_COL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-万份收益$")
_CHUNK = 2000


# ---------------------------------------------------------------------------
# Pure normalizers & parsers (100% offline unit-testable)
# ---------------------------------------------------------------------------


def _parse_finite_float(val: Any, *, strip_percent: bool = False) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "--", "---", "None", "nan", "NaN", "N/A"):
        return None
    if strip_percent and s.endswith("%"):
        s = s[:-1].strip()
    try:
        f = float(s)
    except ValueError:
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _parse_date_val(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s or s in ("-", "--", "None", "NaT", "nan"):
        return None
    try:
        ts = pd.to_datetime(s, errors="coerce")
    except Exception:  # noqa: BLE001
        return None
    if pd.isna(ts):
        return None
    return ts.date()


def extract_em_money_date_columns(
    columns: Iterable[str],
) -> list[tuple[date, str | None, str | None]]:
    """Extract sorted `(yield_date, yield_7d_col, income_10k_col)` triples from `fund_money_yield_em`."""
    by_date: dict[date, list[str | None]] = {}
    for col in columns:
        cname = str(col).strip()
        m_y = _MONEY_Y7D_COL_RE.match(cname)
        if m_y:
            try:
                d = date.fromisoformat(m_y.group(1))
            except ValueError:
                continue
            by_date.setdefault(d, [None, None])[0] = cname
            continue
        m_i = _MONEY_INC_COL_RE.match(cname)
        if m_i:
            try:
                d = date.fromisoformat(m_i.group(1))
            except ValueError:
                continue
            by_date.setdefault(d, [None, None])[1] = cname
    return [(d, cols[0], cols[1]) for d, cols in sorted(by_date.items())]


def normalize_ak_money_info_pair(
    ts_code: str,
    yield7d_df: pd.DataFrame | None,
    income10k_df: pd.DataFrame | None = None,
    *,
    min_date: date | None = None,
) -> pd.DataFrame:
    """Normalize `fund_open_fund_info_em` 7d-yield & income-per-10k frames into `fund_money_yield` schema.

    Preserves raw upstream values verbatim (`yield_7d_pct` in `%`, `income_per_10k` in CNY/10k).
    """
    out_cols = ["ts_code", "yield_date", "income_per_10k", "yield_7d_pct", "api", "source"]
    by_date: dict[date, list[float | None]] = {}

    if yield7d_df is not None and not yield7d_df.empty and "净值日期" in yield7d_df.columns:
        val_col = "7日年化收益率" if "7日年化收益率" in yield7d_df.columns else (
            yield7d_df.columns[1] if len(yield7d_df.columns) >= 2 else None
        )
        if val_col is not None:
            for d_raw, v_raw in zip(yield7d_df["净值日期"].tolist(), yield7d_df[val_col].tolist()):
                d = _parse_date_val(d_raw)
                if d is None or (min_date is not None and d < min_date):
                    continue
                v = _parse_finite_float(v_raw, strip_percent=True)
                if v is None:
                    continue
                by_date.setdefault(d, [None, None])[1] = v

    if income10k_df is not None and not income10k_df.empty and "净值日期" in income10k_df.columns:
        val_col = "每万份收益" if "每万份收益" in income10k_df.columns else (
            income10k_df.columns[1] if len(income10k_df.columns) >= 2 else None
        )
        if val_col is not None:
            for d_raw, v_raw in zip(income10k_df["净值日期"].tolist(), income10k_df[val_col].tolist()):
                d = _parse_date_val(d_raw)
                if d is None or (min_date is not None and d < min_date):
                    continue
                v = _parse_finite_float(v_raw, strip_percent=False)
                if v is None:
                    continue
                by_date.setdefault(d, [None, None])[0] = v

    if not by_date:
        return pd.DataFrame(columns=out_cols)

    records = [
        (ts_code, d, pair[0], pair[1], "fund_open_fund_info_em", "akshare")
        for d, pair in sorted(by_date.items())
        if pair[0] is not None or pair[1] is not None
    ]
    if not records:
        return pd.DataFrame(columns=out_cols)
    return pd.DataFrame(records, columns=out_cols)


def normalize_ak_money_daily_em_df(
    raw_df: pd.DataFrame | None,
    money_code6_map: dict[str, str],
    *,
    target_dates: set[date] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Normalize bulk `fund_money_yield_em()` DataFrame into `fund_money_yield` schema.

    `money_code6_map` maps 6-digit fund code -> canonical `ts_code` for known money-market funds.
    """
    out_cols = ["ts_code", "yield_date", "income_per_10k", "yield_7d_pct", "api", "source"]
    if raw_df is None or raw_df.empty or "基金代码" not in raw_df.columns:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": 0,
            "date_cols": [],
            "unmatched_code6": 0,
            "emitted_rows": 0,
        }

    date_triples = extract_em_money_date_columns(raw_df.columns)
    if target_dates is not None:
        date_triples = [t for t in date_triples if t[0] in target_dates]
    if not date_triples:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": len(raw_df),
            "date_cols": [],
            "unmatched_code6": 0,
            "emitted_rows": 0,
        }

    code_vals = raw_df["基金代码"].tolist()
    col_arrays = [
        (
            yd,
            raw_df[y_col].tolist() if y_col is not None else None,
            raw_df[i_col].tolist() if i_col is not None else None,
        )
        for yd, y_col, i_col in date_triples
    ]

    records: list[tuple[str, date, float | None, float | None, str, str]] = []
    unmatched: set[str] = set()
    for idx, raw_code in enumerate(code_vals):
        c6 = str(raw_code).strip().zfill(6)
        ts_code = money_code6_map.get(c6)
        if not ts_code:
            unmatched.add(c6)
            continue
        for yd, y_vals, i_vals in col_arrays:
            y7 = _parse_finite_float(y_vals[idx], strip_percent=True) if y_vals is not None else None
            inc = _parse_finite_float(i_vals[idx], strip_percent=False) if i_vals is not None else None
            if y7 is None and inc is None:
                continue
            records.append((ts_code, yd, inc, y7, "fund_money_yield_em", "akshare"))

    if not records:
        return pd.DataFrame(columns=out_cols), {
            "raw_rows": len(raw_df),
            "date_cols": [d.isoformat() for d, _, _ in date_triples],
            "unmatched_code6": len(unmatched),
            "emitted_rows": 0,
        }

    df = (
        pd.DataFrame(records, columns=out_cols)
        .drop_duplicates(["ts_code", "yield_date"], keep="last")
        .sort_values(["ts_code", "yield_date"])
        .reset_index(drop=True)
    )
    return df, {
        "raw_rows": len(raw_df),
        "date_cols": [d.isoformat() for d, _, _ in date_triples],
        "unmatched_code6": len(unmatched),
        "emitted_rows": len(df),
    }


def _is_no_money_yield_error(exc: BaseException) -> bool:
    """Return True when AkShare raises a deterministic 'this fund has no money-yield series' error.

    Floating-NAV money funds (e.g. 007869.OF) and some delisted/unindexed funds do not define
    `Data_sevenDaysYearIncome` / `Data_millionCopiesIncome` in Eastmoney's `pingzhongdata/{c6}.js`.
    """
    if isinstance(exc, (IndexError, ValueError, KeyError, AttributeError)):
        return True
    ename = type(exc).__name__
    if ename.startswith("JS") or ename == "InvalidParameterError":
        return True
    msg = str(exc)
    if "没有“" in msg or "is not defined" in msg:
        return True
    return False


# ---------------------------------------------------------------------------
# DB persistence & universe queries
# ---------------------------------------------------------------------------


def upsert_money_yield(df: pd.DataFrame, *, engine: Engine | None = None) -> int:
    """Idempotent COALESCE upsert into `fund_money_yield` (never overwrites non-null field with NULL)."""
    if df is None or df.empty:
        return 0
    eng = engine or get_engine()
    table = FundMoneyYield.__table__
    cols = ["ts_code", "yield_date", "income_per_10k", "yield_7d_pct", "api", "source"]
    work = df.copy()
    for c in cols:
        if c not in work.columns:
            work[c] = "akshare" if c == "source" else None
    work = work[cols].drop_duplicates(["ts_code", "yield_date"], keep="last")

    def _clean_val(v: Any) -> Any:
        if v is None:
            return None
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        try:
            if pd.isna(v):
                return None
        except (TypeError, ValueError):
            pass
        return v

    rows_dicts = [
        {c: _clean_val(v) for c, v in zip(cols, tup)}
        for tup in work.itertuples(index=False, name=None)
    ]

    total = 0
    with eng.begin() as conn:
        for i in range(0, len(rows_dicts), _CHUNK):
            chunk = rows_dicts[i : i + _CHUNK]
            stmt = pg_insert(table).values(chunk)
            updates = {
                k: func.coalesce(stmt.excluded[k], table.c[k])
                for k in ("income_per_10k", "yield_7d_pct", "api")
            }
            updates["source"] = stmt.excluded.source
            stmt = stmt.on_conflict_do_update(
                index_elements=["ts_code", "yield_date"],
                set_={**updates, "fetched_at": func.now()},
                where=or_(*(table.c[k].is_distinct_from(v) for k, v in updates.items())),
            )
            total += len(conn.execute(stmt.returning(table.c.ts_code)).all())
    return total


def load_live_money_codes(
    engine: Engine | None = None,
    *,
    include_delisted: bool = False,
) -> list[str]:
    """Return money-market / short-term wealth-mgmt fund codes ordered by latest net_asset DESC."""
    eng = engine or get_engine()
    status_clause = "" if include_delisted else "AND (f.status = 'L' OR f.status IS NULL)"
    sql = text(
        f"""
        SELECT f.ts_code
        FROM fund f
        LEFT JOIN LATERAL (
            SELECT n.net_asset
            FROM fund_nav n
            WHERE n.ts_code = f.ts_code AND n.net_asset IS NOT NULL
            ORDER BY n.nav_date DESC
            LIMIT 1
        ) ln ON true
        WHERE (f.fund_type = ANY(:ftypes) OR f.ts_code = ANY(:extras))
          {status_clause}
        ORDER BY ln.net_asset DESC NULLS LAST, f.ts_code
        """
    )
    with eng.connect() as c:
        return [
            r[0]
            for r in c.execute(
                sql,
                {
                    "ftypes": list(AMORTIZED_COST_FUND_TYPES),
                    "extras": list(_KNOWN_EXTRA_MONEY_CODES),
                },
            ).fetchall()
        ]


def _load_money_code6_map(engine: Engine) -> dict[str, str]:
    """Map 6-digit fund code -> ts_code for money-market funds (preferring live status='L')."""
    sql = text(
        """
        SELECT ts_code, status
        FROM fund
        WHERE fund_type = ANY(:ftypes) OR ts_code = ANY(:extras)
        ORDER BY CASE WHEN status = 'L' THEN 0 WHEN status IS NULL THEN 1 ELSE 2 END, ts_code
        """
    )
    out: dict[str, str] = {}
    with engine.connect() as c:
        for ts_code, _status in c.execute(
            sql,
            {
                "ftypes": list(AMORTIZED_COST_FUND_TYPES),
                "extras": list(_KNOWN_EXTRA_MONEY_CODES),
            },
        ).fetchall():
            c6 = ts_code.split(".", 1)[0]
            out.setdefault(c6, ts_code)
    return out


# ---------------------------------------------------------------------------
# Collectors (resumable backfill + daily incremental refresh)
# ---------------------------------------------------------------------------


def _fetch_one_fund_money_yield(
    ts_code: str,
    *,
    include_income_10k: bool = True,
    min_date: date | None = None,
) -> tuple[pd.DataFrame, bool]:
    """Fetch one fund's 7d-yield (and optional income-per-10k) via `fund_open_fund_info_em`.

    Returns `(normalized_df, is_non_amortized)` where `is_non_amortized=True` means Eastmoney
    explicitly lacks money-yield series for this fund (e.g. floating-NAV money fund).
    """
    c6 = ts_code.split(".", 1)[0]
    try:
        df_y7 = akc.call("fund_open_fund_info_em", symbol=c6, indicator="7日年化收益率")
    except Exception as exc:  # noqa: BLE001
        if _is_no_money_yield_error(exc):
            return pd.DataFrame(), True
        raise

    df_inc: pd.DataFrame | None = None
    if include_income_10k:
        try:
            df_inc = akc.call("fund_open_fund_info_em", symbol=c6, indicator="每万份收益")
        except Exception as exc:  # noqa: BLE001
            if _is_no_money_yield_error(exc):
                df_inc = None
            else:
                raise

    norm = normalize_ak_money_info_pair(ts_code, df_y7, df_inc, min_date=min_date)
    return norm, False


def collect_money_yield_backfill(
    codes: Sequence[str] | None = None,
    *,
    include_income_10k: bool = True,
    workers: int = 4,
    max_consecutive_failures: int = 10,
    retry_failed_only: bool = False,
    force: bool = False,
    task_name: str = MONEY_YIELD_HIST_TASK,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Resumable backfill of official 7d-yield & income-per-10k history for money-market funds."""
    eng = engine or get_engine()
    targets = list(codes) if codes is not None else load_live_money_codes(eng)
    if not targets:
        return {"task": task_name, "total": 0, "ok": 0, "failed": [], "failed_count": 0, "rows": 0}

    breaker_lock = threading.Lock()
    state = {"consec_failures": 0, "non_amortized": 0}

    def _worker(ts_code: str) -> int:
        try:
            df, is_non_amort = _fetch_one_fund_money_yield(
                ts_code, include_income_10k=include_income_10k,
            )
        except Exception as exc:  # noqa: BLE001
            with breaker_lock:
                state["consec_failures"] += 1
                cnt = state["consec_failures"]
            if cnt >= max_consecutive_failures:
                raise AkShareCircuitBreakerError(
                    f"AkShare 连续 {cnt} 次网络/HTTP 异常，触发防反爬熔断: "
                    f"{type(exc).__name__}: {redact_secret(str(exc))[:200]}"
                ) from exc
            raise

        with breaker_lock:
            state["consec_failures"] = 0
            if is_non_amort:
                state["non_amortized"] += 1

        if df.empty:
            return 0
        return upsert_money_yield(df, engine=eng)

    res = run_resumable(
        task_name,
        targets,
        _worker,
        workers=max(1, min(int(workers), 4)),
        retry_failed_only=retry_failed_only,
        force=force,
        log_every=50,
        engine=eng,
    )
    res["non_amortized_skipped"] = state["non_amortized"]
    return res


def collect_money_yield_daily(
    *,
    include_income_10k: bool = True,
    workers: int = 4,
    max_consecutive_failures: int = 10,
    tail_lookback_days: int = 14,
    task_name: str = MONEY_YIELD_DAILY_TASK,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Daily incremental money-market yield update: fast market bulk + targeted tail catch-up.

    1. Calls `ak.fund_money_yield_em()` once (~3s) covering ~550 funds for the latest 2 days.
    2. Finds remaining live money funds whose latest `fund_money_yield.yield_date < bulk_max_date`
       (excluding funds already marked 0-row non-amortized in `m7_ak_money_yield_hist`) and
       refreshes only their trailing window (`min_date = max_existing - tail_lookback_days`,
       or full history for newly launched money funds with no rows yet).
    """
    eng = engine or get_engine()
    started = datetime.now(timezone.utc)
    code6_map = _load_money_code6_map(eng)

    # Step 1: Fast bulk market snapshot (~550 funds, 1 HTTP call)
    raw_bulk = akc.call("fund_money_yield_em")
    bulk_df, bulk_stats = normalize_ak_money_daily_em_df(raw_bulk, code6_map)
    bulk_rows = upsert_money_yield(bulk_df, engine=eng) if not bulk_df.empty else 0

    bulk_dates = [date.fromisoformat(d) for d in bulk_stats.get("date_cols", [])]
    latest_bulk_date: date | None = max(bulk_dates) if bulk_dates else None

    # Step 2: Targeted tail refresh for live money funds not yet at `latest_bulk_date`
    live_codes = load_live_money_codes(eng)
    with eng.connect() as c:
        existing_max: dict[str, date] = {
            r[0]: r[1]
            for r in c.execute(
                text("SELECT ts_code, max(yield_date) FROM fund_money_yield GROUP BY ts_code")
            ).fetchall()
            if r[1] is not None
        }
        known_empty: set[str] = {
            r[0]
            for r in c.execute(
                select(CollectTask.key).where(
                    CollectTask.task == MONEY_YIELD_HIST_TASK,
                    CollectTask.status == "ok",
                    CollectTask.rows == 0,
                )
            ).fetchall()
        }

    stale_targets: list[str] = []
    for code in live_codes:
        if code in known_empty and code not in existing_max:
            continue
        cur_max = existing_max.get(code)
        if latest_bulk_date is None:
            if cur_max is None:
                stale_targets.append(code)
        elif cur_max is None or cur_max < latest_bulk_date:
            stale_targets.append(code)

    tail_ok = 0
    tail_rows = 0
    tail_failed: list[str] = []
    breaker_tripped = False
    breaker_msg: str | None = None

    if stale_targets:
        from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

        breaker_lock = threading.Lock()
        consec_failures = 0
        abort_ev = threading.Event()
        max_w = max(1, min(int(workers), 4))

        def _refresh_one(code: str) -> int:
            if abort_ev.is_set():
                return 0
            cur_max = existing_max.get(code)
            min_d = (cur_max - timedelta(days=max(1, tail_lookback_days))) if cur_max is not None else None
            df, is_non_amort = _fetch_one_fund_money_yield(
                code, include_income_10k=include_income_10k, min_date=min_d,
            )
            if is_non_amort and cur_max is None:
                # Cache 0-row non-amortized result so future daily runs skip it immediately
                now_ts = datetime.now(timezone.utc)
                record_task_result(
                    MONEY_YIELD_HIST_TASK,
                    code,
                    status="ok",
                    rows=0,
                    error=None,
                    started_at=now_ts,
                    finished_at=now_ts,
                    engine=eng,
                )
            if df.empty:
                return 0
            return upsert_money_yield(df, engine=eng)

        with ThreadPoolExecutor(max_workers=max_w) as pool:
            it = iter(stale_targets)
            inflight: dict[Future[int], str] = {}

            def _submit_next() -> bool:
                if abort_ev.is_set():
                    return False
                try:
                    c_next = next(it)
                except StopIteration:
                    return False
                inflight[pool.submit(_refresh_one, c_next)] = c_next
                return True

            for _ in range(max_w * 2):
                if not _submit_next():
                    break

            while inflight:
                done, _ = wait(inflight.keys(), return_when=FIRST_COMPLETED)
                for fut in done:
                    code = inflight.pop(fut)
                    try:
                        n = fut.result()
                        with breaker_lock:
                            consec_failures = 0
                        tail_ok += 1
                        tail_rows += int(n)
                    except Exception as exc:  # noqa: BLE001
                        tail_failed.append(code)
                        with breaker_lock:
                            consec_failures += 1
                            cnt = consec_failures
                        if cnt >= max_consecutive_failures:
                            abort_ev.set()
                            breaker_tripped = True
                            breaker_msg = (
                                f"AkShare 连续 {cnt} 次异常触发熔断: "
                                f"{type(exc).__name__}: {redact_secret(str(exc))[:200]}"
                            )
                            log.warning("[money_yield_daily] %s", breaker_msg)
                    if not abort_ev.is_set():
                        _submit_next()

    total_rows = bulk_rows + tail_rows
    run_key = latest_bulk_date.isoformat() if latest_bulk_date else date.today().isoformat()
    status = "degraded" if breaker_tripped or tail_failed else "ok"
    record_task_result(
        task_name,
        run_key,
        status=status,
        rows=total_rows,
        error=breaker_msg,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
        engine=eng,
    )
    summary = {
        "task": task_name,
        "latest_bulk_date": latest_bulk_date.isoformat() if latest_bulk_date else None,
        "bulk_rows": bulk_rows,
        "bulk_unmatched_code6": bulk_stats.get("unmatched_code6", 0),
        "tail_targets": len(stale_targets),
        "tail_ok": tail_ok,
        "tail_rows": tail_rows,
        "tail_failed_count": len(tail_failed),
        "breaker_tripped": breaker_tripped,
        "rows": total_rows,
        "ok": (1 if bulk_rows > 0 else 0) + tail_ok,
    }
    log.info("[money_yield_daily] done: %s", summary)
    return summary
