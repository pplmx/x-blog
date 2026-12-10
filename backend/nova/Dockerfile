# Build stage
FROM python:3.14.10-slim-bookworm AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# slim-bookworm can omit the IANA database used by /history stats.
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Install the resolver named by [tool.uv].required-version so CI, local runs,
# and this image cannot drift onto different lockfile resolvers.
COPY pyproject.toml uv.lock ./
RUN UV_VERSION="$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["tool"]["uv"]["required-version"])')" \
    && pip install --no-cache-dir "uv${UV_VERSION}"

ENV UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --no-dev

FROM python:3.14.10-slim-bookworm AS production

WORKDIR /app

RUN groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid 1000 --shell /bin/bash appuser

COPY --from=builder /app/.venv /app/.venv
COPY --chown=appuser:appgroup app ./app
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup migrations ./migrations

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=random

USER appuser

EXPOSE 18888

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:18888/health')"

# Migrations run once before workers fork; the dev create_all fallback never
# runs in production.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 18888 --workers 2"]
