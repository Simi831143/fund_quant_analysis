"""Settings loaded from environment / .env. Nothing secret lives in code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str | None = None) -> str:
    val = os.environ.get(name, default)
    if val is None:
        raise RuntimeError(f"missing required env var {name}")
    return val


@dataclass(frozen=True)
class Settings:
    pg_host: str = field(default_factory=lambda: _env("PG_HOST", "localhost"))
    pg_port: int = field(default_factory=lambda: int(_env("PG_PORT", "5432")))
    pg_db: str = field(default_factory=lambda: _env("PG_DB", "fund_quant"))
    pg_user: str = field(default_factory=lambda: _env("PG_USER", "fund_quant"))
    pg_password: str = field(default_factory=lambda: _env("PG_PASSWORD"), repr=False)

    tushare_token: str = field(default_factory=lambda: os.environ.get("TUSHARE_TOKEN", ""), repr=False)
    tushare_url: str = field(default_factory=lambda: os.environ.get("TUSHARE_HTTP_URL", ""))
    # relay rejects >10 concurrent threads; 8 measured safe
    tushare_workers: int = field(default_factory=lambda: int(os.environ.get("TUSHARE_WORKERS", "8")))
    # AkShare scraper rate limit: min seconds between requests (1-2 req/s recommended)
    akshare_min_interval: float = field(default_factory=lambda: float(os.environ.get("AKSHARE_MIN_INTERVAL", "0.7")))

    raw_dir: Path = field(default_factory=lambda: Path(os.environ.get("RAW_DIR", ROOT / "data" / "raw")))


settings = Settings()
