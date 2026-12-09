"""Modern read-only Web API & static SPA server for Milestone 6 (`FinBase`).

Runs on Starlette + Uvicorn (already included in the project `.venv` with zero
extra Python dependencies). Strictly read-only: GET-only endpoints backed by
PostgreSQL `default_transaction_read_only=on`. Zero data-collection imports.
"""
