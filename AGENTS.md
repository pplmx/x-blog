# AGENTS.md

Engineering conventions for X-Blog — the working knowledge a landed agent needs
to be productive. Workflow notes live in `docs/agents/` (`issue-tracker.md`,
`triage-labels.md`, `domain.md`); do not duplicate or contradict them.

## Repo layout & run commands

Monorepo with two apps:

- `backend/nova` — Nova, the FastAPI + SQLAlchemy 2 backend (Python 3.14,
  managed via `uv`). Source in `app/`; tests in `tests/`; Alembic migrations in
  `migrations/`.
- `frontend/aura` — Aura, the Nuxt 4 + Vue frontend (pnpm). App in `app/`, e2e
  in `e2e/`, unit tests in `tests/`, static assets in `public/` (service worker
  lives at `public/sw.js`).
- `infra` — deployment-side files that nothing discovers by path: the host
  reverse proxy config (`caddy/Caddyfile`). Its `README.md` lists what must stay
  outside (workflows, justfile, compose file, Dockerfiles, per-tool configs)
  because moving those breaks discovery rather than tidying the tree.

CI action pinning and workflow/Docker rationale live in `docs/ci.md`.

All canonical commands go through `just` (see the root `justfile`):

| Command                            | Meaning / gotchas                                                                                                                                                                                                                                                                                                                                                                                                             |
| ---------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `just install`                     | `cd backend/nova && uv sync`; also installs git hooks                                                                                                                                                                                                                                                                                                                                                                         |
| `just backend`                     | uvicorn dev server on :18888 (`APP_ENV=development`)                                                                                                                                                                                                                                                                                                                                                                          |
| `just worker`                      | Procrastinate periodic worker (`python -m app.worker`); PostgreSQL-only, applies its own job schema on first start                                                                                                                                                                                                                                                                                                            |
| `just valkey` / `just test-valkey` | local Valkey on :6380 / live integration tests against it (CI runs the same tests with a `valkey:9-alpine` service)                                                                                                                                                                                                                                                                                                           |
| `just nuxt`                        | Nuxt dev server on :34567 (Windows: run the two in separate terminals)                                                                                                                                                                                                                                                                                                                                                        |
| `just init-db`                     | seeds dev DB with sample data (admin/admin123)                                                                                                                                                                                                                                                                                                                                                                                |
| `just test-backend`                | `uv run pytest -n <min(cpu,8)> --cov-fail-under=80` — **enforces the 80% app-coverage gate; the suite fails if coverage drops below it**                                                                                                                                                                                                                                                                                      |
| `just test-backend-seq`            | sequential pytest (debug)                                                                                                                                                                                                                                                                                                                                                                                                     |
| `just test-backend-postgres <N>`   | pytest against a real PostgreSQL (`TEST_DATABASE_URL`); conftest gives each xdist worker its own schema. Workers default to 8, not `-n auto` (auto can exceed the server's `max_connections`)                                                                                                                                                                                                                                 |
| `just test-nuxt`                   | `pnpm test:coverage` (`vp test --coverage`) — coverage is always on: the provider must match the vitest vite-plus bundles, and a plain `pnpm test` would never check that                                                                                                                                                                                                                                                     |
| `just lint` / `just fmt-check`     | `ruff check .` (strict, no `--fix`) + `vp lint` + `rumdl check .` / `ruff format --check .` + `vp check` (Oxfmt **and** Oxlint in one pass) + `rumdl check .` — use `just fix` (`ruff --fix`, `vp check --fix`) for auto-fix. Because the frontend half is `vp check`, `just fmt-check` lints too, which is why `just ci` no longer runs `lint` separately.                                                                   |
| `just typecheck`                   | `ty` (Astral type checker, global `uv tool`; config in `backend/nova/ty.toml`, runs on `app/` only)                                                                                                                                                                                                                                                                                                                           |
| `just ci`                          | **`ci: fmt-check typecheck frontend-typecheck api-check migrate-check caddy-check test frontend-build`** — the hermetic local CI gate (format+lint, backend `ty` + frontend `tsc`/content-mapper type checks, OpenAPI drift, alembic drift check, Caddyfile validation, backend+frontend tests, Nuxt build). Remote `uv audit` + `pnpm audit` run in CI; use `just ci-full` locally when online; it also runs Playwright e2e. |
| `just openapi` / `just gen-api`    | export the backend OpenAPI JSON / regenerate `frontend/aura/api/generated/schema.d.ts`; run after any route, request model, or response model change                                                                                                                                                                                                                                                                          |
| `just api-check`                   | part of `just ci`: re-exports and regenerates in a temp dir, then diffs both artifacts; a stale schema or generated type fails the gate                                                                                                                                                                                                                                                                                       |
| `just e2e`                         | Playwright against a production Nuxt build served by `nuxt preview` (the config builds first, then starts backend + preview). Do NOT start a second Nuxt — it poisons the module cache and causes `nuxt.lock` conflicts                                                                                                                                                                                                       |
| `just migration` / `just migrate`  | `alembic revision --autogenerate` / `alembic upgrade head`                                                                                                                                                                                                                                                                                                                                                                    |

Gotchas:

- **The coverage gate is enforced** — `--cov-fail-under=80` is in the recipe;
  `source`/`report`/`exclude_lines` live in `backend/nova/.coveragerc.toml`.
  Both local run and CI enforce the same 80% bar. Never weaken or skip it to
  make the suite pass.
- ty, ruff, format, and coverage must **all** pass — they are non-optional
  gates, not suggestions. `ty`, `ruff`, and `rumdl` are **global `uv tool`
  installs** (set up by `just hooks`), not project dependencies. `caddy` is a
  **global mise tool** (`mise u -g caddy`) that `just caddy-check` — part of
  `just ci` — needs to validate `infra/caddy/Caddyfile`.
- Each tool owns one config file under `backend/nova/`: `pytest.toml` (pytest,
  including `addopts = ["--cov"]`, which is what makes every local test run
  measure coverage), `.coveragerc.toml` (coverage), `ty.toml` (ty), and
  `ruff.toml` (ruff lint/format — the nearest config, so it governs every run
  started inside the backend). `pyproject.toml` holds packaging metadata and
  dependencies only; put new tool settings in the tool's own file.

## Git / commit conventions

- **Minimal, complete commits.** Each commit is a self-contained unit of work;
  very small related changes may be combined into one commit. No giant
  interleaved dumps.
- Each commit has a **concise subject** followed by a **bulleted body** that
  lists each distinct change clearly and concisely (what and why per bullet).
- Convention: `type(scope): subject`. Types seen: `fix`, `feat`, `test`,
  `chore`. Examples:
    - `fix(export): type CSV row param covariantly (Sequence) to satisfy ty`
    - `feat(frontend): offline reading for bookmarked posts via service worker`

## Architecture invariants & gotchas

Hard-won rules — respect them or you'll reintroduce known bugs:

- **ORM objects detach across Sessions.** A SQLAlchemy object belongs to the
  Session that loaded it; once that Session closes the object detaches. Any
  cross-session read/cache must therefore store **serialized dicts, never live
  ORM objects** (see `posts.py` `list_posts`: it does `model_dump(mode="json")`
  into `posts_list_cache` precisely so no ORM object survives the per-request
  Session).
- **SQLite dev DB runs with FK pragma enabled in tests** (`PRAGMA foreign_keys=ON`
  in `tests/conftest.py`) so FK behaviour matches PostgreSQL semantics. Keep
  tests that rely on FK enforcement under this pragma; the real deployment
  dialect is PostgreSQL and CI/dialect parity is checked via
  `just test-backend-postgres`.
- **Shared state is Valkey-backed, with an in-process fallback.** Setting
  `VALKEY_URL` connects the async client (`app/valkey.py`), publishes cache
  invalidation messages on `xblog:cache:invalidate`, and enforces per-route
  limits through the async `app/rate_limit.py` dependency. Slowapi stays on
  `MemoryStorage` as the per-worker backstop, so no synchronous Redis call
  runs on the event loop. Both the limiter and the pub/sub supervisor trip a
  30-second circuit breaker on transport errors; `VALKEY_RECONNECT_SECONDS`
  (default 5) controls how soon a Valkey that was down at startup is picked up
  again. Unset/unreachable Valkey keeps the local caches and per-worker buckets
  (limits multiplied per IP); cache invalidation messages name the smallest
  set to evict (`posts`, `counters`, `feeds`, `series`, `categories`, `tags`,
  `upload_refs`). Add new cache clear paths to that mapping rather than
  clearing everything.
- **`X-Forwarded-For` trust must be configured per deployment.** The rate
  limiter's `get_remote_address` reads the leftmost XFF entry (per RFC 7239)
  only when a trusted proxy is present; it falls back to the peer when there is
  no such header. Trusting XFF is a deployment concern — don't assume it.
- **Periodic work runs in a separate Procrastinate worker.** `app/tasks.py`
  registers a one-minute scheduled-post fan-out sweep and the Monday 08:00
  weekly digest (`WEEKLY_DIGEST_TIMEZONE`, default `Asia/Shanghai`); the
  `worker` compose service runs `python -m app.worker`. Do not add an
  in-process timer to uvicorn: multiple workers would each fire it. The
  scheduled-post sweep keeps the public-read fire-on-read fallback for
  deployments without a worker; the digest's Postgres advisory lock makes a
  periodic run and a manual `send-weekly` safe to overlap. The worker deletes
  successful jobs (`delete_jobs="successful"`) so the one-minute tick cannot
  grow the job table indefinitely; failed jobs stay for inspection. Compose's
  worker healthcheck reads the Procrastinate heartbeat table, and the worker
  only applies its schema when the job tables are absent (a re-apply raises
  `DuplicateObject`).
- **Service-worker cache-name sync (offline features).** The cache name lives
  in `public/sw.js` (`BOOKMARKS_CACHE_NAME = "xblog-bookmarks-v1"`) AND in
  `frontend/aura/composables/useOfflineBookmarks.ts`
  (`OFFLINE_BOOKMARKS_CACHE`). **Keep the two in sync** — the page JS opens the
  exact cache the SW writes.
- **Route dependencies use `Annotated`.** Declare them as
  `param: Annotated[T, Depends(...)]` with no default; FastAPI 0.166 rejects
  `Annotated` plus a `Depends` default. The same applies to `Query`, `Path`,
  `File`, and other FastAPI parameter functions: put the metadata in
  `Annotated` and leave the default value (if any) on the parameter. Ruff's
  `FAST` rules enforce this (`FAST002`), so `B008` no longer needs a global
  ignore. Keep dependency parameters before defaulted query/body parameters so
  the signature stays valid. Pydantic `Annotated[..., Field/Query/Path(...)]`
  metadata is separate. Use `response_model` when a response needs a published
  OpenAPI shape; `Annotated` does not replace it for raw-dict or narrowed
  response payloads.
- **API payload types are generated, not hand-written.** `backend/nova/scripts/export_openapi.py`
  writes `frontend/aura/api/openapi.json`; `just gen-api` runs openapi-typescript
  into `api/generated/schema.d.ts`. `frontend/aura/api/contracts/shared.ts`
  exposes the shared aliases (`PostList`, `Comment`, `PaginationInfo`, …) and
  feature modules alias their payloads with `Schema<"…">`. The generator builds
  TypeScript ASTs through the JS compiler API, so it runs in a scoped
  `pnpm dlx` with TypeScript 6; the app itself stays on native TypeScript 7.
  Regenerate after changing a route or Pydantic model, then run `just api-check`.
  A route that returns a raw dict still produces an empty OpenAPI response; add
  a `response_model` there before aliasing that payload in the frontend. The
  dashboard's views/follows/searches/comments analytics routes are covered too.
- **Supply chain is automated, not remembered.** `.github/renovate.json5`
  uses Renovate's recommended defaults, with one deliberate exception: the
  TypeScript 7.1 / `@vue/content-mapper` preview pair is frozen (move them
  together by hand). CI's `security` job lints the workflows with actionlint,
  validates the Renovate config, runs Trivy over the lockfiles
  (HIGH/CRITICAL, fixed-only), and uploads a CycloneDX SBOM; the Docker-build
  job also scans both built images' OS packages. `just audit` runs `uv audit`
  plus `pnpm audit` against the public registry (the local mirror has no audit
  endpoint); it is deliberately not part of the hermetic pre-push `just ci`,
  because OSV availability is an external dependency. CI still enforces it.
- **Empty paginated sets return `total_pages = 0`** (`(total + limit - 1) // limit`
  with total 0 → 0). This is accepted convention; the frontend guards against
  it. Don't change it to 1.

## Testing expectations

- **Backend:** `pytest -n auto` enforces an **80% app-coverage gate** on the
  full suite (`source = ["app"]`). Dialect parity verified by running the suite
  against PostgreSQL. Never delete or weaken tests to make the suite pass.
  The shared `client` fixture initializes FastAPI's lifespan-dependency layer
  (`app.router._lifespan_dependencies`) through `asgi-lifespan` with the app
  exposed on `scope["app"]`, then restores the production lifespan; routes using
  `Depends(..., scope="lifespan")` therefore work without re-running startup
  (migrations, Sentry, Valkey) for every test.
- **Live Valkey tests:** `tests/test_valkey_integration.py` is skipped unless
  `VALKEY_URL` is set. CI's `valkey-integration` job starts `valkey:9-alpine`;
  locally run `just valkey` in one terminal and `just test-valkey` in another
  (defaults to `redis://127.0.0.1:6380/0`).
- **Frontend unit tests:** `just test-nuxt` (`pnpm test:coverage` → `vp test
  --coverage`, Vitest 5 bundled with Vite+). Coverage is on in the gate on
  purpose: `vite-plus` asserts that `@vitest/coverage-v8` matches the vitest it
  bundles. Run `pnpm check` (`vp check`: Oxfmt format + Oxlint lint in one
  pass) and `pnpm typecheck` (native `tsc` + `@vue/content-mapper`) as part of the
  gate. The frontend toolchain is **Vite+** (`vite-plus`, the unified `vp` CLI) as the
  outer command: `vp` manages the package manager (`vp install`) and owns
  `test`/`lint`/`check`/`fmt`. Nuxt-owned commands (`build`, `dev`, `generate`,
  `preview`, `prepare`) are exposed as leaf scripts (`nuxt:*`) and reached
  through `vp run` (`pnpm build` → `vp run nuxt:build` → `nuxt build`); the Nitro/SSR
  build stays Nuxt's. `typecheck` is the exception: it is a direct
  `tsc --runExternalCode` command, not a `nuxt` subcommand. Config lives in one standalone `vite.config.ts` (Nuxt's build stays
  in `nuxt.config.ts`). Oxlint lints `.vue` `<script>` only — it does **not** lint Vue
  templates (accepted tradeoff of the Biome→Oxlint switch). Dev/build/test scripts live
  in `package.json`; CI runs `pnpm check`, `pnpm typecheck`, `pnpm build`,
  `pnpm test --coverage`.
- **Follow the Vite+ shapes, not a hand-rolled equivalent.** Tests import from
  `vite-plus/test` (never `vitest`) — that is what the bundled runner is, and
  what `vp migrate` rewrites. Toolchain versions live once in the `catalog:`
  block of `frontend/aura/pnpm-workspace.yaml`
  (`vite: npm:@voidzero-dev/vite-plus-core@8.4.2000`, `vitest`, `vite-plus`,
  `@vitest/coverage-v8`), referenced as `"catalog:"` from `package.json` and
  from the `vite@*` / `vitest@*` overrides; bump a tool by editing the catalog
  line only. `peerDependencyRules.allowAny: [vitest]` keeps Nuxt plugins that
  peer-declare `vitest` from pulling a second copy. `pnpm install` stays the
  bootstrap (the `vp` binary lives in `node_modules`; the docs sanction
  `pnpm exec vp …`), and `vp install` is the entry point once it exists.
- **Import paths.** Nuxt owns three aliases — `~/` and `@/` for `app/`, `~~/`
  for the project root — and `frontend/aura/vite.config.ts` mirrors them under
  `resolve.alias` so `vp test` resolves the same specifiers. Specs import app
  code as `~/pages/…`, `~~/api/…`, `~~/composables/…`, never as `../../app/…`:
  depth-coded paths break as soon as a spec moves, and a `../../../` climb hides
  which layer is under test. Sibling imports inside one directory stay relative.
- **TypeScript is 7.1 + the Vue content mapper, not `vue-tsc`.** The type gate
  is `tsc --runExternalCode --noEmit -p tsconfig.typecheck.json`: the native TS
  compiler checks `.vue` files through `@vue/content-mapper`, which turns each
  SFC into the TypeScript it consumes. Script and template errors are both
  caught without `vue-tsc` patching compiler internals. Pin TypeScript exactly
  (`7.1.1-rc` until 7.1 ships stable) and the mapper exactly
  (`4.0.0-alpha.12`): both are pre-release, so `pnpm up --latest` must not move
  them. `tsconfig.typecheck.json` extends the generated `.nuxt/tsconfig.json` and
  carries the mapper options; Nuxt's top-level `vueCompilerOptions` is not read
  by the mapper. The v3 `vue-router/volar/sfc-route-blocks` plugin is
  incompatible with the v4 IR plugin API and is omitted (no `<route>` blocks in
  this repo). Do not add `vue-tsc` back — it requires TS 6 and conflicts with
  the top-level TS 7.1 the mapper resolves. Editor support needs the TypeScript
  Native Preview extension (`js/ts.experimental.useTsgo`); the workspace
  `.vscode/settings.json` points `js/ts.customConfigFileName` at
  `tsconfig.typecheck.json` so the editor reads the mapper config instead of
  the default `tsconfig.json`. The CLI gate does not need the extension.
- **No `typeAware`/`typeCheck` in `vp check`, measured, not assumed.** Oxlint's
  TypeScript 7 backend (`tsrs` 7.1.0-beta in Vite+ 1.7.0, `tsgolint` before it)
  is fast but blind to this project: on `vp check` with both flags on it
  reported 746 diagnostics in 194 of 462 files in 0.8 s, of which 293 were
  `TS2307 Cannot find module '~~/…'`, 58 `TS2304 Cannot find name 'useFetch'`,
  29 `TS2593 beforeEach` — the Nuxt aliases and auto-import globals simply do
  not resolve. Passing `--tsconfig .nuxt/tsconfig.app.json` (or a hand-written
  tsconfig whose `paths` plain `tsc` resolves) changes nothing, so it is not a
  config mistake we can fix. Worse, it never type-checks `.vue` at all: the
  same `const bad: number = "…"` yields `TS2322` in a `.ts` file and silence in
  an SFC, and 31.5 k of the ~42 k app-side lines live in `.vue`. The content
  mapper (`pnpm typecheck`, ~4–7 s) covers those files; Oxlint's type-aware
  backend stays disabled.
- **Service-worker behaviour** is tested by loading `public/sw.js` in a **fake
  `self` scope** inside vitest (`frontend/aura/tests/sw.spec.ts`), exercising
  its pure helpers with a stubbed CacheStorage. When you change `sw.js`, extend
  the sw.spec harness — don't test the SW through the browser.
- **E2E:** Playwright (`just e2e`) against a live Nuxt dev server started by
  Playwright's own webServer; do not start a second one.
- Never delete tests, weaken assertions, lower thresholds, comment out failing
  cases, or adjust quality bars to manufacture a passing suite. If something
  only passes after such a change, find and fix the real root cause (or mark
  the associated hypothesis refuted with evidence).

## Recent feature work pointer (preferred delivery pattern)

The **installable PWA + offline reading of saved posts** vertical slice was
delivered end-to-end as the reference pattern for how user-visible features
land here:

- Web app manifest + generated 192/512 icons + `theme-color` wired into the app
  head (`manifest.webmanifest`, `nuxt.config.ts`) for "Add to Home Screen".
- A **bounded offline cache** in `public/sw.js` (network-first with offline
  fallback; the bookmarks cache is proactively populated from the saved set),
  gated by `isCacheablePath` (excludes `/api`, `/admin`, `/rss`, `/feed.xml`,
  `/sitemap.xml`) and a `message` API (`offline-precache` / `offline-unbookmark`).
- `useOfflineBookmarks` composable bridging `/bookmarks` to the SW cache
  (precache/prune + a per-row **"available offline" badge** from real cache
  state).
- Tested at every level: 5 new `sw.spec.ts` unit cases (fake-`self` harness) +
  2 new Playwright e2e specs.

Pattern to imitate: **one cohesive vertical slice** — backend + frontend +
unit/e2e tests + docs landed together so it is testable end-to-end, even when
that pushes a single commit past the usual 300-line diff budget (the offline
commit documents exactly why).
