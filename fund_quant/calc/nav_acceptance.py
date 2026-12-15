"""Read-only NAV data checks shared by the M3–M5 acceptance scripts."""
from __future__ import annotations

from sqlalchemy import text

FROZEN_NAV = (38_961_474, "54895406.961828", "49710064.696508", "2026-12-03 11:27:05.668844+08")
FROZEN_ADJ = (38_961_474, 34_624_308, "49623666.465027")


def check_nav_inputs(connection, *, frozen_snapshot: bool = False) -> tuple[str, bool, str]:
    if frozen_snapshot:
        raw = tuple(connection.execute(text(
            "SELECT count(*), sum(unit_nav)::text, sum(accum_nav)::text, "
            "(max(fetched_at) AT TIME ZONE 'Asia/Shanghai')::text || '+08' FROM fund_nav"
        )).one())
        adj = tuple(connection.execute(text("""
            SELECT count(*), count(adj_nav), sum(adj_nav)::text
            FROM fund_nav_adj WHERE calc_version='v2'
        """)).one())
        return "M2 frozen NAV snapshot", raw == FROZEN_NAV and adj == FROZEN_ADJ, f"raw={raw}, v2={adj}"

    counts = connection.execute(text("""
        SELECT count(n.ts_code) AS raw_rows, count(a.ts_code) AS adjusted_rows,
               count(*) FILTER (WHERE n.ts_code IS NULL) AS no_raw,
               count(*) FILTER (WHERE a.ts_code IS NULL) AS no_adj,
               count(*) FILTER (WHERE n.adj_input_changed_at > a.calculated_at) AS stale_adj
        FROM fund_nav n
        FULL JOIN (SELECT ts_code, nav_date, calculated_at FROM fund_nav_adj WHERE calc_version='v2') a
            USING (ts_code, nav_date)
    """)).mappings().one()
    ok = counts["raw_rows"] > 0 and not any(counts[k] for k in ("no_raw", "no_adj", "stale_adj"))
    return "M2 NAV and v2 adjustment keys and input revisions", ok, str(dict(counts))
