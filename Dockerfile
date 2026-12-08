# EDITH engine container (the JSON API; the website is on Cloudflare Pages).
# Builds on x86 and on ARM.
#   docker compose up -d --build        (see docs/DEPLOY.md)
FROM python:3.12-slim-bookworm

ARG GEOCLIP=1
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/cache/huggingface \
    EDITH_DB_PATH=/data/edith.db

WORKDIR /app

# PyTorch's CPU-only build. The default PyPI torch for Linux pulls several GB of CUDA
# libraries, which a server with no GPU never uses.
RUN if [ "$GEOCLIP" = "1" ]; then \
      pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.0,<3" "torchvision>=0.15,<1"; \
    fi

COPY pyproject.toml README.md ./
COPY edith ./edith
RUN if [ "$GEOCLIP" = "1" ]; then pip install ".[geoclip,heic]"; else pip install ".[heic]"; fi \
 && python -c "import edith, maigret, holehe" \
 && useradd --system --uid 10001 --home-dir /app edith \
 && mkdir -p /data /cache \
 && chown edith:edith /data /cache

USER edith
VOLUME ["/data", "/cache"]

HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# 127.0.0.1 only: with host networking, cloudflared on the same machine is the only way in.
CMD ["python", "-m", "edith", "serve", "--host", "127.0.0.1", "--port", "8000"]
