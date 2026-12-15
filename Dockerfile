FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

# Install minimal runtime deps (tzdata for Asia/Shanghai, curl for healthcheck, libpq5 for psycopg,
# ca-certificates & libstdc++6 for akshare/mini-racer/curl-cffi)
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata curl libpq5 ca-certificates libstdc++6 \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo "$TZ" > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install pinned Python dependencies first for layer caching
COPY requirements.txt ./
RUN pip install --no-cache-dir setuptools -r requirements.txt

# Copy project source, migrations, scripts, offline React SPA bundle (`fund_quant/web/static/`), and entrypoint
COPY pyproject.toml alembic.ini app.py ./
COPY migrations ./migrations
COPY fund_quant ./fund_quant
COPY scripts ./scripts
COPY .streamlit ./.streamlit
COPY docker/entrypoint.sh ./docker/entrypoint.sh

# Install package in non-editable mode without pulling extra build deps, normalize LF line endings
RUN pip install --no-cache-dir --no-deps --no-build-isolation . \
    && sed -i 's/\r$//' /app/docker/entrypoint.sh \
    && chmod +x /app/docker/entrypoint.sh \
    && useradd --create-home --uid 1000 --shell /bin/sh appuser \
    && mkdir -p /app/data/raw /app/logs \
    && chown -R appuser:appuser /app/data /app/logs

USER appuser

EXPOSE 8501

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["dashboard"]
