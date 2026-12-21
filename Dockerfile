FROM python:3.12-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    MALLOC_ARENA_MAX=2 \
    PORT=8000

# Install runtime dependencies
RUN apt-get update -y && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install python dependencies with caching
COPY requirements.txt .
RUN pip3 install --upgrade pip setuptools wheel \
    && pip3 install -r requirements.txt

# Copy application files & switch to non-root user for container security
COPY . .
RUN useradd -m -u 10001 -s /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

# Expose port for Koyeb web service health check
EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${PORT:-8000}/health || exit 1

CMD ["bash", "start"]
