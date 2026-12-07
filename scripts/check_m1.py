"""Sanity checks on milestone-1 tables."""
import pandas as pd
from sqlalchemy import text

from fund_quant.db import get_engine

eng = get_engine()
q = lambda s: pd.read_sql(text(s), eng)  # noqa: E731

print(q("select 'trade_calendar' t, count(*) n from trade_calendar union all "
        "select 'fund_company', count(*) from fund_company union all "
        "select 'fund', count(*) from fund union all "
        "select 'fetch_log', count(*) from fetch_log").to_string(index=False))
print()
print(q("select market, coalesce(status,'NULL') status, count(*) n from fund group by 1,2 order by 1,2").to_string(index=False))
print()
print(q("select fund_type, count(*) n from fund group by 1 order by 2 desc").to_string(index=False))
print()
print("NULL-status sample:")
print(q("select ts_code, name, fund_type, found_date, delist_date, due_date from fund "
        "where status is null order by found_date desc nulls last limit 10").to_string(index=False))
print()
print(q("select count(*) filter (where status is null and found_date is null) no_found, "
        "count(*) filter (where status is null and delist_date is not null) has_delist, "
        "min(found_date) filter (where status is null) min_found, "
        "max(found_date) filter (where status is null) max_found from fund").to_string(index=False))
print()
print(q("select count(*) filter (where found_date is null) no_found_date, "
        "count(*) filter (where management is null) no_mgmt, "
        "count(*) filter (where benchmark is null) no_benchmark, "
        "count(*) filter (where m_fee is null) no_mfee from fund").to_string(index=False))
print()
print(q("select ok, count(*) n, sum(rows) rows from fetch_log group by 1").to_string(index=False))
