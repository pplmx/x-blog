# Build stage
FROM python:3.15-slim-trixie AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# The slim runtime can omit the IANA database used by /history stats.
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# uv is intentionally installed from the latest release with the official
# standalone installer; the lockfile, not the resolver version, is the
# dependency contract.
RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:${PATH}"

COPY pyproject.toml uv.lock ./
ENV UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --no-dev

FROM python:3.15-slim-trixie AS production

WORKDIR /app

# The base tag is mutable and can lag Debian point/security updates; apply
# available upgrades so the runtime image passes the Trivy HIGH/CRITICAL gate.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# The app runs from /app/.venv; the base interpreter's bootstrap pip/setuptools
# are not used at runtime and only add CVE surface.
RUN python -m pip uninstall -y pip setuptools wheel || true \
    && rm -rf /usr/local/lib/python3.15/site-packages/pip* \
              /usr/local/lib/python3.15/site-packages/setuptools* \
              /usr/local/lib/python3.15/site-packages/wheel*

RUN groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid 1000 --shell /bin/bash appuser

COPY --from=builder /app/.venv /app/.venv
# The builder installs the IANA database for ZoneInfo; the slim runtime stage
# does not necessarily ship it, and /history analytics depend on it.
COPY --from=builder /usr/share/zoneinfo /usr/share/zoneinfo
COPY --chown=appuser:appgroup app ./app
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup migrations ./migrations
COPY --chown=appuser:appgroup scripts ./scripts
# Static media (uploads/avatars) must exist and be writable by the runtime
# user; named volumes mounted here inherit this ownership on first creation.
RUN mkdir -p static/uploads static/avatars && chown -R appuser:appgroup static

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
