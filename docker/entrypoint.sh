#!/bin/sh
set -eu

MODE="${1:-dashboard}"

case "$MODE" in
  dashboard)
    PORT="${DASHBOARD_PORT:-8501}"
    UI_MODE="${DASHBOARD_MODE:-finbase}"
    if [ "$UI_MODE" = "streamlit" ]; then
      exec python -X utf8 -m streamlit run app.py \
        --server.address 0.0.0.0 \
        --server.port "$PORT" \
        --server.headless true \
        --browser.gatherUsageStats false
    else
      exec python -X utf8 -m uvicorn fund_quant.web.api:app \
        --host 0.0.0.0 \
        --port "$PORT" \
        --log-level info
    fi
    ;;
  collector)
    echo "[collector] Running Alembic schema migrations..."
    alembic upgrade head
    echo "[collector] Starting M7 APScheduler daemon..."
    exec python -X utf8 -m fund_quant.scheduler
    ;;
  *)
    exec "$@"
    ;;
esac
