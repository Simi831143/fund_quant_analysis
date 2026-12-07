"""Unit tests for P2 non-overwriting raw archive files (tushare_client & akshare_client)."""
from __future__ import annotations

import gzip
import json
from dataclasses import replace
from pathlib import Path

import pandas as pd

from fund_quant.config import settings
from fund_quant.sources import akshare_client as akc
from fund_quant.sources import tushare_client as tsc


def _load_gz(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def test_p2_tushare_same_day_same_params_does_not_overwrite(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(tsc, "settings", replace(settings, raw_dir=tmp_path))
    monkeypatch.setattr(tsc, "_log", lambda *a, **kw: None)

    responses = iter([
        pd.DataFrame({"ts_code": ["000001.OF"], "v": [1]}),
        pd.DataFrame({"ts_code": ["000001.OF"], "v": [2]}),
    ])
    monkeypatch.setattr(tsc, "_call", lambda api, **params: next(responses))

    tsc.query("fund_nav", ts_code="000001.OF")
    tsc.query("fund_nav", ts_code="000001.OF")

    files = sorted((tmp_path / "tushare" / "fund_nav").rglob("*.json.gz"))
    assert len(files) == 2
    assert files[0] != files[1]
    p1 = _load_gz(files[0])
    p2 = _load_gz(files[1])
    assert p1["data"] == [["000001.OF", 1]]
    assert p2["data"] == [["000001.OF", 2]]


def test_p2_akshare_same_day_same_params_does_not_overwrite(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(akc, "settings", replace(settings, raw_dir=tmp_path))
    monkeypatch.setattr(akc, "_log", lambda *a, **kw: None)

    responses = iter([
        pd.DataFrame({"code": ["110011"], "v": ["first"]}),
        pd.DataFrame({"code": ["110011"], "v": ["second"]}),
    ])
    monkeypatch.setattr(akc, "_invoke", lambda api, **params: next(responses))

    akc.call("fund_cf_em", year="")
    akc.call("fund_cf_em", year="")

    files = sorted((tmp_path / "akshare" / "fund_cf_em").rglob("*.json.gz"))
    assert len(files) == 2
    assert files[0] != files[1]
    p1 = _load_gz(files[0])
    p2 = _load_gz(files[1])
    assert p1["data"] == [["110011", "first"]]
    assert p2["data"] == [["110011", "second"]]
