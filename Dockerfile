FROM python:3.12.8-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2

# Install runtime dependencies
RUN apt-get update -y && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install python dependencies with caching
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

# Allowlist-copy only runtime application files (A34, N4-47)
COPY config.py start ./
COPY nexichat/ ./nexichat/
RUN mkdir -p /app/cache \
    && touch /app/cache/.gitkeep \
    && useradd -m -u 10001 -s /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

# Hosting platform injects PORT at runtime (local fallback 8000)
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${PORT:-8000}/livez || exit 1

CMD ["bash", "start"]
