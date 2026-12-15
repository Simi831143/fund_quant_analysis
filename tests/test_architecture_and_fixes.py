"""Offline architecture-boundary & Round-2 regression unit tests.

Permanently enforces clean acyclic layering, zero UTF-8 BOMs, single-source-of-truth domain
constants, PID lock exclusivity, persistence coercion, and fee-tier ordering invariants.
"""
from __future__ import annotations

import ast
import math
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fund_quant import domain, persistence, scheduler
from fund_quant.dashboard.transforms import summarize_fee_and_ac_breakeven

ROOT = Path(__file__).resolve().parent.parent


def _imported_roots(py_path: Path) -> set[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    mods: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                mods.add(a.name)
        elif isinstance(n, ast.ImportFrom) and n.module and n.module != "__future__":
            prefix = "." * n.level + n.module
            mods.add(prefix)
    return mods


def test_zero_utf8_bom_across_python_sources():
    bad = []
    for base in ("fund_quant", "scripts", "tests", "migrations"):
        for p in sorted((ROOT / base).rglob("*.py")):
            if p.read_bytes().startswith(b"\xef\xbb\xbf"):
                bad.append(str(p.relative_to(ROOT)))
    assert not bad, f"UTF-8 BOM found in: {bad}"


def test_zero_unused_imports_across_entire_package():
    offenders: list[str] = []
    for p in sorted((ROOT / "fund_quant").rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        imports: dict[str, int] = {}
        exported: set[str] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    imports[a.asname or a.name.split(".")[0]] = n.lineno
            elif isinstance(n, ast.ImportFrom) and n.module != "__future__":
                for a in n.names:
                    imports[a.asname or a.name] = n.lineno
            elif isinstance(n, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "__all__" for t in n.targets):
                    if isinstance(n.value, (ast.List, ast.Tuple)):
                        for elt in n.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                exported.add(elt.value)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | exported
        unused = [f"{k}@L{ln}" for k, ln in imports.items() if k not in used and not k.startswith("_")]
        if unused:
            offenders.append(f"{p.relative_to(ROOT)}: {unused}")
    assert not offenders, f"Unused imports in fund_quant/: {offenders}"


def test_acyclic_layer_boundaries():
    # 1. domain.py must remain zero-dependency pure Python
    dom_mods = _imported_roots(ROOT / "fund_quant" / "domain.py")
    assert all(not m.startswith((".", "fund_quant", "sqlalchemy", "pandas", "numpy")) for m in dom_mods), dom_mods

    # 2. calc/metrics_math.py must have zero DB/ORM/IO imports
    mm_mods = _imported_roots(ROOT / "fund_quant" / "calc" / "metrics_math.py")
    for m in mm_mods:
        assert not any(bad in m for bad in ("sqlalchemy", "db", "models", "persistence", "collect", "sources")), m

    # 3. calc/** must NEVER depend on collect/** or sources/** (zero dependency inversion)
    for p in sorted((ROOT / "fund_quant" / "calc").rglob("*.py")):
        for m in _imported_roots(p):
            parts = set(m.lstrip(".").split("."))
            assert parts.isdisjoint({"collect", "sources", "scheduler", "web", "dashboard"}), f"{p}: {m}"

    # 4. dashboard/repo/** must NEVER import streamlit, collect, sources, scheduler, or persistence
    for p in sorted((ROOT / "fund_quant" / "dashboard" / "repo").rglob("*.py")):
        for m in _imported_roots(p):
            parts = set(m.lstrip(".").split("."))
            assert parts.isdisjoint({"streamlit", "collect", "sources", "scheduler", "persistence"}), f"{p}: {m}"

    # 5. web/** must NEVER import streamlit, sqlalchemy, collect, sources, scheduler, or persistence
    for p in sorted((ROOT / "fund_quant" / "web").rglob("*.py")):
        for m in _imported_roots(p):
            parts = set(m.lstrip(".").split("."))
            assert parts.isdisjoint({"streamlit", "sqlalchemy", "collect", "sources", "scheduler", "persistence"}), f"{p}: {m}"


def test_single_source_of_truth_amortized_codes():
    offenders = []
    for p in sorted((ROOT / "fund_quant").rglob("*.py")):
        if p.name == "domain.py":
            continue
        for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith(("\"", "'")):
                continue
            if "001041.OF" in line and not stripped.startswith("- "):
                offenders.append(f"{p.relative_to(ROOT)}:{ln}")
    assert not offenders, f"Hardcoded 001041.OF outside domain.py: {offenders}"


def test_domain_helpers_and_persistence_coercion():
    assert domain.is_money_like_fund("000198.OF", "货币型") is True
    assert domain.is_money_like_fund("001041.OF", "债券型") is True
    assert domain.is_money_like_fund("000001.OF", "混合型") is False
    assert domain.is_etf_feeder_name("易方达沪深300ETF联接A") is True
    assert domain.is_etf_feeder_name("沪深300ETF") is False
    assert domain.is_quarter_end(date(2026, 9, 30)) is True
    assert domain.is_quarter_end(date(2026, 10, 1)) is False

    assert persistence.clean_scalar(None) is None
    assert persistence.clean_scalar(float("nan")) is None
    assert persistence.clean_scalar(float("inf")) is None
    assert persistence.clean_scalar(pd.NaT) is None
    assert persistence.clean_scalar(pd.NA) is None
    assert persistence.clean_scalar(np.int64(42)) == 42
    assert isinstance(persistence.clean_scalar(np.int64(42)), int)
    assert persistence.clean_scalar(np.float64(3.25)) == pytest.approx(3.25)
    assert persistence.clean_scalar(np.bool_(True)) is True
    assert persistence.clean_scalar(Decimal("1.5")) == Decimal("1.5")
    assert persistence._coerce_cell(12.0, True, "rank") == 12
    assert isinstance(persistence._coerce_cell(12.0, True, "rank"), int)
    with pytest.raises(ValueError):
        persistence._coerce_cell(12.5, True, "rank")
    assert math.isfinite(persistence.clean_scalar(1.23))


def test_fee_tier_sorting_picks_retail_front_load_and_earliest_free_redemption():
    # Unsorted multi-tier schedule: 1.50% (<100w) must beat 0.60% (100w-500w),
    # and 365-day 0% free-redemption threshold must beat 730-day 0% tier.
    raw_fees = [
        {"fee_type": "申购费_前端", "source": "akshare", "cond_min": 100.0, "cond_max": 500.0, "cond_unit": "万元", "rate": 0.60, "cond_raw": "100万<=M<500万"},
        {"fee_type": "申购费_前端", "source": "akshare", "cond_min": 0.0, "cond_max": 100.0, "cond_unit": "万元", "rate": 1.50, "cond_raw": "M<100万"},
        {"fee_type": "赎回费", "source": "akshare", "cond_min": 730.0, "cond_max": None, "cond_unit": "天", "rate": 0.0, "cond_raw": "持有>=2年"},
        {"fee_type": "赎回费", "source": "akshare", "cond_min": 365.0, "cond_max": 730.0, "cond_unit": "天", "rate": 0.0, "cond_raw": "1年<=持有<2年"},
        {"fee_type": "赎回费", "source": "akshare", "cond_min": 0.0, "cond_max": 7.0, "cond_unit": "天", "rate": 1.50, "cond_raw": "持有<7天"},
        {"fee_type": "管理费", "source": "akshare", "cond_min": None, "cond_max": None, "cond_unit": None, "rate": 1.20, "cond_raw": None},
        {"fee_type": "托管费", "source": "akshare", "cond_min": None, "cond_max": None, "cond_unit": None, "rate": 0.20, "cond_raw": None},
    ]
    summary, _ = summarize_fee_and_ac_breakeven("000001.OF", raw_fees, 1.20, 0.20)
    assert summary["front_load_std_pct"] == pytest.approx(1.50)
    assert summary["penalty_7d_pct"] == pytest.approx(1.50)
    assert summary["free_redemption_cond"] == "1年<=持有<2年"
    assert summary["operating_total_pct"] == pytest.approx(1.40)


def test_scheduler_pid_lock_is_exclusive(tmp_path):
    fh, lock_path = scheduler._acquire_pid_lock(tmp_path)
    try:
        assert lock_path.is_file()
        with pytest.raises(RuntimeError, match="already running"):
            scheduler._acquire_pid_lock(tmp_path)
    finally:
        scheduler._release_pid_lock(fh)
    # Lock can be cleanly re-acquired after release
    fh2, _ = scheduler._acquire_pid_lock(tmp_path)
    scheduler._release_pid_lock(fh2)
