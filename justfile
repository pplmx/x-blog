# X-Blog Just Commands

# Install all dependencies and git hooks
install: hooks
    cd backend/nova && uv sync
    cd frontend/aura && pnpm install

# Install git hooks (tool versions mirror .pre-commit-config.yaml and CI)
hooks:
    @echo "Installing git hooks..."
    uv tool install prek==0.6.2
    uv tool install rumdl==0.4.5
    uv tool install ruff==0.17.8
    uv tool install ty==1.5.0
    prek install
    @echo "✓ Git hooks installed"

# Initialize database with sample data (dev: creates admin/admin123)
init-db:
    cd backend/nova && APP_ENV=development ADMIN_PASSWORD=admin123 uv run python scripts/init_db.py

# Run both backend and frontend (Windows: run in two terminals)
# Terminal 1: just backend
# Terminal 2: just nuxt
dev:
    @echo "⚠️ Windows 用户请在两个终端分别运行:"
    @echo "  just backend"
    @echo "  just nuxt        (Nuxt on :34567)"
    @echo ""
    @echo "或使用 VS Code / IntelliJ 的 Run Dashboard"
    cd backend/nova && APP_ENV=development ALLOWED_ORIGINS="http://localhost:34567,http://localhost:3000" uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 18888 &
    cd frontend/aura && pnpm dev --port 34567

# Run backend + Nuxt dev server (alias for `dev`)
dev-nuxt: dev

# Run a local Valkey on :6380 for the live integration tests (Ctrl-C to stop).
valkey:
    valkey-server --port 6380 --save '' --appendonly no

# Run the live Valkey integration tests against :6380 (start `just valkey` first).
# Override with VALKEY_URL=... just test-valkey.
test-valkey:
    cd backend/nova && ./scripts/test_env.sh env VALKEY_URL="${VALKEY_URL:-redis://127.0.0.1:6380/0}" uv run pytest -o addopts="" tests/platform/test_valkey_integration.py

# Run the Procrastinate periodic worker (requires a PostgreSQL DATABASE_URL;
# it applies Procrastinate's own schema on first start).
worker:
    cd backend/nova && uv run python -m app.worker

# Run backend only
backend:
    cd backend/nova && APP_ENV=development uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 18888

# Run frontend (alias for nuxt)
frontend:
    cd frontend/aura && pnpm dev --port 34567

# Run Nuxt dev server
nuxt:
    cd frontend/aura && pnpm dev --port 34567

# Lint code (strict, non-mutating — mirrors CI; use `just fix` to auto-fix)
lint:
    cd backend/nova && ruff check .
    cd frontend/aura && pnpm lint
    rumdl check .

# Format code
format:
    cd backend/nova && uv run ruff format .
    cd frontend/aura && pnpm format

# Lint + format check (CI style). The backend halves are both `ruff check` and
# `ruff format --check`; the frontend half is `vp check`: Oxfmt and Oxlint in
# one pass, which is the Vite+ gate command, so this cannot check formatting
# without also linting.
fmt-check:
    cd backend/nova && ruff check .
    cd backend/nova && ruff format --check .
    cd frontend/aura && pnpm check
    rumdl check .

# Auto-fix issues
fix:
    cd backend/nova && ruff check . --fix
    cd backend/nova && ruff format .
    cd frontend/aura && pnpm check --fix
    rumdl check --fix .

# Run Python type checking (ty, global uv tool; config in backend/nova/ty.toml).
# `uv run` activates backend/.venv for ty, so no --python path is needed.
typecheck:
    cd backend/nova && uv run ty check

# Audit Python dependencies for known vulnerabilities (mirrors CI's `uv audit`).
# Requires network access to api.osv.dev; keep it out of the hermetic `ci` gate.
# GHSA-rr9w-vmjp-9cg9 has no released Pillow fix yet; --ignore-until-fixed
# automatically re-enables the check once 13.1.0 ships.
audit:
    cd backend/nova && uv audit --ignore-until-fixed GHSA-rr9w-vmjp-9cg9
    # The local npm mirror does not implement the audit endpoint; query the
    # public registry for advisories while installs keep using the mirror.
    cd frontend/aura && pnpm audit --audit-level high --registry https://registry.npmjs.org

# Clear an admin's TOTP 2FA when both the authenticator and recovery codes are
# lost. Local DB access is the authorization boundary; requires explicit --yes.
reset-admin-2fa USERNAME:
    cd backend/nova && uv run python scripts/reset_admin_2fa.py "{{USERNAME}}" --yes

# Type-check the Nuxt app (TypeScript 7.1 native tsc + @vue/content-mapper;
# mirrors CI's `pnpm typecheck`)
frontend-typecheck:
    cd frontend/aura && pnpm typecheck

# Build the Nuxt app (mirrors CI's `pnpm build`)
frontend-build:
    cd frontend/aura && pnpm build

# Export the backend's OpenAPI schema to the frontend (deterministic JSON).
# Importing the app constructs the DB engine, so pin an in-memory SQLite URL:
# an ambient Postgres/MySQL DATABASE_URL must not make schema export depend on
# that driver (the export itself never connects).
openapi:
    cd backend/nova && DATABASE_URL='sqlite:///:memory:' uv run python scripts/export_openapi.py

# Regenerate the frontend's TypeScript API contract from the exported schema.
gen-api: openapi
    cd frontend/aura && pnpm gen:api

# Fail when the committed offline lucide subset drifts from source references.
icon-check:
    cd frontend/aura && node scripts/generate-lucide-icons.mjs --check

# Fail when the committed OpenAPI schema or generated types drift from the app.
api-check:
    #!/bin/sh
    set -eu
    cd "$(git rev-parse --show-toplevel)"
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    (cd backend/nova && DATABASE_URL='sqlite:///:memory:' uv run python scripts/export_openapi.py "$tmp/openapi.json" >/dev/null)
    diff -u frontend/aura/api/openapi.json "$tmp/openapi.json"
    (cd frontend/aura && sh api/gen-api.sh "$tmp/openapi.json" "$tmp/schema.d.ts" >/dev/null)
    diff -u frontend/aura/api/generated/schema.d.ts "$tmp/schema.d.ts"

# Verify the committed lockfiles still match their manifests. CI uses frozen
# installs; this keeps the same failure visible before a push.
lock-check:
    cd backend/nova && uv lock --check
    cd frontend/aura && pnpm install --frozen-lockfile --ignore-scripts

# Hermetic local CI gate (pre-push): everything that can run without external
# services. caddy-check needs the global `caddy` binary (mise u -g caddy).
ci: lock-check fmt-check typecheck frontend-typecheck icon-check api-check migrate-check caddy-check test frontend-build

# Full local CI mirror: remote dependency audit + Playwright e2e. The audit
# needs network and e2e needs the Playwright browser; CI runs both separately.
ci-full: ci audit e2e-fresh

# Load test a running stack (usually `just e2e`/compose) and report p50/p95/p99.
load-test BASE="http://localhost:34567" DURATION="15" CONCURRENCY="10":
    cd backend/nova && uv run python scripts/load_test.py --base-url "{{BASE}}" --duration "{{DURATION}}" --concurrency "{{CONCURRENCY}}"

# Run all tests
test: test-backend test-nuxt

# Run backend tests (enforces the 80% app-coverage gate on the full suite).
# Always SQLite: use `just test-backend-postgres` for PostgreSQL.
# Cap xdist workers to 8 (same rationale as test-backend-postgres): -n auto
# spawns one process per core, and on many-core boxes that means forking
# hundreds of workers at once — a resource spike that can abort in constrained
# contexts (e.g. the git pre-push hook). Each worker is its own SQLite file, so
# more than a handful rarely helps. Defaults to min(cpu_count, 8); override:
# just test-backend 16
test-backend WORKERS=`python3 -c 'import os; print(min(os.cpu_count() or 1, 8))'`:
    cd backend/nova && env -u TEST_DATABASE_URL ./scripts/test_env.sh uv run pytest -n "{{WORKERS}}" --cov-fail-under=80

# Run backend tests sequentially (debug)
test-backend-seq:
    cd backend/nova && env -u TEST_DATABASE_URL ./scripts/test_env.sh uv run pytest

# Run backend tests against a PostgreSQL database (the real deployment dialect —
# conftest gives each xdist worker its own schema on the shared server).
# Set TEST_DATABASE_URL to your PostgreSQL connection string; it is required
# here because the SQLite entry is `just test-backend`.
# Example: TEST_DATABASE_URL=postgresql://user:pass@host:port/dbname just test-backend-postgres
# Workers default to 8 (not -n auto): each worker owns a schema and auto
# spawns one process per core, causing resource spikes on many-core hosts
# (the PG test engine uses NullPool, so connections are short-lived).
# Override: just test-backend-postgres 16
# Coverage is measured once by `just test-backend` (SQLite); this recipe is for
# dialect parity, so --no-cov avoids tracing the same suite a second time.
test-backend-postgres WORKERS='8':
    cd backend/nova && : "${TEST_DATABASE_URL:?Set TEST_DATABASE_URL to a PostgreSQL URL}" && ./scripts/test_env.sh uv run pytest -n {{WORKERS}} --no-cov

# Seed the scratch PostgreSQL perf database (PERF_DATABASE_URL, name ends _perf).
perf-seed:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/seed_perf_db.py

# Benchmark hot repository queries against the seeded perf database.
bench:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/bench_perf_db.py

# Compare CJK search index strategies on the seeded 50k perf database.
cjk-prototype:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/prototype_cjk_search.py

# Benchmark the integrated CJK route through the real search_posts path.
bench-search-router:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/bench_search_router.py

# Measure selectivity-aware CJK routing on the seeded 50k perf database.
cjk-router:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/prototype_selectivity_router.py

# Sample real search_logs and sweep CJK router thresholds against the 50k corpus.
search-selectivity:
    cd backend/nova && env -u DATABASE_URL uv run python scripts/analyze_search_selectivity.py

# Rebuild the optional post-search bigram sidecar for the app database.
search-index-backfill:
    cd backend/nova && uv run python scripts/backfill_search_bigrams.py

# Warm the shared search cache for the most frequently logged queries.
# Requires the app's VALKEY_URL; see scripts/warm_search_cache.py.
search-cache-warm:
    cd backend/nova && uv run python scripts/warm_search_cache.py

# Generate missing responsive WebP/AVIF derivatives for existing uploads
# (idempotent, filesystem-only; see scripts/backfill_image_derivatives.py).
media-backfill:
    cd backend/nova && uv run python scripts/backfill_image_derivatives.py

# Run Nuxt unit tests with coverage (mirrors CI's `pnpm test --coverage`: the
# coverage provider must match the vitest vite-plus bundles, so CI exercises a
# path a plain `pnpm test` never touches).
test-nuxt:
    cd frontend/aura && pnpm test:coverage

# Run e2e against a throwaway SQLite database, so a long-lived dev DB
# cannot make tests order-dependent. The temp file is removed on exit.
e2e-fresh:
    #!/bin/sh
    set -eu
    db="$(mktemp /tmp/xblog-e2e.XXXXXX.db)"
    trap 'rm -f "$db"' EXIT
    DATABASE_URL="sqlite:///$db" just e2e

# Run e2e tests against the production Nuxt build (Playwright's webServer builds
# and starts `pnpm preview` on :34567). This recipe starts only the backend and
# SMTP sink; do NOT start a competing Nuxt server here.
e2e:
    #!/bin/sh
    set -eu
    port_busy() {
        python3 -c 'import socket,sys; s=socket.socket(); s.settimeout(0.2); sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)' "$1"
    }
    for port in 18888 34567; do
        if port_busy "$port"; then
            echo "Port $port is already in use; stop the existing server before running just e2e" >&2
            exit 1
        fi
    done
    echo "Seeding database (dev admin: admin/admin123)..."
    (cd backend/nova && APP_ENV=development ADMIN_PASSWORD=admin123 uv run python scripts/init_db.py)
    echo "Starting backend..."
    # RATE_LIMIT_AUTH/REGISTER relaxed: the suite logs in and registers a fresh
    # reader in most spec files (~15+ logins/min, ~100+ registrations/suite),
    # exhausting the production 10/min login and 5/min register budgets (the
    # register 429 after 5/min was a full-suite cascade).
    #
    # Throwaway VAPID keypair so the Web Push reader/admin e2e journeys run
    # locally too (CI parity, .github/workflows/test.yml) — without it the
    # /api/push/vapid-public-key endpoint 503s and every push-gated test fails.
    #
    # A local SMTP sink lets the reader password-reset journey really send mail:
    # the backend gets SMTP_HOST=127.0.0.1:2525 and the sink dumps every message
    # to a JSONL file the password-reset spec reads to extract the single-use
    # token (scripts/smtp_sink.py, dev-only).
    SMTP_PID=""
    BACKEND_PID=""
    cleanup() {
        if [ -n "$BACKEND_PID" ]; then
            kill "$BACKEND_PID" 2>/dev/null || true
            wait "$BACKEND_PID" 2>/dev/null || true
        fi
        if [ -n "$SMTP_PID" ]; then
            kill "$SMTP_PID" 2>/dev/null || true
            wait "$SMTP_PID" 2>/dev/null || true
        fi
    }
    trap cleanup EXIT INT TERM
    rm -f /tmp/x-blog-smtp-sink.jsonl
    (cd backend/nova && exec .venv/bin/python scripts/smtp_sink.py --port 2525 --dump /tmp/x-blog-smtp-sink.jsonl) &
    SMTP_PID=$!
    VAPID_KEYS=$(cd backend/nova && .venv/bin/python -c 'import base64; from cryptography.hazmat.primitives.asymmetric import ec; k=ec.generate_private_key(ec.SECP256R1()); p=k.public_key().public_numbers(); print(base64.urlsafe_b64encode(b"\x04"+p.x.to_bytes(32,"big")+p.y.to_bytes(32,"big")).rstrip(b"=").decode()+" "+base64.urlsafe_b64encode(k.private_numbers().private_value.to_bytes(32,"big")).rstrip(b"=").decode())')
    VAPID_PUBLIC_KEY=${VAPID_KEYS% *}
    VAPID_PRIVATE_KEY=${VAPID_KEYS##* }
    (
        cd backend/nova
        exec env \
            APP_ENV=development \
            AUTO_APPROVE_READER_COMMENTS=false \
            RATE_LIMIT_AUTH_PER_MINUTE=1000 \
            RATE_LIMIT_REGISTER_PER_MINUTE=1000 \
            RATE_LIMIT_READ_PER_MINUTE=1000 \
            RATE_LIMIT_WRITE_PER_MINUTE=1000 \
            MAX_PUSH_SUBSCRIPTIONS_PER_SOURCE=1000 \
            TRUSTED_PROXIES='*' \
            SMTP_HOST=127.0.0.1 \
            SMTP_PORT=2525 \
            SMTP_FROM="blog@example.com" \
            SMTP_STARTTLS=false \
            SITE_URL="http://localhost:34567" \
            VAPID_PUBLIC_KEY="$VAPID_PUBLIC_KEY" \
            VAPID_PRIVATE_KEY="$VAPID_PRIVATE_KEY" \
            VAPID_SUBJECT="mailto:e2e@example.com" \
            .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 18888
    ) &
    BACKEND_PID=$!
    i=0
    while [ "$i" -lt 30 ]; do
        if curl -sf http://localhost:18888/health > /dev/null 2>&1; then
            break
        fi
        i=$((i + 1))
        sleep 1
    done
    if ! curl -sf http://localhost:18888/health > /dev/null 2>&1; then
        echo "Backend failed to start" >&2
        exit 1
    fi
    echo "Running e2e tests (Playwright builds and starts Nuxt preview on :34567)..."
    (cd frontend/aura && NUXT_SITE_URL="http://localhost:34567" NUXT_PUBLIC_SITE_URL="http://localhost:34567" pnpm test:e2e)
    echo "done"

# Run e2e tests against the production Nuxt build (alias for `e2e`)
e2e-nuxt: e2e

# Clean generated files
clean:
    rm -f backend/nova/*.db
    rm -rf frontend/aura/.output
    rm -rf frontend/aura/.nuxt
    rm -rf backend/nova/.pytest_cache
    rm -rf .ruff_cache backend/nova/.ruff_cache
    rm -rf frontend/aura/coverage

# Generate Alembic migration (auto-detect)
migration:
    cd backend/nova && uv run alembic revision --autogenerate -m "describe_your_change"

# Apply pending migrations
migrate:
    cd backend/nova && uv run alembic upgrade head

# Verify the alembic baseline builds a fresh SQLite DB with no model drift
# (mirrors CI: fresh DB + `alembic check`). Leaves no DB behind.
#
# Concurrency-safe: uses a unique per-invocation temp DB (mktemp) instead of a
# fixed `_mig_check.db`, so concurrent runs (e.g. the pre-push `ci-gate` hook
# and a parallel `just ci`) cannot corrupt each other's SQLite file. The
# exactly-once `trap ... EXIT` guarantee (EXIT fires even on command failure,
# unlike a trailing `rm`) means no scratch DB is ever left behind.
migrate-check:
    cd backend/nova && db="$(mktemp ._xblog_mig_check.XXXXXX.db)" && trap 'rm -f "$db"' EXIT && DATABASE_URL="sqlite:///$db" JWT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef uv run alembic upgrade head && DATABASE_URL="sqlite:///$db" JWT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef uv run alembic check

# Show migration history
migration-history:
    cd backend/nova && uv run alembic history

# Auto-fix markdown per .rumdl.toml (fails on unfixable violations)
rumdl:
    rumdl check --fix .

# Check (no fix) all markdown per .rumdl.toml — mirrors CI
rumdl-check:
    rumdl check .

# Validate the host reverse-proxy config (skipped by nothing: install with
# `mise u -g caddy`); a broken Caddyfile otherwise only fails on the server.
caddy-check:
    #!/bin/sh
    set -eu
    if ! command -v caddy >/dev/null 2>&1; then
        echo "caddy not found — install it with: mise u -g caddy" >&2
        exit 1
    fi
    caddy validate --config infra/caddy/Caddyfile --adapter caddyfile
    adapted="$(mktemp)"
    trap 'rm -f "$adapted"' EXIT
    caddy adapt --config infra/caddy/Caddyfile --adapter caddyfile > "$adapted" 2>/dev/null
    python3 infra/caddy/check_routes.py "$adapted"

# Show help
default:
    @just --list
