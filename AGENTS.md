# AGENTS.md

Engineering conventions for X-Blog — the working knowledge a landed agent needs
to be productive. The authoritative doc map is [`docs/README.md`](docs/README.md);
workflow notes live in `docs/agents/` (`issue-tracker.md`, `triage-labels.md`,
`domain.md`). Link to those docs instead of copying long-lived facts here.

## Repo layout & commands

- `backend/nova` — FastAPI + SQLAlchemy 2 backend (Python 3.15, `uv`); `app/`,
  `tests/`, `migrations/`.
- `frontend/aura` — Nuxt 4 + Vue frontend (`pnpm`); `app/`, `components/`,
  `composables/`, `server/`, `tests/`, `e2e/`, `public/sw.js`.
- `infra` — Caddy/Prometheus/Grafana files that tools don't discover by path;
  see `infra/README.md` for what must stay outside.
- Architecture: `docs/architecture.md`. CI/workflows/Docker: `docs/ci.md`.
  Deployment: `docs/deployment.md` / `docs/deployment-oracle.md`. Security:
  `docs/security.md`. Contracts: `docs/backup.md`,
  `docs/markdown-frontmatter.md`. Releases: `docs/RELEASING.md`.

Canonical commands live in the root `justfile` (`just --list`). Main entry points:

- Dev: `just install`, `just hooks`, `just backend` (:18888), `just nuxt`
  (:34567), `just dev`, `just init-db` (admin/admin123), `just worker`,
  `just valkey` / `just test-valkey`
- Gates: `just test-backend`, `just test-backend-postgres <N>`, `just test-nuxt`,
  `just lint`, `just fmt-check`, `just fix`, `just typecheck`,
  `just frontend-typecheck`, `just e2e`, `just audit`, `just ci`, `just ci-full`
- Contracts/db: `just openapi` / `just gen-api`, `just api-check`, `just migrate`,
  `just migrate-check`, `just migration`

Gotchas:

- `just test-backend` enforces the 80% app-coverage gate
  (`.coveragerc.toml`); never weaken or skip gates/tests to pass.
- `ty`, `ruff`, and `rumdl` are global `uv tool` installs; `caddy` is a global
  `mise` tool. Each backend tool owns its config file (`pytest.toml`,
  `.coveragerc.toml`, `ty.toml`, `ruff.toml`); `pyproject.toml` is packaging
  metadata and dependencies only.
- `just test-backend-postgres <N>` gives each xdist worker its own schema and
  runs `--no-cov` (coverage belongs to the SQLite run); default workers 8 to
  avoid exhausting PostgreSQL `max_connections`.

## Git / commit conventions

- Minimal, self-contained commits; small related changes may be combined.
- Subject `type(scope): subject` (`fix`, `feat`, `test`, `chore`); body is a
  concise bullet list of what and why per bullet.
- Never weaken tests, lower thresholds, or use `--no-verify`; keep `main`
  linear (no merge commits).

## Architecture invariants & gotchas

- **ORM objects detach across Sessions.** Cross-session caches/reads store
  serialized dicts, never live ORM objects (see `list_posts` `model_dump`).
- **SQLite tests enable FK pragma** (`PRAGMA foreign_keys=ON`); production is
  PostgreSQL and parity is checked by `just test-backend-postgres`.
- **Shared state is Valkey-backed with in-process fallback.** `VALKEY_URL`
  connects `app/infra/valkey.py`; limiter/pubsub trip a 30s breaker; local
  caches and per-worker buckets keep working offline. Invalidation messages name the
  smallest namespace set (`posts`, `counters`, `feeds`, `series`, `categories`,
  `tags`, `upload_refs`, `search`); add new clear paths to that mapping instead
  of clearing everything.
- **XFF trust is per deployment.** The limiter reads the leftmost
  `X-Forwarded-For` only when the peer is a trusted proxy; don't assume it.
- **Periodic work runs in the Procrastinate worker** (`python -m app.worker`):
  scheduled-post sweep, Monday weekly digest and monthly reading recap
  (`WEEKLY_DIGEST_TIMEZONE`, default `Asia/Shanghai`), plus default-off WebSub
  publishing when configured. Never add an in-process timer to uvicorn. Worker
  deletes successful jobs and leaves failed jobs; it only applies its schema
  when job tables are absent.
- **Service-worker cache name sync.** `public/sw.js` constants must match their
  consumers: `OFFLINE_CACHE_NAME` (`xblog-offline-v2`) ↔
  `OFFLINE_RUNTIME_CACHE_NAME` in `composables/useOfflinePosts.ts`;
  `BOOKMARKS_CACHE_NAME` (`xblog-bookmarks-v1`) ↔ `OFFLINE_BOOKMARKS_CACHE` in
  `composables/useOfflineBookmarks.ts`; `OFFLINE_POSTS_CACHE_NAME`
  (`xblog-offline-posts-v1`) ↔ `OFFLINE_POSTS_CACHE_NAME` in
  `composables/useOfflinePosts.ts`; `OFFLINE_FALLBACK_CACHE_NAME`
  (`xblog-offline-fallback-v1`) is service-worker-only.
- **FastAPI parameters use `Annotated`.** No `Depends`/`Query`/`Path`/`File`
  defaults; Ruff `FAST002` enforces this. Pydantic `Field` metadata is separate.
  Use `response_model` for published OpenAPI shapes.
- **API types are generated.** `just gen-api` exports OpenAPI and regenerates
  `frontend/aura/api/generated/schema.d.ts`; run `just api-check` after route or
  schema changes. Raw-dict routes need a `response_model` before the frontend
  aliases their payload.
- **Supply chain is enforced in CI.** Renovate uses `minimumReleaseAge: "1 day"`
  and freezes the TypeScript/`@vue/content-mapper` preview pair. CI runs
  actionlint, Trivy lockfile/image scans, and SBOM; `just audit` runs against
  the public registry and is not part of hermetic `just ci`.
- **Empty paginated sets return `total_pages = 0`.**

## Testing expectations

- Backend: `just test-backend` runs the coverage-gated suite; PostgreSQL
  parity via `just test-backend-postgres`. The shared `client` fixture provides
  FastAPI lifespan dependencies without re-running startup.
- Live Valkey tests skip unless `VALKEY_URL` is set; locally run `just valkey`
  and `just test-valkey`.
- Frontend: `just test-nuxt` (`vp test --coverage`) with coverage always on;
  gate also runs `pnpm check` and `pnpm typecheck`. Toolchain is Vite+ (`vp`);
  tool versions live once in the `catalog:` block of
  `frontend/aura/pnpm-workspace.yaml` and are referenced as `"catalog:"`.
- Follow Vite+ shapes: tests import from `vite-plus/test`, never `vitest`.
  Keep existing specs on `~/pages/…`, `~~/api/…`, `~~/composables/…` imports;
  sibling imports stay relative.
- Type checking uses TypeScript + `@vue/content-mapper` via
  `tsc --runExternalCode --noEmit -p tsconfig.typecheck.json`, not `vue-tsc`.
  Keep the preview pair pinned together (exact pins in `package.json`).
- Oxlint's type-aware backend stays disabled: it misses Nuxt aliases and
  never checks `.vue`; the content mapper covers `.vue` files. Oxlint lints
  `.vue` `<script>` only, not templates.
- Service worker logic is tested by loading `public/sw.js` in a fake `self`
  scope in vitest; extend `tests/sw.spec.ts` instead of browser-testing the SW.
- E2E uses Playwright's own webServer; never start a second Nuxt server.

## Preferred delivery pattern

Land one cohesive vertical slice — backend + frontend + tests + docs —
testable end-to-end, even when a single commit grows large. The PWA offline
reading slice (manifest/icons, `public/sw.js` cache,
`useOfflineBookmarks`, unit + e2e coverage) is the reference shape.
