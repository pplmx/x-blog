# CI and local gate notes

Workflow files stay readable by keeping only short, non-obvious notes inline.
The reasoning behind those notes lives here.

## Why actions are pinned to commit SHAs

Every `uses: owner/action@<sha> # vX.Y.Z` pin is intentional. Git tags can be
moved; a commit SHA cannot. A compromised or deleted action release cannot
silently redirect a workflow that pins the digest. The trailing version is a
human-readable annotation only.

`.github/renovate.json5` enables `helpers:pinGitHubActionDigests` and
`pinDigests: true`, so Renovate refreshes the digest and the comment when the
release moves. Update these pins through Renovate, not by replacing the SHA
with a tag.

## Workflow notes

- `setup-uv` must use the same uv version as `backend/nova/Dockerfile`; that is
  the resolver that produced `uv.lock`.
- Ruff, ty, and rumdl are invoked ephemerally (`uvx`) because they are global
  tools, not project dependencies. Run them from the directory that owns their
  config (`backend/nova` or the repo root for rumdl).
- The PostgreSQL job is the deployment-dialect gate. It exists because SQLite
  does not exercise tsvector, advisory locks, or the naive-UTC/String(N)
  behavior. `tests/conftest.py` gives each xdist worker its own schema, so `-n 8`
  is safe and bounded.
- E2E generates a throwaway VAPID keypair, trusts `X-Forwarded-For`, raises the
  read/write rate limits, and polls `/health` after starting uvicorn. These are
  test-harness details, not production defaults.
- `docker-build` builds and scans both images even when deployment credentials
  are absent; the Dockerfile and its OS packages are part of the change surface.
  The `security` job scans lockfiles and uploads a CycloneDX SBOM.
- Keep `NUXT_PROXY_TARGET` pointed at the backend port for Playwright while the
  browser stays same-origin on the Nuxt server.

## Pre-commit / local hooks

- The EOF hook must not add a newline to Playwright snapshot files.
- `check-yaml` skips `pnpm-lock.yaml` because pnpm 12 writes it as
  multi-document YAML.
- ty's hook keeps `--python .venv` explicit because prek's sandbox sets
  `VIRTUAL_ENV` to its own environment, which hides FastAPI/SQLAlchemy.
- The `uv-lock` hook runs in `backend/nova`; the repo root has no
  `pyproject.toml`.
- The pre-push `ci-gate` checks the whole repo, so `pass_filenames: false`
  prevents prek from launching one full CI run per changed-file batch.

## Docker image notes

- Backend image carries `tzdata` for `ZoneInfo` in reader-history analytics.
- uv is version-pinned in the image so the lockfile resolver cannot change
  mid-release; runtime dependencies only (`--no-dev`).
- The frontend image installs pnpm explicitly because Node 26 no longer ships
  corepack. `pnpm-workspace.yaml` is copied so the approved esbuild build runs.
- `--ignore-scripts` avoids `nuxt prepare` before `nuxt.config.ts` exists; the
  builder stage performs the real build.
- The runner copies Nitro's self-contained `.output`; copying `public/` again
  would duplicate assets. The font file is needed at runtime for OG routes.
- Containers run as non-root users and expose health checks.
