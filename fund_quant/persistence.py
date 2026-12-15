"""Generic DataFrame -> PostgreSQL persistence helpers (standard & COPY bulk upsert).

Lives at the database infrastructure layer (strictly below both `collect` and `calc`)
so calculation modules never depend upward on collector packages.
"""
from __future__ import annotations

import json
import math
import uuid

import numpy as np
import pandas as pd
from sqlalchemy import BigInteger, Integer, SmallInteger, Table, func
from sqlalchemy.dialects.postgresql import insert

from .db import get_engine

CHUNK = 2000
BULK_COPY_THRESHOLD = 10000
_AUTO_TS_COLS = ("fetched_at", "calculated_at", "detected_at")


def parse_dates(df: pd.DataFrame, cols: list[str], fmt: str | None = "%Y%m%d") -> pd.DataFrame:
    """Convert date string columns to Python `date` (None when blank/invalid).

    When `fmt` is None, pandas parses standard ISO dates like `'YYYY-MM-DD'`.
    """
    out = df.copy()
    for c in cols:
        if c in out.columns:
            parsed = (
                pd.to_datetime(out[c], format=fmt, errors="coerce")
                if fmt is not None
                else pd.to_datetime(out[c], errors="coerce")
            )
            out[c] = parsed.dt.date
    return out


def clean_scalar(v):
    """Coerce numpy scalars, NaN/Inf, and pandas NA/NaT to plain Python values or None."""
    if v is None:
        return None
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if v is pd.NaT or v is pd.NA:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


# Backward-compatible alias
_clean = clean_scalar


def _coerce_cell(v, is_int: bool, col_name: str = "", *, json_dumps_containers: bool = False):
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str) if json_dumps_containers else v
    cv = clean_scalar(v)
    if cv is not None and is_int and isinstance(cv, float):
        if cv.is_integer():
            return int(cv)
        raise ValueError(f"Non-integer float {cv!r} for integer column {col_name!r}")
    return cv


def _bulk_copy_upsert(
    conn,
    table: Table,
    df: pd.DataFrame,
    cols: list[str],
    conflict_cols: list[str],
    update: bool,
) -> int:
    """Fast PostgreSQL upsert via COPY into an ON COMMIT DROP temp table + INSERT ON CONFLICT."""
    extra_defaults = [
        (c.name, c.default.arg)
        for c in table.columns
        if c.name not in cols and c.default is not None and getattr(c.default, "is_scalar", False)
    ]
    if extra_defaults:
        df = df.copy()
        cols = list(cols)
        for cname, cval in extra_defaults:
            df[cname] = cval
            cols.append(cname)

    tmp = f"_tmp_upsert_{uuid.uuid4().hex[:12]}"
    raw_conn = conn.connection.driver_connection
    col_sql = ", ".join(f'"{c}"' for c in cols)
    conflict_sql = ", ".join(f'"{c}"' for c in conflict_cols)
    int_flags = [isinstance(table.columns[c].type, (Integer, BigInteger, SmallInteger)) for c in cols]

    with raw_conn.cursor() as cur:
        cur.execute(f'CREATE TEMP TABLE "{tmp}" (LIKE "{table.name}" INCLUDING DEFAULTS) ON COMMIT DROP')
        with cur.copy(f'COPY "{tmp}" ({col_sql}) FROM STDIN') as copy:
            for row in df[cols].itertuples(index=False, name=None):
                copy.write_row(tuple(
                    _coerce_cell(v, is_i, col, json_dumps_containers=True)
                    for col, v, is_i in zip(cols, row, int_flags)
                ))

        action = "DO NOTHING"
        if update:
            upd_parts = [f'"{c}" = EXCLUDED."{c}"' for c in cols if c not in conflict_cols]
            for ts_col in _AUTO_TS_COLS:
                if ts_col in table.columns and ts_col not in cols and ts_col not in conflict_cols:
                    upd_parts.append(f'"{ts_col}" = now()')
            if upd_parts:
                action = f"DO UPDATE SET {', '.join(upd_parts)}"

        cur.execute(
            f'INSERT INTO "{table.name}" ({col_sql}) '
            f'SELECT {col_sql} FROM "{tmp}" '
            f'ON CONFLICT ({conflict_sql}) {action}'
        )
    return len(df)


def upsert(
    table: Table,
    df: pd.DataFrame,
    conflict_cols: list[str],
    update: bool = True,
    conn=None,
) -> int:
    """Insert rows; on conflict update all non-key columns (or do nothing). Returns rows sent."""
    if df.empty:
        return 0
    cols = [c.name for c in table.columns if c.name in df.columns]

    def _exec(c):
        if len(df) >= BULK_COPY_THRESHOLD and c.dialect.name == "postgresql":
            _bulk_copy_upsert(c, table, df, cols, conflict_cols, update)
            return
        int_flags = [isinstance(table.columns[c_name].type, (Integer, BigInteger, SmallInteger)) for c_name in cols]
        records = [
            {col: _coerce_cell(v, is_i, col) for col, v, is_i in zip(cols, row, int_flags)}
            for row in df[cols].itertuples(index=False, name=None)
        ]
        # Guard PostgreSQL's 65,535 wire-protocol bind-parameter limit on wide tables
        chunk_sz = max(1, min(CHUNK, 60_000 // max(1, len(cols))))
        for i in range(0, len(records), chunk_sz):
            stmt = insert(table).values(records[i:i + chunk_sz])
            if update:
                upd = {col: stmt.excluded[col] for col in cols if col not in conflict_cols}
                for ts_col in _AUTO_TS_COLS:
                    if ts_col in table.columns and ts_col not in upd and ts_col not in conflict_cols:
                        upd[ts_col] = func.now()
                stmt = (
                    stmt.on_conflict_do_update(index_elements=conflict_cols, set_=upd)
                    if upd
                    else stmt.on_conflict_do_nothing(index_elements=conflict_cols)
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=conflict_cols)
            c.execute(stmt)

    if conn is not None:
        _exec(conn)
    else:
        with get_engine().begin() as c:
            _exec(c)
    return len(df)
