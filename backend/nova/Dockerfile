# Build stage
FROM python:3.15-slim-trixie AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    gcc \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Pin uv (the resolver) via the official multi-arch image; the lockfile remains
# the dependency contract, but the installer itself is no longer floating.
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
ENV UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --no-dev

# Runtime OS/venv layer shared by every application build. CI rebuilds this
# stage with no-cache-filters so OS security updates stay fresh; the production
# stage below only copies application sources and keeps this layer cached.
FROM python:3.15-slim-trixie AS runtime-base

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
# Static media (uploads/avatars) must exist and be writable by the runtime
# user; named volumes mounted here inherit this ownership on first creation.
RUN mkdir -p static/uploads static/avatars && chown -R appuser:appgroup static

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=random

EXPOSE 18888

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:18888/health')"

FROM runtime-base AS production

# Application sources change every release; copying them in the final stage
# keeps the cached OS/venv layer reusable.
COPY --chown=appuser:appgroup app ./app
COPY --chown=appuser:appgroup alembic.ini ./
COPY --chown=appuser:appgroup migrations ./migrations
# Only runtime/ops scripts belong in the production image; perf/prototype
# helpers stay out of the deployable artifact. Run these through
# `docker compose exec -T backend python scripts/<name>` on the deployed host.
COPY --chown=appuser:appgroup scripts/warm_search_cache.py \
    scripts/backfill_search_bigrams.py \
    scripts/backfill_image_derivatives.py \
    scripts/reset_admin_2fa.py \
    scripts/verify_publication_manifest.py \
    ./scripts/

USER appuser

# Migrations run once before workers fork; the dev create_all fallback never
# runs in production.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 18888 --workers 2"]
