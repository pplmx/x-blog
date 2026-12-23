# Release Process

This document describes how to cut a release of X-Blog: version policy, the
release checklist, and how releases relate to deployment.

> **Continuous deployment is paused.** Cutting and pushing a release tag does
> not deploy anything. Production deployment is manual only, through an
> explicit `workflow_dispatch` of the `Deploy` workflow, and requires the
> server secrets (`SERVER_HOST`, `SERVER_USER`, `SSH_KEY`,
> `SERVER_KNOWN_HOSTS`). The workflow fails fast before building if any is
> absent. See [docs/deployment-oracle.md](./deployment-oracle.md) for the
> manual deployment runbook.

## Versioning

X-Blog follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **MAJOR** — breaking API/behavior changes or a stability declaration (0.x.y → 1.0.0).
- **MINOR** — backward-compatible features.
- **PATCH** — backward-compatible bug fixes.

The version lives in the backend only (the frontend is a private Nuxt package
that does not carry its own version):

- `backend/nova/pyproject.toml` → `[project] version` (release metadata)
- `backend/nova/app/core/version.py` → `APP_VERSION` (single runtime source
  used by FastAPI/OpenAPI, `/health`, and MCP `serverInfo`)

`backend/nova/tests/contracts/test_version.py` enforces that `APP_VERSION`
matches `[project] version`; the app's other surfaces read `get_app_version()`
from `app.core.version` instead of duplicating the string.

> **Tip:** add a matching `version` field to `frontend/aura/package.json` only
> if the UI ever needs to display its own version; today the health endpoint is
> the single source of truth for the running build.

## Release checklist

A release is cut only on `main` **after the `Test` workflow is green on the
exact commit being tagged**. Releases are artifacts and provenance only:
pushing a release tag does not trigger a deployment and does not change
production. Deployment is a separate manual step that requires the server
secrets.

1. **Confirm `main` is green.**

   ```bash
   gh run list --workflow=test.yml --branch main --limit 3
   ```

   All of `backend-test`, `backend-test-postgres`, `valkey-integration`,
   `frontend-test`, `e2e-test`, `docker-build`, and `security` must pass for the
   target commit. Locally, `just ci` runs the hermetic gates (lock check,
   format/lint including Markdown, typecheck, icon/API/migration drift checks,
   Caddy validation, SQLite tests with coverage ≥80%, and the frontend build).
   PostgreSQL parity is a separate command, `just test-backend-postgres` with
   `TEST_DATABASE_URL` set; `just ci-full` adds the network-bound dependency
   audit and Playwright e2e.

2. **Choose a version** per the policy above (for example, `vx.y.z`).

3. **Update the version** (read the current version from
   `backend/nova/pyproject.toml`, then replace it with the chosen `x.y.z` in
   both places — the contract test rejects drift):

   ```bash
   OLD=$(sed -n 's/^version = "\(.*\)"/\1/p' backend/nova/pyproject.toml)
   NEW=x.y.z   # replace x.y.z with the version being cut

   # backend/nova/pyproject.toml
   sed -i "s/^version = \"$OLD\"/version = \"$NEW\"/" backend/nova/pyproject.toml
   # backend/nova/app/core/version.py
   sed -i "s/^APP_VERSION = \"$OLD\"/APP_VERSION = \"$NEW\"/" backend/nova/app/core/version.py
   ```

4. **Regenerate the OpenAPI contract and frontend types** because FastAPI
   publishes the app version in `info.version`:

   ```bash
   just gen-api   # runs `just openapi`, then the frontend schema generator
   just api-check # confirms committed schema/types match the app
   ```

5. **Update `CHANGELOG.md`** (Keep a Changelog format):
    - Move the unreleased notes under a new `## [x.y.z] - YYYY-MM-DD` heading.
    - Add a comparison link at the bottom:
   `[x.y.z]: https://github.com/pplmx/x-blog/releases/tag/vx.y.z`
    - Read the recent `feat`/`fix`/`perf`/`security` commits to make sure the
   notable entries are captured.
    - **Mirror the entry in `CHANGELOG.zh-CN.md`** (Chinese translation) so the
   release log stays bilingual — the same English/中文 pairing as the READMEs.
   Both files must pass `rumdl`.

6. **Land the release preparation on `main`.** Maintainers can commit and push
   directly; the pre-push hook runs `just ci`. External contributions must open
   a PR and pass the `Test` workflow. Only rebase or squash merges are allowed —
   merge commits are disabled and `main` requires a linear history.

7. **Tag and push.**

   ```bash
   VERSION=vx.y.z   # replace x.y.z with the chosen version
   git checkout main && git pull --ff-only
   git tag -a "$VERSION" -m "X-Blog $VERSION"
   git push origin "$VERSION"
   ```

8. **Create the GitHub Release** with **bilingual notes** (English section +
   Chinese section) from `CHANGELOG.md` and `CHANGELOG.zh-CN.md`. Follow the
   Astral release-note style (`uv`/`ruff`): open with `## Release Notes` and
   `Released on YYYY-MM-DD.`, then a short summary paragraph and grouped
   sections (`Highlights` when useful, `Enhancements`, `Bug fixes`, `Changes`,
   `Documentation`, `Upgrade notes`). Keep each bullet user-visible and
   concrete, link owning docs, and end with the full changelog and compare
   links; mirror the structure in the Chinese section:

   ```bash
   # extract the changelog body for this version into a bilingual notes file
   # (English entries first, then the Chinese section) and paste via --notes-file
   gh release create "$VERSION" --title "X-Blog $VERSION" --notes-file /tmp/release-notes.md
   ```

   Tagging and pushing the release does **not** deploy. The `Deploy` workflow
   is manual only (`workflow_dispatch`) and builds from the dispatched commit
   SHA; if you want to deploy the release commit, dispatch `Deploy` from `main`
   after confirming the server secrets are configured (see
   [docs/deployment-oracle.md](./deployment-oracle.md)).

## Branch protection & deploy requirements

- `main` requires the `Test` workflow for pull requests from non-admins.
  Repository administrators can push directly; the installed pre-push hook runs
  `just ci` before the push. Because that bypass is intentional, direct pushes
  must stay linear and must never use `--no-verify`.
- Merge commits are disabled at the repository level; only rebase and squash
  merges are allowed, and `main` requires a linear history.
- `production` is a protected environment restricted to `main`; the `Deploy`
  workflow is manual only (`workflow_dispatch`), builds and pushes
  `ghcr.io/.../backend|frontend@<sha>` images for the dispatched commit, and
  rolls them via SSH to `/opt/x-blog` (`docker compose pull` + `up -d`). It
  requires the server secrets and its `preflight` job fails fast when any is
  missing.
- Release tags are **pushed, never force-moved**. Any release correction is a
  new PATCH version.

## Hotfixes

For an urgent production fix, cut a branch from `main` and open a PR (the
`Test` workflow runs), or commit directly on `main` as the maintainer and let
the pre-push hook and post-push `Test` verify it. Production does not pick up
pushes automatically (CD is paused); once `main` is green and the fix is
ready, trigger the manual `Deploy` workflow with `workflow_dispatch` and the
required server secrets configured. Do not tag from a hotfix branch; the release
tag must be on `main`.

## References

- `docs/deployment.md` — server topology, environment variables, rate-limit
  tuning, and the SSH/GHCR deploy details.
- `.github/workflows/test.yml` — the CI gate.
- `.github/workflows/deploy.yml` — manual `workflow_dispatch` build + roll
  to production (requires the server secrets).
