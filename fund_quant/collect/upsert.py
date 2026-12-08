"""Generic DataFrame -> PostgreSQL upsert helpers (standard & high-throughput COPY upsert)."""
from __future__ import annotations

import json
import math
import uuid

import numpy as np
import pandas as pd
from sqlalchemy import BigInteger, Integer, SmallInteger, Table, func
from sqlalchemy.dialects.postgresql import insert

from ..db import get_engine

CHUNK = 2000
BULK_COPY_THRESHOLD = 10000


def parse_dates(df: pd.DataFrame, cols: list[str], fmt: str | None = "%Y%m%d") -> pd.DataFrame:
    """Convert date string columns to python date (None when blank/invalid).

    When fmt is None, pandas parses standard ISO dates like 'YYYY-MM-DD'.
    """
    df = df.copy()
    for c in cols:
        if c in df.columns:
            if fmt is not None:
                df[c] = pd.to_datetime(df[c], format=fmt, errors="coerce").dt.date
            else:
                df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    return df


def _clean(v):
    if v is None:
        return None
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if v is pd.NaT or v is pd.NA:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _bulk_copy_upsert(conn, table: Table, df: pd.DataFrame, cols: list[str],
                      conflict_cols: list[str], update: bool) -> int:
    """Fast PostgreSQL upsert via COPY into an ON COMMIT DROP temp table + INSERT ON CONFLICT."""
    # Fill Python-side scalar column defaults (e.g. FetchedMixin.source='tushare') not present in df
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

    int_flags = [
        isinstance(table.columns[c].type, (Integer, BigInteger, SmallInteger))
        for c in cols
    ]

    def _fmt_copy_val(v, is_int: bool):
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)
        cv = _clean(v)
        if cv is None:
            return None
        if is_int and isinstance(cv, float):
            if cv.is_integer():
                return int(cv)
            raise ValueError(f"Non-integer float {cv!r} for integer column")
        return cv

    with raw_conn.cursor() as cur:
        cur.execute(
            f'CREATE TEMP TABLE "{tmp}" (LIKE "{table.name}" INCLUDING DEFAULTS) ON COMMIT DROP'
        )
        with cur.copy(f'COPY "{tmp}" ({col_sql}) FROM STDIN') as copy:
            for row in df[cols].itertuples(index=False, name=None):
                copy.write_row(tuple(_fmt_copy_val(v, is_i) for v, is_i in zip(row, int_flags)))

        if update:
            upd_parts = [f'"{c}" = EXCLUDED."{c}"' for c in cols if c not in conflict_cols]
            for ts_col in ("fetched_at", "calculated_at", "detected_at"):
                if ts_col in table.columns and ts_col not in cols and ts_col not in conflict_cols:
                    upd_parts.append(f'"{ts_col}" = now()')
            if upd_parts:
                action = f"DO UPDATE SET {', '.join(upd_parts)}"
            else:
                action = "DO NOTHING"
        else:
            action = "DO NOTHING"

        cur.execute(
            f'INSERT INTO "{table.name}" ({col_sql}) '
            f'SELECT {col_sql} FROM "{tmp}" '
            f'ON CONFLICT ({conflict_sql}) {action}'
        )
    return len(df)


def upsert(table: Table, df: pd.DataFrame, conflict_cols: list[str], update: bool = True,
           conn=None) -> int:
    """Insert rows; on conflict update all non-key columns (or do nothing). Returns rows sent."""
    if df.empty:
        return 0
    cols = [c.name for c in table.columns if c.name in df.columns]

    def _exec(c):
        if len(df) >= BULK_COPY_THRESHOLD and c.dialect.name == "postgresql":
            _bulk_copy_upsert(c, table, df, cols, conflict_cols, update)
            return
        int_flags = [
            isinstance(table.columns[c_name].type, (Integer, BigInteger, SmallInteger))
            for c_name in cols
        ]
        records = []
        for row in df[cols].itertuples(index=False, name=None):
            rec = {}
            for col, v, is_i in zip(cols, row, int_flags):
                if isinstance(v, (dict, list)):
                    rec[col] = v
                else:
                    cv = _clean(v)
                    if cv is not None and is_i and isinstance(cv, float):
                        if cv.is_integer():
                            cv = int(cv)
                        else:
                            raise ValueError(f"Non-integer float {cv!r} for integer column {col!r}")
                    rec[col] = cv
            records.append(rec)
        # Guard PostgreSQL's 65,535 wire-protocol bind-parameter limit on wide tables
        chunk_sz = max(1, min(CHUNK, 60_000 // max(1, len(cols))))
        for i in range(0, len(records), chunk_sz):
            stmt = insert(table).values(records[i:i + chunk_sz])
            if update:
                upd = {col: stmt.excluded[col] for col in cols if col not in conflict_cols}
                for ts_col in ("fetched_at", "calculated_at", "detected_at"):
                    if ts_col in table.columns and ts_col not in upd and ts_col not in conflict_cols:
                        upd[ts_col] = func.now()
                stmt = stmt.on_conflict_do_update(index_elements=conflict_cols, set_=upd) if upd \
                    else stmt.on_conflict_do_nothing(index_elements=conflict_cols)
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=conflict_cols)
            c.execute(stmt)

    if conn is not None:
        _exec(conn)
    else:
        with get_engine().begin() as c:
            _exec(c)
    return len(df)
