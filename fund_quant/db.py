from __future__ import annotations

from functools import lru_cache

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine

from .config import settings


def db_url() -> URL:
    return URL.create(
        "postgresql+psycopg",
        username=settings.pg_user,
        password=settings.pg_password,
        host=settings.pg_host,
        port=settings.pg_port,
        database=settings.pg_db,
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(db_url(), pool_size=10, max_overflow=5, pool_pre_ping=True, future=True)
