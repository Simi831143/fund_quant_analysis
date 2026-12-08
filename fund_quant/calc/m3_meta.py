"""Deterministic Milestone 3 metadata, PIT estimation, SCD2, share-class & lineage helpers.

Strictly Stage 1 deterministic rules (no heuristics/guessing — ambiguous cases stay NULL):
- `estimate_ann_date`: statutory latest disclosure deadline (HANDOFF §7 M3)
- `parse_quarter_label` / `parse_fee_rate` / `parse_fee_condition`: structured parsing of AkShare text
- `compute_main_codes`: deterministic A/C/E share-class linkage (HANDOFF §6.5)
- `compute_person_keys`: inferred `name@first_company` manager identity (HANDOFF §6.4)
- `sync_fund_history_scd2`: SCD2 history tracking for `fund` master fields (HANDOFF §7 M3)
- `build_fund_code_lineage`: orphan (`!1`, `.OF`↔`.SZ/.SH`) & code-reuse lineage table
"""
from __future__ import annotations

import logging
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal, Sequence

import pandas as pd
from sqlalchemy import select, text

from ..collect.upsert import upsert
from ..db import get_engine
from ..models import DataQualityIssue, Fund, FundCodeLineage, FundHistory, FundManager, TradeCalendar

log = logging.getLogger(__name__)

# Tracked fields for SCD2 `fund_history` (HANDOFF §7 M3)
SCD2_TRACKED_COLS: tuple[str, ...] = (
    "name",
    "management",
    "custodian",
    "fund_type",
    "invest_type",
    "type",
    "market",
    "status",
    "found_date",
    "delist_date",
    "m_fee",
    "c_fee",
    "benchmark",
)

# Priority order when picking canonical `main_code` within a deterministic share-class group
_SHARE_CLASS_RANK: dict[str, int] = {
    "": 0,     # unsuffixed base share
    "A": 1,
    "前端": 2,
    "人民币": 3,
    "B": 4,
    "C": 5,
    "D": 6,
    "E": 7,
    "F": 8,
    "G": 9,
    "H": 10,
    "I": 11,
    "J": 12,
    "K": 13,
    "L": 14,
    "M": 15,
    "N": 16,
    "O": 17,
    "P": 18,
    "R": 19,
    "S": 20,
    "T": 21,
    "U": 22,
    "V": 23,
    "W": 24,
    "X": 25,
    "Y": 26,
    "Z": 27,
    "后端": 30,
    "USD": 40,
    "美元": 41,
    "美元现汇": 42,
    "美元现钞": 43,
    "HKD": 44,
    "港元": 45,
}

# Explicit hyphen/paren share-class suffix: e.g. "-A", "-C", "-E", "-A-USD", "-美元现汇", "（A类）"
_HYPHEN_CLASS_RE = re.compile(
    r"-(?:([A-Z])(?:-(USD|HKD|EUR|RMB|CNY|美元现汇|美元现钞|美元|港元|人民币))?|"
    r"(USD|HKD|EUR|美元现汇|美元现钞|美元|港元|人民币|前端|后端|A类|B类|C类|D类|E类|F类|H类|I类|R类|Y类))$"
)
_PAREN_CLASS_RE = re.compile(r"[（(]([A-Z])类?[)）]$")
# Direct trailing single-letter class after CJK char or closing paren (never after Latin/digit like ETF/A50/300)
_DIRECT_CLASS_RE = re.compile(r"(?<=[\u4e00-\u9fff)）])([ACDEFHIY])类?$")
# Currency/front-back suffix in parens e.g. "(人民币)", "(美元现汇)", "(后端)"
_PAREN_CURR_RE = re.compile(r"[（(](人民币|美元现汇|美元现钞|美元|港元|USD|HKD|前端|后端)[)）]$")

_QUARTER_RE = re.compile(r"(\d{4})年\s*([1-4])\s*季度")
_QUARTER_END_MMDD = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}


def load_sse_open_dates(engine=None) -> list[date]:
    """Load sorted SSE open trading dates from `trade_calendar`."""
    eng = engine or get_engine()
    with eng.connect() as c:
        return [
            r[0] for r in c.execute(
                select(TradeCalendar.cal_date)
                .where(TradeCalendar.exchange == "SSE", TradeCalendar.is_open.is_(True))
                .order_by(TradeCalendar.cal_date)
            )
        ]


def add_workdays(start: date, n: int, sse_open_dates: Sequence[date] | None = None) -> date:
    """Return the n-th workday strictly after `start` (using SSE open calendar, Mon-Fri fallback)."""
    if n <= 0:
        return start
    if sse_open_dates:
        idx = bisect_right(sse_open_dates, start)
        target = idx + n - 1
        if target < len(sse_open_dates):
            return sse_open_dates[target]
        # Partial calendar coverage near end of table: finish with Mon-Fri weekdays
        cur = sse_open_dates[-1] if idx < len(sse_open_dates) else start
        rem = n - max(0, len(sse_open_dates) - idx)
    else:
        cur = start
        rem = n
    while rem > 0:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            rem -= 1
    return cur


def estimate_ann_date(
    end_date: date | None,
    sse_open_dates: Sequence[date] | None = None,
    report_type: Literal["auto", "quarter", "semi_annual", "annual"] = "auto",
    *,
    non_quarter_workdays: int | None = None,
) -> date | None:
    """Estimate statutory latest disclosure date per CSRC rules / HANDOFF §7 M3.

    - `quarter` (季报): 15 workdays after quarter-end.
    - `semi_annual` (半年报, 06-30): 2 calendar months after 06-30 -> YYYY-08-31.
    - `annual` (年报, 12-31): 3 calendar months after 12-31 -> (YYYY+1)-03-31.
    - `auto`: conservative (no look-ahead bias) — Q1/Q3 -> 15 workdays; 06-30 -> 08-31;
      12-31 -> next-year 03-31; non-quarter-end dates (e.g. ETF 上市交易公告书 snapshots)
      return `add_workdays(end_date, non_quarter_workdays)` when given, else None.
    """
    if end_date is None:
        return None
    md = (end_date.month, end_date.day)
    if report_type == "quarter":
        return add_workdays(end_date, 15, sse_open_dates)
    if report_type == "semi_annual":
        return date(end_date.year, 8, 31) if md == (6, 30) else end_date + timedelta(days=62)
    if report_type == "annual":
        return date(end_date.year + 1, 3, 31) if md == (12, 31) else end_date + timedelta(days=90)
    # auto mode: only estimate for standard quarter-end dates unless non_quarter_workdays is set
    if md in ((3, 31), (9, 30)):
        return add_workdays(end_date, 15, sse_open_dates)
    if md == (6, 30):
        return date(end_date.year, 8, 31)
    if md == (12, 31):
        return date(end_date.year + 1, 3, 31)
    if non_quarter_workdays is not None:
        return add_workdays(end_date, non_quarter_workdays, sse_open_dates)
    return None


def parse_quarter_label(label: str | None) -> tuple[date | None, int | None]:
    """Parse AkShare label like '2025年4季度债券投资明细' -> (date(2025, 12, 31), 4)."""
    if not label:
        return None, None
    m = _QUARTER_RE.search(str(label))
    if not m:
        return None, None
    y, q = int(m.group(1)), int(m.group(2))
    mm, dd = _QUARTER_END_MMDD[q]
    return date(y, mm, dd), q


def to_decimal(val) -> Decimal | None:
    """Safely coerce numeric/string values to Decimal; return None for blank/NaN/placeholder."""
    if val is None:
        return None
    if isinstance(val, Decimal):
        return None if (val.is_nan() or val.is_infinite()) else val
    s = str(val).strip()
    if not s or s in ("--", "---", "nan", "NaN", "None", "null", "N/A", "-"):
        return None
    s = s.replace(",", "")
    try:
        d = Decimal(s)
        return None if (d.is_nan() or d.is_infinite()) else d
    except InvalidOperation:
        return None


_SCALAR_PCT_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?)\s*%(?:\s*[（(][^）)]{1,16}[)）])?\s*$"
)
_SCALAR_FIXED_RE = re.compile(
    r"^\s*(?:每笔\s*)?([\d,]+(?:\.\d+)?)\s*元(?:\s*/\s*笔)?(?:\s*[（(][^）)]{1,16}[)）])?\s*$"
)
_PLACEHOLDER_RATE_RE = re.compile(r"^\s*(?:-{1,4}|—+|无|暂无|nan|None)(?:\s*[（(][^）)]{1,16}[)）])?\s*$", re.I)


def is_placeholder_fee_text(raw: str | None) -> bool:
    if raw is None:
        return True
    s = str(raw).replace("\xa0", " ").strip()
    return (not s) or bool(_PLACEHOLDER_RATE_RE.match(s))


def parse_fee_rate(raw: str | None) -> tuple[Decimal | None, Decimal | None]:
    """Strictly parse scalar fee text into `(rate_pct, fixed_fee_yuan)`.

    Multi-sentence floating / tiered / REIT EBITDA incentive prose paragraphs return `(None, None)`
    (preserving `raw_rate` on the row) so formulas like 'EBITDA*120%' are NEVER misread as a 120%
    fixed annual management fee.

    Examples:
        '1.20%（每年）'    -> (Decimal('1.20'), None)
        '每笔1000元'      -> (None, Decimal('1000'))
        '1.50% | 0.15%'   -> (Decimal('1.50'), None)  (takes official standard rate before '|')
        '免费'            -> (Decimal('0'), None)
        '---' / prose     -> (None, None)
    """
    if raw is None:
        return None, None
    s = str(raw).replace("\xa0", " ").strip()
    if not s or _PLACEHOLDER_RATE_RE.match(s):
        return None, None
    # Eastmoney sometimes shows "原费率 | 折扣费率" — inspect the standard rate before '|'
    head = s.split("|", 1)[0].strip()
    if head in ("免费", "免申购费", "免赎回费", "免认购费"):
        return Decimal("0"), None
    if len(head) > 32:
        return None, None
    m_pct = _SCALAR_PCT_RE.match(head)
    if m_pct:
        return to_decimal(m_pct.group(1)), None
    m_fix = _SCALAR_FIXED_RE.match(head)
    if m_fix:
        return None, to_decimal(m_fix.group(1))
    return None, None


_NUM_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(亿元|万元|元|年|个月|月|天|日)")


def _normalize_cond_value(num: Decimal, unit: str) -> tuple[Decimal, str]:
    if unit == "亿元":
        return num * Decimal("10000"), "万元"
    if unit == "万元":
        return num, "万元"
    if unit == "元":
        return num / Decimal("10000"), "万元"
    if unit == "年":
        return num, "年"
    if unit in ("个月", "月"):
        return num, "月"
    return num, "天"


_TIME_UNIT_DAYS: dict[str, Decimal] = {
    "天": Decimal("1"),
    "月": Decimal("30"),
    "年": Decimal("365"),
}


def _unify_cond_pair(
    cmin: Decimal | None,
    u_min: str | None,
    cmax: Decimal | None,
    u_max: str | None,
) -> tuple[Decimal | None, Decimal | None, str | None]:
    """Unify mixed time units (e.g. 天/月/年 -> 天: 1月=30天, 1年=365天) so cond_min < cond_max."""
    if u_min is None and u_max is None:
        return cmin, cmax, None
    if u_min == u_max or u_max is None:
        return cmin, cmax, u_min
    if u_min is None:
        return cmin, cmax, u_max
    if u_min in _TIME_UNIT_DAYS and u_max in _TIME_UNIT_DAYS:
        v_min = cmin * _TIME_UNIT_DAYS[u_min] if cmin is not None else None
        v_max = cmax * _TIME_UNIT_DAYS[u_max] if cmax is not None else None
        return v_min, v_max, "天"
    return cmin, cmax, f"{u_min}/{u_max}"


def parse_fee_condition(raw: str | None) -> tuple[Decimal | None, Decimal | None, str | None]:
    """Parse AkShare fee tier text into `(cond_min, cond_max, cond_unit)`.

    Mixed holding-period units (e.g. '大于等于7天，小于1年') are normalized to `'天'`
    (1 月 = 30 天, 1 年 = 365 天) while `cond_raw` retains the exact source text.
    """
    if raw is None:
        return None, None, None
    s = str(raw).replace("\xa0", " ").strip()
    if not s or s in ("--", "---", "nan", "None"):
        return None, None, None

    # Split range clauses like "100万元≤M<500万元" or "7天≤N<1年"
    m_between = re.search(
        r"(\d+(?:\.\d+)?)\s*(亿元|万元|元|年|个月|月|天|日)\s*[≤<=]+\s*[A-Za-z份金期天年]+\s*[<≤<=]+\s*"
        r"(\d+(?:\.\d+)?)\s*(亿元|万元|元|年|个月|月|天|日)",
        s,
    )
    if m_between:
        v1, u1 = _normalize_cond_value(Decimal(m_between.group(1)), m_between.group(2))
        v2, u2 = _normalize_cond_value(Decimal(m_between.group(3)), m_between.group(4))
        return _unify_cond_pair(v1, u1, v2, u2)

    cmin: Decimal | None = None
    u_min: str | None = None
    cmax: Decimal | None = None
    u_max: str | None = None
    for part in re.split(r"[，,;；且]", s):
        part = part.strip()
        if not part:
            continue
        m_nu = _NUM_UNIT_RE.search(part)
        if not m_nu:
            continue
        val, u = _normalize_cond_value(Decimal(m_nu.group(1)), m_nu.group(2))
        if any(tok in part for tok in ("大于等于", "大于", "≥", ">=", ">", "以上", "满")):
            cmin, u_min = val, u
        elif any(tok in part for tok in ("小于等于", "小于", "≤", "<=", "<", "以下", "以内", "不满")):
            cmax, u_max = val, u
    return _unify_cond_pair(cmin, u_min, cmax, u_max)


def strip_share_suffix(name: str | None) -> tuple[str | None, str]:
    """Deterministically split fund name into `(base_name, share_class_tag)`.

    Never strips product-identity tokens like ETF/LOF/FOF/QDII/REIT/A50/300.
    """
    if not name or not str(name).strip():
        return None, ""
    s = str(name).strip()
    tags: list[str] = []

    # 1. Explicit hyphen suffix (Tushare convention: e.g. '华夏成长混合-A', 'xxx-A-USD', 'xxx-C')
    m = _HYPHEN_CLASS_RE.search(s)
    if m:
        s = s[:m.start()].strip()
        if m.group(1):
            tags.append(m.group(1))
            if m.group(2):
                tags.append(m.group(2))
        elif m.group(3):
            tags.append(m.group(3).rstrip("类"))

    # 2. Trailing currency/front-back tag in parens e.g. '(美元现汇)'
    m_c = _PAREN_CURR_RE.search(s)
    if m_c:
        s = s[:m_c.start()].strip()
        tags.append(m_c.group(1))

    # 3. Trailing parenthesized letter class e.g. '(A)' / '（C类）'
    m_p = _PAREN_CLASS_RE.search(s)
    if m_p:
        s = s[:m_p.start()].strip()
        tags.append(m_p.group(1))

    # 4. Direct trailing class letter immediately after CJK/paren e.g. '华夏成长混合A' (only if no letter tag yet)
    if not any(len(t) == 1 and t.isalpha() for t in tags):
        m_d = _DIRECT_CLASS_RE.search(s)
        if m_d:
            # Exclude structured sub-shares like 稳健A/进取B? Note B isn't in _DIRECT_CLASS_RE
            s = s[:m_d.start()].strip()
            tags.append(m_d.group(1))

    tag = "-".join(tags)
    return (s if s else None), tag


def _class_sort_key(tag: str, found_date: date | None, ts_code: str) -> tuple:
    primary = tag.split("-")[0] if tag else ""
    extra = 1 if "-" in tag else 0
    if tag in _SHARE_CLASS_RANK:
        rk = _SHARE_CLASS_RANK[tag]
    else:
        rk = _SHARE_CLASS_RANK.get(primary, 50)
    # Prefer non-USD/HKD over foreign-currency classes; prefer earlier found_date; prefer .OF over others only as tie-break
    is_fx = 1 if any(k in tag for k in ("USD", "HKD", "美元", "港元", "EUR")) else 0
    fd = found_date or date(9999, 12, 31)
    return (is_fx, rk, extra, fd, ts_code)


def assign_main_codes_df(funds_df: pd.DataFrame) -> pd.DataFrame:
    """Pure deterministic computation of `(ts_code, main_code, main_code_rule)` (HANDOFF §6.5).

    Rules (strictly deterministic, no guessing):
    1. If `name` or `management` is blank/NULL -> `main_code = NULL`, `main_code_rule = NULL`.
    2. Strip explicit share-class suffix via `strip_share_suffix(name)` -> `(base_name, tag)`.
    3. Group by `(management, base_name, fund_type)`:
       - Note: multi-share classes of the same fund (e.g. C/E/I added years after A) share identical
         `(management, base_name, fund_type)` even though their share `found_date` can differ!
       - Safety guard against two distinct funds colliding: require either
         (a) all members share the exact same `found_date` (rule `mgmt_base_same_found`), OR
         (b) members have distinct non-empty `tag` values (or at most one unsuffixed base share)
             — e.g. `{A, C, E}` added later (rule `mgmt_base_distinct_tags`), OR
         (c) same 6-digit code prefix with `.OF` + `.SH`/`.SZ` (rule `same_prefix_cross_market`).
       - If multiple members share the SAME `tag` with DIFFERENT `found_date` and DIFFERENT 6-digit prefix
         (ambiguous collision — could be two different funds or restarted product), do NOT guess:
         leave `main_code = NULL` (`rule = None`)!
    4. Within each valid group, pick canonical `main_code` by `_class_sort_key`
       (unsuffixed / A -> B -> C -> E -> ... -> foreign currency -> earliest `found_date` -> smallest `ts_code`).
    5. Standalone valid funds (group size 1): `main_code = ts_code`, `main_code_rule = 'singleton_self'`.
    """
    rows = funds_df.to_dict("records")
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    out: dict[str, tuple[str | None, str | None]] = {}

    for r in rows:
        tc = r["ts_code"]
        nm = r.get("name")
        mgmt = r.get("management")
        ft = r.get("fund_type")
        if not nm or not mgmt or pd.isna(nm) or pd.isna(mgmt):
            out[tc] = (None, None)
            continue
        base, tag = strip_share_suffix(str(nm))
        if not base:
            out[tc] = (None, None)
            continue
        ft_key = "" if (ft is None or pd.isna(ft)) else str(ft).strip()
        groups[(str(mgmt).strip(), base, ft_key)].append({
            "ts_code": tc,
            "prefix": tc.split(".")[0],
            "tag": tag,
            "found_date": None if pd.isna(r.get("found_date")) else r.get("found_date"),
        })

    for _gkey, members in groups.items():
        if len(members) == 1:
            tc = members[0]["ts_code"]
            out[tc] = (tc, "singleton_self")
            continue

        f_dates = {m["found_date"] for m in members if m["found_date"] is not None}
        prefixes = {m["prefix"] for m in members}
        tags = [m["tag"] for m in members]
        same_found = len(f_dates) == 1 and all(m["found_date"] is not None for m in members)
        distinct_tags = len(tags) == len(set(tags))
        same_prefix = len(prefixes) == 1

        # Also handle cross-market duplicate of the exact same share tag (same 6-digit prefix, e.g. 161725.OF & .SZ)
        tag_prefixes: dict[str, set[str]] = defaultdict(set)
        for m in members:
            tag_prefixes[m["tag"]].add(m["prefix"])
        distinct_tags_modulo_prefix = all(len(ps) == 1 for ps in tag_prefixes.values())

        if same_prefix:
            rule = "same_prefix_cross_market"
        elif same_found and distinct_tags_modulo_prefix:
            rule = "mgmt_base_same_found"
        elif distinct_tags:
            rule = "mgmt_base_distinct_tags"
        elif distinct_tags_modulo_prefix:
            rule = "mgmt_base_distinct_tags_xmarket"
        else:
            # Ambiguous collision (same tag across different 6-digit codes & different/missing found_dates) -> NULL
            for m in members:
                out[m["ts_code"]] = (None, None)
            continue

        canon = min(members, key=lambda m: _class_sort_key(m["tag"], m["found_date"], m["ts_code"]))
        mc = canon["ts_code"]
        for m in members:
            out[m["ts_code"]] = (mc, rule)

    return pd.DataFrame([
        {"ts_code": tc, "main_code": mc, "main_code_rule": rl}
        for tc, (mc, rl) in sorted(out.items())
    ])


def compute_main_codes(engine=None) -> dict:
    """Compute and persist `fund.main_code` and `fund.main_code_rule` across all funds."""
    eng = engine or get_engine()
    with eng.connect() as c:
        fdf = pd.read_sql(
            select(Fund.ts_code, Fund.name, Fund.management, Fund.fund_type, Fund.found_date),
            c,
        )
    res_df = assign_main_codes_df(fdf)
    with eng.begin() as c:
        # Update only main_code & main_code_rule (never touch raw Tushare columns or fetched_at)
        c.execute(text("CREATE TEMP TABLE _tmp_mc (ts_code varchar(16) PRIMARY KEY, main_code varchar(16), main_code_rule varchar(64)) ON COMMIT DROP"))
        raw_conn = c.connection.driver_connection
        with raw_conn.cursor() as cur:
            with cur.copy("COPY _tmp_mc (ts_code, main_code, main_code_rule) FROM STDIN") as cp:
                for r in res_df.itertuples(index=False, name=None):
                    cp.write_row((r[0], None if pd.isna(r[1]) else r[1], None if pd.isna(r[2]) else r[2]))
        c.execute(text("""
            UPDATE fund f
            SET main_code = t.main_code, main_code_rule = t.main_code_rule
            FROM _tmp_mc t
            WHERE f.ts_code = t.ts_code
        """))
    by_rule = res_df["main_code_rule"].fillna("NULL").value_counts().to_dict()
    distinct_groups = int(res_df["main_code"].dropna().nunique())
    multi_share_groups = int((res_df["main_code"].dropna().value_counts() > 1).sum())
    stats = {
        "total_funds": len(res_df),
        "assigned": int(res_df["main_code"].notna().sum()),
        "unresolved_null": int(res_df["main_code"].isna().sum()),
        "distinct_main_codes": distinct_groups,
        "multi_share_groups": multi_share_groups,
        "by_rule": by_rule,
    }
    log.info("compute_main_codes done: %s", stats)
    return stats


def assign_person_keys_df(mgr_df: pd.DataFrame, fund_mgmt_map: dict[str, str | None]) -> pd.DataFrame:
    """Pure deterministic computation of inferred `person_key = name@first_company` (HANDOFF §6.4).

    Since neither Tushare `fund_manager` nor AkShare `fund_manager_em` provides a unique manager ID,
    we compute earliest fund company (`management`) per `(name, gender, birth_year)` cohort — always
    retaining `gender` even when `birth_year` is NULL (93.4% of rows) so male and female homonyms
    are NEVER merged! If two distinct `(gender, birth_year)` cohorts of the same `name` happen to
    share the exact same `first_company`, we deterministically disambiguate with `(gender)` or
    `(gender,birth_year)` (e.g. `张伟(M)@华夏基金`, `张伟(F)@华夏基金`).
    """
    rows = mgr_df.to_dict("records")
    # Track earliest company per (name, gender, birth_year), per (name, gender), and per (name,)
    cohort_earliest: dict[tuple[str, str, str], tuple[date, str, str]] = {}
    gender_earliest: dict[tuple[str, str], tuple[date, str, str]] = {}
    name_earliest: dict[str, tuple[date, str, str]] = {}

    def _clean_str(v) -> str:
        if v is None:
            return ""
        try:
            if pd.isna(v):
                return ""
        except (TypeError, ValueError):
            pass
        return str(v).strip()

    parsed: list[tuple[int, str, str, str]] = []
    for r in rows:
        rid = r["id"]
        nm_s = _clean_str(r.get("name"))
        gd_s = _clean_str(r.get("gender"))
        by_s = _clean_str(r.get("birth_year"))
        parsed.append((rid, nm_s, gd_s, by_s))
        if not nm_s:
            continue
        mgmt_s = _clean_str(fund_mgmt_map.get(r["ts_code"]))
        if not mgmt_s:
            continue
        bd = r.get("begin_date")
        bd_key = bd if (bd is not None and not pd.isna(bd)) else date(9999, 12, 31)
        cand = (bd_key, mgmt_s, r["ts_code"])
        ck = (nm_s, gd_s, by_s)
        if ck not in cohort_earliest or cand < cohort_earliest[ck]:
            cohort_earliest[ck] = cand
        if gd_s:
            gk = (nm_s, gd_s)
            if gk not in gender_earliest or cand < gender_earliest[gk]:
                gender_earliest[gk] = cand
        if nm_s not in name_earliest or cand < name_earliest[nm_s]:
            name_earliest[nm_s] = cand

    # Detect (name, first_co) collisions across distinct non-empty genders or birth_years
    genders_by_base: dict[tuple[str, str], set[str]] = defaultdict(set)
    by_by_base_gd: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for _rid, nm_s, gd_s, by_s in parsed:
        if not nm_s:
            continue
        info = (
            cohort_earliest.get((nm_s, gd_s, by_s))
            or (gender_earliest.get((nm_s, gd_s)) if gd_s else None)
            or name_earliest.get(nm_s)
        )
        if info is None:
            continue
        first_co = info[1]
        if gd_s:
            genders_by_base[(nm_s, first_co)].add(gd_s)
        if by_s:
            by_by_base_gd[(nm_s, first_co, gd_s)].add(by_s)

    out = []
    for rid, nm_s, gd_s, by_s in parsed:
        if not nm_s:
            out.append({"id": rid, "person_key": None, "person_key_inferred": True})
            continue
        info = (
            cohort_earliest.get((nm_s, gd_s, by_s))
            or (gender_earliest.get((nm_s, gd_s)) if gd_s else None)
            or name_earliest.get(nm_s)
        )
        if info is None:
            out.append({"id": rid, "person_key": None, "person_key_inferred": True})
            continue
        first_co = info[1]
        need_gd = len(genders_by_base[(nm_s, first_co)]) > 1 and bool(gd_s)
        need_by = len(by_by_base_gd[(nm_s, first_co, gd_s)]) > 1 and bool(by_s)
        if need_gd and need_by:
            pk = f"{nm_s}({gd_s},{by_s})@{first_co}"
        elif need_gd:
            pk = f"{nm_s}({gd_s})@{first_co}"
        elif need_by:
            pk = f"{nm_s}({by_s})@{first_co}"
        else:
            pk = f"{nm_s}@{first_co}"
        if len(pk) > 192:
            pk = pk[:192]
        out.append({"id": rid, "person_key": pk, "person_key_inferred": True})
    return pd.DataFrame(out)


def compute_person_keys(engine=None) -> dict:
    """Populate `fund_manager.person_key` and `person_key_inferred = true` for all rows."""
    eng = engine or get_engine()
    with eng.connect() as c:
        f_map = dict(c.execute(select(Fund.ts_code, Fund.management)).fetchall())
        mdf = pd.read_sql(
            select(FundManager.id, FundManager.ts_code, FundManager.name,
                   FundManager.gender, FundManager.birth_year, FundManager.begin_date),
            c,
        )
    res_df = assign_person_keys_df(mdf, f_map)
    with eng.begin() as c:
        c.execute(text(
            "CREATE TEMP TABLE _tmp_pk (id bigint PRIMARY KEY, person_key varchar(192), person_key_inferred boolean) ON COMMIT DROP"
        ))
        raw_conn = c.connection.driver_connection
        with raw_conn.cursor() as cur:
            with cur.copy("COPY _tmp_pk (id, person_key, person_key_inferred) FROM STDIN") as cp:
                for r in res_df.itertuples(index=False, name=None):
                    cp.write_row((int(r[0]), None if pd.isna(r[1]) else r[1], bool(r[2])))
        c.execute(text("""
            UPDATE fund_manager m
            SET person_key = t.person_key, person_key_inferred = t.person_key_inferred
            FROM _tmp_pk t
            WHERE m.id = t.id
        """))
    stats = {
        "total_rows": len(res_df),
        "assigned_rows": int(res_df["person_key"].notna().sum()),
        "null_rows": int(res_df["person_key"].isna().sum()),
        "distinct_names": int(mdf["name"].dropna().nunique()),
        "distinct_person_keys": int(res_df["person_key"].dropna().nunique()),
    }
    log.info("compute_person_keys done: %s", stats)
    return stats


def _norm_scd2_val(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, Decimal):
        return v.normalize() if v != 0 else Decimal("0")
    if isinstance(v, float):
        d = to_decimal(v)
        return (d.normalize() if d != 0 else Decimal("0")) if d is not None else None
    if isinstance(v, str):
        s = v.strip()
        return s if s else None
    return v


def sync_fund_history_scd2(
    incoming_df: pd.DataFrame | None = None,
    *,
    engine=None,
    observed_at: datetime | None = None,
    source: str = "tushare",
) -> dict:
    """Update SCD2 `fund_history` against current `incoming_df` (or `fund` table if None).

    - New `ts_code` (not yet in `fund_history`): inserts active row (`valid_from = observed_at`
      or row's `fetched_at`, `valid_to = NULL`, `is_current = True`, `change_fields = 'initial'`).
    - Existing `ts_code` where >= 1 tracked field changed: closes old row (`valid_to = ts`,
      `is_current = False`) and inserts new active row (`valid_from = ts`, `valid_to = NULL`,
      `is_current = True`, `change_fields = comma-separated changed cols`).
    - Unchanged `ts_code`: no write (100% idempotent on repeated calls!).
    """
    eng = engine or get_engine()
    ts_now = observed_at or datetime.now(timezone.utc)

    with eng.begin() as c:
        if incoming_df is None:
            inc = pd.read_sql(
                text(f"SELECT ts_code, {', '.join(SCD2_TRACKED_COLS)}, source, fetched_at FROM fund ORDER BY ts_code"),
                c,
            )
        else:
            inc = incoming_df.copy()

        cur_rows = c.execute(text(
            f"SELECT id, ts_code, {', '.join(SCD2_TRACKED_COLS)}, valid_from "
            f"FROM fund_history WHERE is_current = true"
        )).mappings().all()
        cur_map = {r["ts_code"]: dict(r) for r in cur_rows}

        to_close: list[tuple[int, datetime]] = []
        to_insert: list[dict] = []
        unchanged = 0

        for rec in inc.to_dict("records"):
            tc = rec["ts_code"]
            if not tc or pd.isna(tc):
                continue
            row_src = rec.get("source")
            if not row_src or pd.isna(row_src):
                row_src = source
            row_vf = ts_now
            if incoming_df is None and rec.get("fetched_at") is not None and not pd.isna(rec.get("fetched_at")):
                fa = rec["fetched_at"]
                row_vf = fa.to_pydatetime() if hasattr(fa, "to_pydatetime") else fa
                if row_vf.tzinfo is None:
                    row_vf = row_vf.replace(tzinfo=timezone.utc)

            old = cur_map.get(tc)
            if old is None:
                entry = {
                    "ts_code": tc,
                    "valid_from": row_vf,
                    "valid_to": None,
                    "is_current": True,
                    "change_fields": "initial",
                    "source": str(row_src),
                }
                for col in SCD2_TRACKED_COLS:
                    entry[col] = None if (col not in rec or pd.isna(rec[col])) else rec[col]
                to_insert.append(entry)
                continue

            changed = []
            for col in SCD2_TRACKED_COLS:
                if col not in rec:
                    continue
                if _norm_scd2_val(old[col]) != _norm_scd2_val(rec[col]):
                    changed.append(col)
            if not changed:
                unchanged += 1
                continue

            new_vf = ts_now
            old_vf = old["valid_from"]
            if isinstance(old_vf, str):
                old_vf = datetime.fromisoformat(old_vf)
            if new_vf <= old_vf:
                new_vf = old_vf + timedelta(microseconds=1)
            to_close.append((int(old["id"]), new_vf))
            entry = {
                "ts_code": tc,
                "valid_from": new_vf,
                "valid_to": None,
                "is_current": True,
                "change_fields": ",".join(changed),
                "source": str(row_src),
            }
            for col in SCD2_TRACKED_COLS:
                v = rec.get(col) if col in rec else old[col]
                entry[col] = None if pd.isna(v) else v
            to_insert.append(entry)

        if to_close:
            for i in range(0, len(to_close), 2000):
                batch = to_close[i:i + 2000]
                c.execute(
                    text("UPDATE fund_history SET valid_to = :vt, is_current = false WHERE id = :id"),
                    [{"id": rid, "vt": vt} for rid, vt in batch],
                )
        if to_insert:
            ins_df = pd.DataFrame(to_insert)
            upsert(FundHistory.__table__, ins_df, ["ts_code", "valid_from"], update=False, conn=c)

    stats = {
        "input_rows": len(inc),
        "initial_inserted": len(to_insert) - len(to_close),
        "versions_changed": len(to_close),
        "unchanged": unchanged,
    }
    log.info("sync_fund_history_scd2 done: %s", stats)
    return stats


def build_fund_code_lineage(engine=None) -> dict:
    """Populate deterministic `fund_code_lineage` from M2 orphan NAV codes & code-reuse issues."""
    eng = engine or get_engine()
    with eng.connect() as c:
        fund_rows = c.execute(
            select(Fund.ts_code, Fund.name, Fund.found_date, Fund.delist_date, Fund.market)
        ).all()
        fund_by_code = {r[0]: r for r in fund_rows}
        fund_by_prefix: dict[str, list[str]] = defaultdict(list)
        for r in fund_rows:
            fund_by_prefix[r[0].split(".")[0]].append(r[0])

        orphan_codes = [
            r[0] for r in c.execute(text("""
                SELECT DISTINCT ts_code FROM data_quality_issue
                WHERE rule = 'nav_code_not_in_fund'
                ORDER BY ts_code
            """))
        ]
        reuse_rows = c.execute(text("""
            SELECT d.ts_code, d.date, d.detail, f.name
            FROM data_quality_issue d
            JOIN fund f ON f.ts_code = d.ts_code
            WHERE d.rule = 'pre_inception_nav'
              AND d.detail LIKE 'category=code_reuse_or_reset%'
            ORDER BY d.ts_code
        """)).fetchall()

    records: list[dict] = []
    for oc in orphan_codes:
        if "!" in oc:
            base_num, rest = oc.split("!", 1)
            suffix = "." + rest.split(".", 1)[1] if "." in rest else ""
            cands = fund_by_prefix.get(base_num, [])
            target = (base_num + suffix) if (base_num + suffix) in fund_by_code else (sorted(cands)[0] if cands else None)
            records.append({
                "old_code": oc,
                "new_code": target,
                "relation_type": "bang1_pre_transform",
                "effective_date": fund_by_code[target][2] if target and target in fund_by_code else None,
                "rule": "strip_bang_suffix_exact_prefix",
                "detail": f"Tushare pre-transformation code matched to fund table candidates={cands}",
            })
            continue

        pfx = oc.split(".")[0]
        suf = oc.split(".", 1)[1] if "." in oc else ""
        cands = sorted(fund_by_prefix.get(pfx, []))
        if cands:
            # Distinguish erroneous .SZ suffix (e.g. 501054.SZ when 501054.SH exists — 501xxx is SSE!)
            if suf == "SZ" and pfx.startswith(("50", "51", "52", "56", "58")) and f"{pfx}.SH" in cands:
                rel = "suffix_mismatch_src"
                target = f"{pfx}.SH"
                rule = "sse_prefix_5xx_wrong_sz_suffix"
            elif suf == "OF" and any(x.endswith((".SH", ".SZ")) for x in cands):
                rel = "suffix_migration"
                target = next(x for x in cands if x.endswith((".SH", ".SZ")))
                rule = "otc_of_to_exchange_sh_sz"
            else:
                rel = "suffix_migration"
                target = cands[0]
                rule = "same_6digit_prefix"
            records.append({
                "old_code": oc,
                "new_code": target,
                "relation_type": rel,
                "effective_date": fund_by_code[target][2] if target in fund_by_code else None,
                "rule": rule,
                "detail": f"Orphan NAV code shares prefix {pfx} with fund table codes={cands}",
            })
        else:
            records.append({
                "old_code": oc,
                "new_code": None,
                "relation_type": "unmapped_orphan_code",
                "effective_date": None,
                "rule": "no_prefix_match_in_fund",
                "detail": "Present in fund_nav (A1/daily fetch) with no matching prefix in Tushare fund_basic",
            })

    for tc, fd, det, nm in reuse_rows:
        pfx = tc.split(".")[0]
        sibs = [x for x in sorted(fund_by_prefix.get(pfx, [])) if x != tc]
        records.append({
            "old_code": sibs[0] if sibs else tc,
            "new_code": tc,
            "relation_type": "code_reuse_or_reset",
            "effective_date": fd,
            "rule": "q4_code_reuse_or_reset",
            "detail": f"name={nm}; {det or ''}",
        })

    if records:
        df = pd.DataFrame(records).drop_duplicates(["old_code", "new_code", "relation_type"], keep="last")
        upsert(FundCodeLineage.__table__, df, ["old_code", "new_code", "relation_type"])
    by_rel = pd.Series([r["relation_type"] for r in records]).value_counts().to_dict() if records else {}
    stats = {"total_records": len(records), "by_relation_type": by_rel}
    log.info("build_fund_code_lineage done: %s", stats)
    return stats
