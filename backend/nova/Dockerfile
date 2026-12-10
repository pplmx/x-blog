# =============================================================================
# Backend Dockerfile - Multi-stage build for optimized production image
# =============================================================================

# -----------------------------------------------------------------------------
# Stage 1: Builder - Install dependencies
# -----------------------------------------------------------------------------
FROM python:3.14.10-slim-bookworm AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# tzdata: the /history stats endpoint re-anchors reading streaks/heatmaps to
# the reader's IANA timezone via zoneinfo. slim-bookworm can ship
# without /usr/share/zoneinfo; pin tzdata so ZoneInfo always resolves.
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Install the exact uv release used to produce uv.lock (an unpinned
# `pip install uv` can resolve a different resolver mid-release).
RUN pip install --no-cache-dir uv==0.13.13

# Copy only dependency files first for better caching
# uv sync --frozen requires uv.lock in the context.
COPY pyproject.toml uv.lock ./

# Runtime dependencies only: pytest/coverage/xdist are dev-only and must
# not ship in the production image. Compile bytecode so container start does
# not pay the .pyc compilation cost.
ENV UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --no-dev

# -----------------------------------------------------------------------------
# Stage 2: Production - Minimal runtime image
# -----------------------------------------------------------------------------
FROM python:3.14.10-slim-bookworm AS production

WORKDIR /app

# Create non-root user for security
RUN groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid 1000 --shell /bin/bash appuser

# Copy virtual environment from builder
COPY --from=builder /app/.venv /app/.venv

# Copy application code
COPY --chown=appuser:appgroup app ./app
# Alembic migrations are the production schema path:
# the entrypoint runs `alembic upgrade head` before uvicorn starts.
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup migrations ./migrations

# Set environment variables
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=random

# Switch to non-root user
USER appuser

EXPOSE 18888

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:18888/health')"

# Run with graceful shutdown. Alembic upgrades the schema first (single-shot,
# before workers fork, so multi-worker startup can't race migrations); create_all
# in app.main lifetime stays only as a dev-only safety net.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 18888 --workers 2"]
