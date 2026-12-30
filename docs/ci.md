# CI and local gate notes

Workflow files stay readable by keeping only short, non-obvious notes inline.
The reasoning behind those notes lives here.

## Why actions use release tags

GitHub Actions are referenced by readable release tags rather than commit
SHAs. This makes the workflow easy to inspect and keeps the exact action
release visible without cross-referencing a digest.

Tags are mutable: if a release is withdrawn, moved, or compromised, the
workflow follows that ref on the next run. That is the deliberate trade-off:
the tag is also the version audit surface. Renovate uses
`config:recommended` and updates these refs through its normal PR flow.
Renovate's `minimumReleaseAge` is set to `1 day` so dependency PRs respect
pnpm's 24-hour release-age policy rather than failing at install time.
If the project later needs immutable supply-chain pins, switch the refs back
to commit SHAs and re-enable `helpers:pinGitHubActionDigests`.

## Workflow notes

- Shared setup steps are YAML anchors on their first use in `test.yml`; later
  jobs alias the same step mappings. GitHub Actions supports anchors and
  aliases, so the workflow stays in one file. Composite actions are the
  cross-file option, and reusable workflows are for whole jobs.
- Python, pnpm, and Node versions come from project manifests:
  `setup-python` reads `requires-python`, `pnpm/action-setup` reads
  `packageManager`, and `setup-node` reads `engines.node`. Both manifests are
  inside their Docker build contexts, so the same pnpm version also drives the
  frontend image.
- uv is pinned to 0.14.0 in both CI (`setup-uv`'s `version` input) and the
  backend image (`ghcr.io/astral-sh/uv:0.14.0`), so local and CI resolution use
  the same tool version; `uv.lock` remains the dependency contract.
- CI installs frozen (`uv sync --frozen`, `pnpm install --frozen-lockfile`);
  `just ci` starts with `lock-check` so a manifest/lock mismatch cannot pass
  locally while the runner silently re-resolves it.
- `uv audit` in CI and `just audit` pass
  `--ignore-until-fixed GHSA-rr9w-vmjp-9cg9` because Pillow 13.1.0 (the
  ImageMath fix) is not released yet; the flag automatically re-enables the
  advisory gate once a fixed release exists, while any other advisory still
  fails. The backend never imports ImageMath and rejects TIFF uploads.
- `just fmt-check` (and the `just ci` gate) runs backend `ruff check .` plus
  `ruff format --check .`, frontend `pnpm check`, and `rumdl check .`; this
  matches CI's combined lint/format step without duplicating it.
- The Docker base image tags track floating `node:26-alpine` and
  `python:3.15-slim-trixie` lines because `FROM` cannot read a project
  manifest; rebuilds pick up patch releases without manifest churn.
- Ruff, ty, and rumdl are invoked ephemerally (`uvx`) because they are global
  tools, not project dependencies. Run them from the directory that owns their
  config (`backend/nova` or the repo root for rumdl). CI pins the exact tool
  versions (`uvx ruff==0.17.8`, `uvx ty==1.5.0`, `uvx rumdl==0.4.5`) to match
  `.pre-commit-config.yaml` and `just hooks` (`uv tool install pkg==version`),
  so local and CI gates run the same binaries.
- The PostgreSQL job is the deployment-dialect gate. It exists because SQLite
  does not exercise tsvector, advisory locks, or the naive-UTC/String(N)
  behavior. It runs `uv sync --frozen` first (same locked environment as the
  SQLite job), and `tests/conftest.py` gives each xdist worker its own schema,
  so the configured worker count is safe and bounded. Coverage is enforced once
  by the SQLite `backend-test` job; this parity job runs `--no-cov` so the same
  backend suite is not traced and combined a second time.
- CI starts ephemeral PostgreSQL containers with `fsync=off`,
  `synchronous_commit=off`, and `full_page_writes=off` (disposable job data) to
  cut disk latency; `backend-test` and `backend-test-postgres` use `-n 4` to
  match the 4-vCPU `ubuntu-latest` runner instead of oversubscribing it. Local
  `just` recipes keep their own worker defaults.
- `frontend-test` uploads the Nitro `.output` artifact and `e2e-test` downloads
  it, setting `E2E_PREBUILT=1` so Playwright only runs `pnpm preview --port 34567`
  instead of rebuilding Nuxt. `just e2e` without the env var still builds first.
  Playwright's `reuseExistingServer` behavior is unchanged.
- The frontend job also runs `just icon-check` and `just api-check` after
  installing the frozen backend/frontend environments, catching offline icon
  subset, OpenAPI, or generated-TypeScript drift even when only backend code
  changed. `openapi-typescript` and its isolated TypeScript 6 compiler live in
  the locked `frontend/aura/api-gen` workspace package, so code generation
  never falls back to `pnpm dlx` network resolution.
- Lockfile vulnerability gates are the native ecosystem audits: `uv audit` in
  `backend-test` (with the documented `--ignore-until-fixed` advisory) and
  `pnpm audit --audit-level high` in `frontend-test`. The `security` job keeps
  Trivy for CycloneDX SBOM generation only; the duplicate Trivy filesystem
  vulnerability scan was removed because it re-scanned the same lockfiles while
  image scans in `docker-build` cover runtime OS packages. `deploy.yml` scans
  each freshly rebuilt backend/frontend digest before the deploy job can run,
  so the exact images shipped to production are gated too. No HIGH/CRITICAL
  gate was dropped: both native audits still fail the workflow, and image scans
  still gate the shipped artifacts.
- E2E matches `just e2e`: it starts `scripts/smtp_sink.py` in the background,
  generates a throwaway VAPID keypair, trusts `X-Forwarded-For`, raises the
  read/write limits, sets `SITE_URL` to `http://localhost:34567` alongside the
  frontend `NUXT_SITE_URL`/`NUXT_PUBLIC_SITE_URL`, and polls `/health` after
  starting uvicorn. CI runs the backend against the PostgreSQL service (local
  `just e2e` defaults to SQLite); the SMTP sink lets the password-reset journey
  run instead of skipping. These are test-harness details, not production
  defaults.
- `docker-build` builds and scans both images even when deployment credentials
  are absent; the Dockerfile and its OS packages are part of the change surface.
  Both Dockerfiles split the runtime OS/venv layer into `runtime-base` (backend)
  and `runner-base` (frontend). CI rebuilds only those base stages with
  `pull: true` and `no-cache-filters`, so OS security updates are refreshed and
  scanned by Trivy without reinstalling them for every application build; the
  `production`/`runner` stages then reuse the cached base from GHA and only copy
  application sources or Nitro output. `deploy.yml` uses the same stages,
  settings, and cache scopes (`backend`/`frontend`) so production images refresh
  the same way.
  It then boots the composed stack with the freshly loaded images and probes
  backend health/root, the frontend root and `/healthz`, Nuxt-served `/api/og` and `/api/cover`
  images, and then runs the real authenticated flows through the Nuxt proxy:
  seeds an admin with `app.init_admin`, registers a reader, uploads a valid PNG
  via media upload plus reader/admin avatar endpoints, fetches every stored URL,
  logs a real search, flushes Valkey so the preliminary request cannot mask a
  failed L2 warm, runs `scripts/warm_search_cache.py` against Valkey (asserting
  at least one term was warmed and keys exist), force-recreates the backend
  container, and re-fetches uploads/avatars to prove named-volume persistence.
  This catches runtime/CMD/volume/dependency failures that an image scan cannot
  see.
- The `security` job validates `docker-compose.yml` and
  `infra/caddy/Caddyfile`, adapts the Caddyfile to assert `/api/og*` and
  `/api/cover*` precede `/api/*`, `/preview` precedes the catch-all, and the
  `/docs`/`/redoc`/`/openapi.json` 404 route precedes the catch-all, and
  uploads a CycloneDX SBOM.
- `deploy` builds the arm64 backend/frontend images with `provenance: true` and
  `sbom: true`, so GHCR receives BuildKit provenance and SPDX SBOM attestations
  alongside each pushed digest; the deploy job runs the digest outputs rather
  than mutable tags. Inspect them with
  `docker buildx imagetools inspect ghcr.io/<owner>/<repo>/<component>@sha256:<digest>`
  (or `cosign verify-attestation` when cosign is available).
- Keep `NUXT_PROXY_TARGET` pointed at the backend port for Playwright while the
  browser stays same-origin on the Nuxt server.

## Pre-commit / local hooks

- The EOF hook must not add a newline to Playwright snapshot files.
- `check-yaml` skips `pnpm-lock.yaml` because pnpm writes it as multi-document
  YAML.
- ty's hook keeps `--python .venv` explicit because prek's sandbox sets
  `VIRTUAL_ENV` to its own environment, which hides FastAPI/SQLAlchemy.
- The `uv-lock` hook is pinned by `uv-pre-commit`, so lock regeneration is
  reproducible and independent of the host's `uv`. CI's
  `uv lock --check` runs the current `uv` against the committed lockfile to
  catch a lock the newer resolver cannot reproduce.
- The pre-push `ci-gate` checks the whole repo, so `pass_filenames: false`
  prevents prek from launching one full CI run per changed-file batch.
- The frontend pre-commit hook runs `pnpm check` (vp check: Oxfmt + Oxlint), so
  formatting drift is caught before commit just like `just fmt-check`.
- The rumdl pre-commit hook runs `rumdl` (check with `--fix`) only; the
  redundant `rumdl-fmt` hook was removed so unfixable lint violations fail the
  hook instead of being formatted over. `just rumdl` and `just fix` likewise
  use `rumdl check --fix .`.
- Tool versions are pinned in three places and kept in sync: pre-commit `rev`s
  (ruff `v0.17.8`, ty `v1.5.0`, rumdl `v0.4.5`), CI `uvx pkg==version`
  invocations, and `just hooks` (`uv tool install pkg==version`). Bump all three
  together.

## Docker image notes

- Backend image carries `tzdata` for `ZoneInfo` in reader-history analytics.
- The runtime stage uses Debian trixie and removes the base interpreter's
  bootstrap pip/setuptools/wheel: the app runs from `/app/.venv`, so those
  packages are unused and only add CVE surface. Trivy scans the resulting image
  in CI.
- The backend image copies a pinned `uv` 0.14.0 from the official multi-arch
  image, then installs runtime dependencies only (`--no-dev`). `uv.lock` is the
  dependency contract and the resolver version no longer floats.
- The frontend image installs pnpm explicitly because Node no longer ships
  corepack. `pnpm-workspace.yaml` is copied for the catalog/overrides config
  that the frozen lockfile validates. The runner starts from `node:26-alpine`,
  refreshes its OS packages, and removes npm/npx: Nitro runs on `node` alone,
  and npm's bundled `tar` otherwise adds unrelated HIGH advisories to the
  runtime scan.
- `--ignore-scripts` skips dependency lifecycle scripts (esbuild's platform
  binary still resolves through its optional-dependency package) and avoids
  `nuxt prepare` before `nuxt.config.ts` exists; the builder stage performs the
  real build.
- Local installs keep `allowBuilds.esbuild` because pnpm rejects unapproved
  dependency build scripts and Nitro still depends on esbuild even though Vite+
  bundles the app with Rolldown.
- The runner copies Nitro's self-contained `.output`; copying `public/` again
  would duplicate assets. The font file is needed at runtime for OG routes.
- Containers run as non-root users and expose health checks.
- The worker service receives the same `POOL_SIZE`, `POOL_OVERFLOW`, and
  `PUSH_DISPATCH_TIME_BUDGET_SECONDS` settings as the backend so scheduled
  fan-out cannot drift from the web process configuration.
