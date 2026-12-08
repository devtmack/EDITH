# EDITH engine. Loopback service: it is reached by the Flowsint API on a private
# compose network, never published to the host.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    EDITH_DB_PATH=/data/edith.db

WORKDIR /app

# Dependencies first, so a source change does not rebuild them.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 edith \
    && mkdir -p /data && chown edith:edith /data

USER edith
VOLUME ["/data"]
EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=4).status == 200 else 1)"

# 0.0.0.0 inside the container only; the compose network is private and nothing is
# published. Set EDITH_ENGINE_TOKEN so a stray container on that network cannot call it.
CMD ["python", "-m", "edith_engine.serve", "--host", "0.0.0.0", "--port", "8100", "--db", "/data/edith.db"]
