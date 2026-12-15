"""Strictly read-only Starlette JSON API & offline SPA host for `FinBase` (M6/M7).

Design guarantees (`HANDOFF.md` §0 & §7 M6):
- Stage 1 ONLY: deterministic queries & math; zero scoring, prediction, picking, or trading.
- Server-enforced PostgreSQL `default_transaction_read_only=on` via `fund_quant.dashboard.repo`.
- HTTP GET-only API routes; zero `streamlit`, `sqlalchemy`, collector, scheduler, or network imports.
- Offline-safe static SPA serving from `fund_quant/web/static/` (zero external CDN).
"""
from __future__ import annotations

import os
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Route

from ..dashboard.repo.screener import _downsample_floats
from ..dashboard.repo import (
    fetch_db_size_pretty,
    fetch_fund_lineage_and_history,
    fetch_fund_sparklines,
)
from .helpers import (
    COMPARE_PRESETS,
    GLOSSARY_ITEMS,
    _clean_scalar,
    _norm_preset,
    _sanitize_code,
    search_funds_fast,
    search_managers_fast,
    search_stocks_fast,
)
from .routes import (
    api_compare,
    api_compare_overlap,
    api_export_screener_csv,
    api_fund_fees_dq,
    api_fund_holdings,
    api_fund_nav_history,
    api_fund_nav_history_csv,
    api_fund_overview,
    api_fund_scale_managers,
    api_fund_series,
    api_health,
    api_manager_profile,
    api_meta,
    api_screener,
    api_search,
    api_sparklines,
    api_status,
    api_status_dq_samples,
    api_stock_holders,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


async def spa_serve(request: Request) -> Response:
    """Serve static built React assets offline with strict path-traversal protection."""
    rel = (request.path_params.get("path") or "").lstrip("/")
    root = STATIC_DIR.resolve()
    if rel and not rel.startswith("api/"):
        target = (root / rel).resolve()
        if target.is_relative_to(root) and target.is_file():
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if rel.startswith("assets/") else {}
            return FileResponse(str(target), headers=headers)
    index_html = root / "index.html"
    if index_html.is_file():
        return FileResponse(str(index_html), headers={"Cache-Control": "no-cache"})
    return PlainTextResponse(
        "FinBase frontend bundle not found in fund_quant/web/static/.\n"
        "Run `npm run build` inside `web/` first, or use `python scripts/run_m6.py --legacy-streamlit`.",
        status_code=503,
    )


def create_app() -> Starlette:
    middleware = [Middleware(GZipMiddleware, minimum_size=512)]
    if os.getenv("FINBASE_DEV_CORS") == "1":
        middleware.append(
            Middleware(
                CORSMiddleware,
                allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
                allow_methods=["GET"],
                allow_headers=["*"],
            )
        )
    routes = [
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/meta", api_meta, methods=["GET"]),
        Route("/api/search", api_search, methods=["GET"]),
        Route("/api/screener", api_screener, methods=["GET"]),
        Route("/api/sparklines", api_sparklines, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/overview", api_fund_overview, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/series", api_fund_series, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/nav_history", api_fund_nav_history, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/nav_history.csv", api_fund_nav_history_csv, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/holdings", api_fund_holdings, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/scale_managers", api_fund_scale_managers, methods=["GET"]),
        Route("/api/fund/{ts_code:str}/fees_dq", api_fund_fees_dq, methods=["GET"]),
        Route("/api/compare", api_compare, methods=["GET"]),
        Route("/api/compare/overlap", api_compare_overlap, methods=["GET"]),
        Route("/api/manager/profile", api_manager_profile, methods=["GET"]),
        Route("/api/stock/holders", api_stock_holders, methods=["GET"]),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/status/dq_samples", api_status_dq_samples, methods=["GET"]),
        Route("/api/export/screener.csv", api_export_screener_csv, methods=["GET"]),
        Route("/", spa_serve, methods=["GET"]),
        Route("/{path:path}", spa_serve, methods=["GET"]),
    ]
    return Starlette(debug=False, routes=routes, middleware=middleware)


app = create_app()

__all__ = [
    "COMPARE_PRESETS",
    "GLOSSARY_ITEMS",
    "STATIC_DIR",
    "_clean_scalar",
    "_downsample_floats",
    "_norm_preset",
    "_sanitize_code",
    "app",
    "create_app",
    "fetch_db_size_pretty",
    "fetch_fund_lineage_and_history",
    "fetch_fund_sparklines",
    "search_funds_fast",
    "search_managers_fast",
    "search_stocks_fast",
    "spa_serve",
]
