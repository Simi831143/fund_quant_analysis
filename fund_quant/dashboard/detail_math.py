"""Pure offline deterministic transforms for single-fund investor detail views.

Zero database access and zero Streamlit imports so every formula is unit-testable offline.
Stage 1 strictly objective arithmetic only (zero subjective labels, zero smart-DCA timing).
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta
import math
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from ..calc.metrics_math import compute_drawdown_stats, window_target_start
from .transforms import _to_date_ordinal_array, _to_float, compute_money_7d_frame

DCA_DEFAULT_WINDOWS: tuple[str, ...] = (
    "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y", "inception",
)


def _as_date(val) -> date | None:
    if val is None:
        return None
    if isinstance(val, pd.Timestamp):
        return None if pd.isna(val) else val.date()
    if isinstance(val, date):
        return val
    try:
        s = str(val).strip()
        return date.fromisoformat(s[:10]) if len(s) >= 10 else None
    except ValueError:
        return None


def _add_months(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    y, m0 = divmod(total, 12)
    m = m0 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def build_nav_history_rows(
    nav_df: pd.DataFrame | None,
    *,
    divs_df: pd.DataFrame | None = None,
    splits_df: pd.DataFrame | None = None,
    money_df: pd.DataFrame | None = None,
    is_money: bool = False,
    is_adj_unreliable: bool = False,
) -> list[dict]:
    """Build reverse-chronological historical NAV (or money-market 7d-yield) records.

    - Non-money funds compute `daily_return_pct` from v2 `adj_nav` (falling back to `unit_nav`
      when `is_adj_unreliable=True` or `adj_nav` is missing) so ex-dividend/split days reflect
      true total return, and attach inline `div_cash` / `split_ratio` corporate action markers.
    - Money funds merge official `fund_money_yield` (priority) with `adj_nav_src`-derived 7d yield.
    """
    if is_money:
        by_date: dict[date, dict] = {}
        if nav_df is not None and not nav_df.empty and "adj_nav_src" in nav_df.columns:
            sub_m = nav_df.dropna(subset=["nav_date", "adj_nav_src"])
            if not sub_m.empty:
                derived = compute_money_7d_frame(sub_m["nav_date"].tolist(), sub_m["adj_nav_src"].tolist())
                for d_raw, y7 in zip(derived["nav_date"].tolist(), derived["y7d"].tolist()):
                    dt = _as_date(d_raw)
                    fv = _to_float(y7)
                    if dt is not None and fv is not None:
                        by_date[dt] = {
                            "date": dt.isoformat(),
                            "yield_7d_pct": round(fv * 100.0, 4),
                            "income_per_10k": None,
                            "source": "derived",
                        }
        if money_df is not None and not money_df.empty and "yield_date" in money_df.columns:
            for _, r in money_df.iterrows():
                dt = _as_date(r.get("yield_date"))
                y7 = _to_float(r.get("yield_7d_pct"))
                inc = _to_float(r.get("income_per_10k"))
                if dt is not None and y7 is not None:
                    by_date[dt] = {
                        "date": dt.isoformat(),
                        "yield_7d_pct": round(y7, 4),
                        "income_per_10k": round(inc, 4) if inc is not None else None,
                        "source": "official",
                    }
        return [by_date[d] for d in sorted(by_date.keys(), reverse=True)]

    if nav_df is None or nav_df.empty or "nav_date" not in nav_df.columns:
        return []

    work = nav_df.copy()
    work["_d"] = [_as_date(x) for x in work["nav_date"].tolist()]
    work = work.dropna(subset=["_d"]).sort_values("_d").drop_duplicates("_d", keep="last").reset_index(drop=True)
    if work.empty:
        return []

    div_map: dict[date, float] = {}
    if divs_df is not None and not divs_df.empty and "ex_date" in divs_df.columns:
        for _, r in divs_df.iterrows():
            dt = _as_date(r.get("ex_date"))
            dc = _to_float(r.get("div_cash"))
            if dt is not None and dc is not None and dc > 0:
                div_map[dt] = round(div_map.get(dt, 0.0) + dc, 4)

    split_map: dict[date, float] = {}
    if splits_df is not None and not splits_df.empty and "split_date" in splits_df.columns:
        for _, r in splits_df.iterrows():
            dt = _as_date(r.get("split_date"))
            sr = _to_float(r.get("split_ratio"))
            if dt is not None and sr is not None and sr > 0:
                split_map[dt] = round(sr, 4)

    dates = work["_d"].tolist()
    units = [_to_float(x) for x in work["unit_nav"].tolist()] if "unit_nav" in work.columns else [None] * len(work)
    accums = [_to_float(x) for x in work["accum_nav"].tolist()] if "accum_nav" in work.columns else [None] * len(work)
    adjs = [_to_float(x) for x in work["adj_nav"].tolist()] if "adj_nav" in work.columns else [None] * len(work)

    rows_asc: list[dict] = []
    for i, dt in enumerate(dates):
        u = units[i]
        ac = accums[i]
        aj = None if is_adj_unreliable else adjs[i]
        ret_pct: float | None = None
        ret_basis: str | None = None
        if i > 0:
            prev_aj = None if is_adj_unreliable else adjs[i - 1]
            prev_u = units[i - 1]
            if aj is not None and prev_aj is not None and aj > 0 and prev_aj > 0:
                ret_pct = round((aj / prev_aj - 1.0) * 100.0, 4)
                ret_basis = "adj"
            elif u is not None and prev_u is not None and u > 0 and prev_u > 0:
                ret_pct = round((u / prev_u - 1.0) * 100.0, 4)
                ret_basis = "unit"
        rows_asc.append({
            "date": dt.isoformat(),
            "unit_nav": round(u, 4) if u is not None else None,
            "accum_nav": round(ac, 4) if ac is not None else None,
            "adj_nav": round(aj, 6) if aj is not None else None,
            "daily_return_pct": ret_pct,
            "ret_basis": ret_basis,
            "div_cash": div_map.get(dt),
            "split_ratio": split_map.get(dt),
        })
    rows_asc.reverse()
    return rows_asc


def compute_ordinary_dca_returns(
    dates: Sequence[date],
    adj_navs: Sequence[float],
    as_of_date: date | None = None,
    *,
    windows: Sequence[str] = DCA_DEFAULT_WINDOWS,
) -> list[dict]:
    """Compute strictly deterministic ordinary fixed-amount DCA vs lump-sum returns across horizons.

    Uses fixed periodic equal-amount purchases (`weekly` for `1m`, `monthly` for `3m..inception`)
    on v2 adjusted NAV (`total_shares = sum(1 / nav_i)`, `dca_return = total_shares * nav_end / N - 1`).
    Zero smart-DCA timing or fee-assumption speculation.
    """
    if len(dates) < 2 or len(dates) != len(adj_navs):
        return []
    df = pd.DataFrame({
        "d": [_as_date(x) for x in dates],
        "v": pd.to_numeric(list(adj_navs), errors="coerce"),
    })
    df = df.dropna(subset=["d", "v"])
    df = df[df["v"] > 0]
    if as_of_date is not None:
        df = df[df["d"] <= as_of_date]
    df = df.sort_values("d").drop_duplicates("d", keep="last").reset_index(drop=True)
    if len(df) < 2:
        return []

    d_list: list[date] = df["d"].tolist()
    ords = _to_date_ordinal_array(d_list)
    vals = df["v"].to_numpy(dtype=np.float64)
    first_d, end_d = d_list[0], d_list[-1]
    end_ord = int(ords[-1])
    end_v = float(vals[-1])
    out: list[dict] = []

    for w in windows:
        cadence = "weekly" if w == "1m" else "monthly"
        if w == "inception":
            target_start = first_d
            is_complete = True
        else:
            target_start = window_target_start(end_d, w)
            if target_start is None:
                continue
            is_complete = first_d <= (target_start + timedelta(days=15))

        if not is_complete:
            out.append({
                "window": w, "cadence": cadence, "is_complete": False, "periods": 0,
                "dca_return": None, "lump_return": None, "diff_return": None,
                "start_date": None, "end_date": end_d.isoformat(),
            })
            continue

        t_ord = target_start.toordinal()
        le_idx = int(np.searchsorted(ords, t_ord, side="right")) - 1
        if le_idx >= 0 and (t_ord - int(ords[le_idx])) <= 15:
            anchor_idx = le_idx
        else:
            ge_idx = int(np.searchsorted(ords, t_ord, side="left"))
            anchor_idx = ge_idx if ge_idx < len(ords) else len(ords) - 1

        anchor_d = d_list[anchor_idx]
        anchor_v = float(vals[anchor_idx])
        lump_ret = (end_v / anchor_v - 1.0) if (anchor_idx < len(ords) - 1 and anchor_v > 0) else None

        buy_indices: list[int] = []
        seen_idx: set[int] = set()
        step = 0
        while True:
            sched_d = (anchor_d + timedelta(days=7 * step)) if cadence == "weekly" else _add_months(anchor_d, step)
            if sched_d >= end_d:
                break
            pos = int(np.searchsorted(ords, sched_d.toordinal(), side="left"))
            if pos >= len(ords) or int(ords[pos]) >= end_ord:
                break
            if pos not in seen_idx:
                seen_idx.add(pos)
                buy_indices.append(pos)
            step += 1
            if step > 1000:
                break

        n_periods = len(buy_indices)
        dca_ret: float | None = None
        if n_periods >= 2:
            total_shares = float(np.sum(1.0 / vals[buy_indices]))
            val = (total_shares * end_v) / n_periods - 1.0
            if math.isfinite(val):
                dca_ret = round(val, 6)
        lump_clean = round(lump_ret, 6) if (lump_ret is not None and math.isfinite(lump_ret)) else None
        diff_clean = round(dca_ret - lump_clean, 6) if (dca_ret is not None and lump_clean is not None) else None
        out.append({
            "window": w,
            "cadence": cadence,
            "is_complete": True,
            "periods": n_periods,
            "dca_return": dca_ret,
            "lump_return": lump_clean,
            "diff_return": diff_clean,
            "start_date": anchor_d.isoformat(),
            "end_date": end_d.isoformat(),
        })
    return out


def manager_stint_key(name: object, begin_date: object, end_date: object) -> tuple[str, str, str]:
    """Stable lookup key matching a manager stint across `managers` and `manager_timeline`."""
    bd = _as_date(begin_date)
    ed = _as_date(end_date)
    return (str(name or "").strip(), bd.isoformat() if bd else "", ed.isoformat() if ed else "")


def compute_manager_tenure_returns(
    mgr_df: pd.DataFrame | None,
    nav_df: pd.DataFrame | None,
    *,
    as_of_date: date,
    close_date: date | None = None,
    is_money: bool = False,
    is_adj_unreliable: bool = False,
    money_7d_df: pd.DataFrame | None = None,
) -> dict[tuple[str, str, str], dict]:
    """Compute exact per-stint return, annualized return (>=1y), and max drawdown on this fund."""
    if mgr_df is None or mgr_df.empty:
        return {}
    cap_date = min(as_of_date, close_date) if close_date is not None else as_of_date

    ords = np.empty(0, dtype=np.int64)
    vals = np.empty(0, dtype=np.float64)
    if (not is_money) and (not is_adj_unreliable) and nav_df is not None and not nav_df.empty and "adj_nav" in nav_df.columns:
        sub = nav_df[["nav_date", "adj_nav"]].copy()
        sub["nav_date"] = [_as_date(x) for x in sub["nav_date"].tolist()]
        sub["adj_nav"] = pd.to_numeric(sub["adj_nav"], errors="coerce")
        sub = sub.dropna(subset=["nav_date", "adj_nav"])
        sub = sub[sub["adj_nav"] > 0].sort_values("nav_date").drop_duplicates("nav_date", keep="last")
        if len(sub) >= 2:
            ords = _to_date_ordinal_array(sub["nav_date"].tolist())
            vals = sub["adj_nav"].to_numpy(dtype=np.float64)

    m_ords = np.empty(0, dtype=np.int64)
    m_vals = np.empty(0, dtype=np.float64)
    if is_money and money_7d_df is not None and not money_7d_df.empty and "nav_date" in money_7d_df.columns:
        msub = money_7d_df[["nav_date", "y7d"]].copy()
        msub["nav_date"] = [_as_date(x) for x in msub["nav_date"].tolist()]
        msub["y7d"] = pd.to_numeric(msub["y7d"], errors="coerce")
        msub = msub.dropna(subset=["nav_date", "y7d"]).sort_values("nav_date")
        if not msub.empty:
            m_ords = _to_date_ordinal_array(msub["nav_date"].tolist())
            m_vals = msub["y7d"].to_numpy(dtype=np.float64)

    result: dict[tuple[str, str, str], dict] = {}
    for _, r in mgr_df.iterrows():
        bd = _as_date(r.get("begin_date"))
        if bd is None:
            continue
        ed_raw = _as_date(r.get("end_date"))
        plot_end = ed_raw if ed_raw is not None else cap_date
        if plot_end < bd:
            plot_end = bd
        key = manager_stint_key(r.get("name"), bd, ed_raw)
        entry: dict[str, float | int | None] = {
            "tenure_days": (plot_end - bd).days,
            "tenure_return": None,
            "tenure_ann_return": None,
            "tenure_mdd": None,
            "tenure_y7d_mean": None,
        }
        if is_money and len(m_ords) > 0:
            i0 = int(np.searchsorted(m_ords, bd.toordinal(), side="left"))
            i1 = int(np.searchsorted(m_ords, plot_end.toordinal(), side="right"))
            if i1 > i0:
                mean_y = float(np.mean(m_vals[i0:i1]))
                if math.isfinite(mean_y):
                    entry["tenure_y7d_mean"] = round(mean_y, 6)
        elif (not is_money) and len(ords) >= 2:
            b_ord = bd.toordinal()
            p_ord = plot_end.toordinal()
            s_idx: int | None = None
            le = int(np.searchsorted(ords, b_ord, side="right")) - 1
            if le >= 0 and (b_ord - int(ords[le])) <= 15:
                s_idx = le
            else:
                ge = int(np.searchsorted(ords, b_ord, side="left"))
                if ge < len(ords) and (int(ords[ge]) - b_ord) <= 30:
                    s_idx = ge
            e_idx = int(np.searchsorted(ords, p_ord, side="right")) - 1
            if s_idx is not None and e_idx > s_idx:
                v0 = float(vals[s_idx])
                v1 = float(vals[e_idx])
                if v0 > 0 and v1 > 0:
                    ret = v1 / v0 - 1.0
                    cal_d = int(ords[e_idx] - ords[s_idx])
                    ann = (math.pow(v1 / v0, 365.0 / cal_d) - 1.0) if cal_d >= 365 else None
                    mdd, _, _, _, _ = compute_drawdown_stats(ords[s_idx:e_idx + 1], vals[s_idx:e_idx + 1])
                    entry["tenure_return"] = round(ret, 6) if math.isfinite(ret) else None
                    entry["tenure_ann_return"] = round(ann, 6) if (ann is not None and math.isfinite(ann)) else None
                    entry["tenure_mdd"] = round(float(mdd), 6) if (mdd is not None and math.isfinite(float(mdd))) else None
        result[key] = entry
    return result


def compute_bond_holdings_diff(
    curr_rows: Sequence[Mapping[str, object]],
    prev_rows: Sequence[Mapping[str, object]] | None,
    *,
    flat_tol_pct: float = 0.05,
) -> tuple[list[dict], dict]:
    """Compute bond-holding QoQ change badges (`new`/`up`/`down`/`flat`) and top-5 concentration sum."""
    def _bkey(row: Mapping[str, object]) -> str:
        code = str(row.get("bond_code") or "").strip().upper()
        return code if code else str(row.get("bond_name") or "").strip()

    has_prev = prev_rows is not None and len(prev_rows) > 0
    prev_map: dict[str, float | None] = {}
    prev_end_date: str | None = None
    if has_prev and prev_rows is not None:
        for pr in prev_rows:
            if prev_end_date is None and pr.get("end_date") is not None:
                d = _as_date(pr.get("end_date"))
                prev_end_date = d.isoformat() if d else str(pr.get("end_date"))
            k = _bkey(pr)
            if k:
                prev_map[k] = _to_float(pr.get("nav_ratio"))

    enriched: list[dict] = []
    curr_end_date: str | None = None
    new_cnt = up_cnt = down_cnt = flat_cnt = 0
    ratios: list[float] = []

    for row in curr_rows:
        item = dict(row)
        if curr_end_date is None and item.get("end_date") is not None:
            d = _as_date(item.get("end_date"))
            curr_end_date = d.isoformat() if d else str(item.get("end_date"))
        k = _bkey(item)
        cur_r = _to_float(item.get("nav_ratio"))
        if cur_r is not None:
            ratios.append(cur_r)

        if not has_prev:
            status, prev_r, delta = "unknown", None, None
        elif k not in prev_map:
            status, prev_r, delta = "new", None, None
            new_cnt += 1
        else:
            prev_r = prev_map[k]
            if cur_r is not None and prev_r is not None:
                delta = round(cur_r - prev_r, 2)
                if delta > flat_tol_pct:
                    status = "up"
                    up_cnt += 1
                elif delta < -flat_tol_pct:
                    status = "down"
                    down_cnt += 1
                else:
                    status = "flat"
                    flat_cnt += 1
            else:
                status, delta = "flat", None
                flat_cnt += 1

        item["diff_status"] = status
        item["prev_ratio_pct"] = round(prev_r, 2) if prev_r is not None else None
        item["delta_ratio_pct"] = delta
        enriched.append(item)

    top5_sum = round(sum(ratios[:5]), 2) if ratios else None
    total_sum = round(sum(ratios), 2) if ratios else None
    meta = {
        "has_prev": has_prev,
        "curr_end_date": curr_end_date,
        "prev_end_date": prev_end_date,
        "top5_sum_pct": top5_sum,
        "total_sum_pct": total_sum,
        "new_count": new_cnt,
        "up_count": up_cnt,
        "down_count": down_cnt,
        "flat_count": flat_cnt,
    }
    return enriched, meta


def enrich_dividends_with_100k_est(
    div_rows: Sequence[Mapping[str, object]],
    nav_df: pd.DataFrame | None,
) -> list[dict]:
    """Attach `per_10_cash`, `ex_unit_nav`, and `est_100k_cash` (`100000 / ex_unit_nav * div_cash`)."""
    ords = np.empty(0, dtype=np.int64)
    units = np.empty(0, dtype=np.float64)
    if nav_df is not None and not nav_df.empty and "nav_date" in nav_df.columns and "unit_nav" in nav_df.columns:
        sub = nav_df[["nav_date", "unit_nav"]].copy()
        sub["nav_date"] = [_as_date(x) for x in sub["nav_date"].tolist()]
        sub["unit_nav"] = pd.to_numeric(sub["unit_nav"], errors="coerce")
        sub = sub.dropna(subset=["nav_date", "unit_nav"])
        sub = sub[sub["unit_nav"] > 0].sort_values("nav_date").drop_duplicates("nav_date", keep="last")
        if not sub.empty:
            ords = _to_date_ordinal_array(sub["nav_date"].tolist())
            units = sub["unit_nav"].to_numpy(dtype=np.float64)

    out: list[dict] = []
    for row in div_rows:
        item = dict(row)
        dc = _to_float(item.get("div_cash"))
        ex_d = _as_date(item.get("ex_date"))
        item["per_10_cash"] = round(dc * 10.0, 4) if (dc is not None and dc > 0) else None
        ex_u: float | None = None
        if ex_d is not None and len(ords) > 0:
            idx = int(np.searchsorted(ords, ex_d.toordinal(), side="right")) - 1
            if idx >= 0 and (ex_d.toordinal() - int(ords[idx])) <= 7:
                ex_u = float(units[idx])
        item["ex_unit_nav"] = round(ex_u, 4) if ex_u is not None else None
        item["est_100k_cash"] = (
            round((100_000.0 / ex_u) * dc, 2)
            if (dc is not None and dc > 0 and ex_u is not None and ex_u > 0)
            else None
        )
        out.append(item)
    return out
