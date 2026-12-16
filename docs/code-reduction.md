# Code-reduction audit

The request was to delete half the codebase without breaking anything. This
document records what is actually removable, what was removed, and why the
50% target is not compatible with the second half of that sentence.

## Measurements (2026-12-16)

Tracked source lines (`git ls-files -z -- <paths> | xargs -0 cat | wc -l`),
re-measured at current HEAD after the post-lifecycle, translation-invariant,
backup-v2, global-review, media-derivative, content-health, and page-language
changes:

| Area                                                            |   Lines |
| --------------------------------------------------------------- | ------: |
| Backend application (`backend/nova/app`)                        |  34,182 |
| Backend tests (`backend/nova/tests`)                            |  45,743 |
| Frontend app/components/composables/utils/api (excl. generated) |  44,638 |
| Frontend tests (`frontend/aura/tests`)                          |  55,157 |
| Frontend e2e (`frontend/aura/e2e`)                              |   3,264 |
| Generated OpenAPI + TS contract                                 |  39,338 |
| Migrations                                                      |   4,575 |
| Locales                                                         |   4,432 |
| All tracked `.py`/`.ts`/`.vue`/`.js`                            | 211,281 |

The frontend source row excludes `frontend/aura/api/generated/**` and
`frontend/aura/api/openapi.json`, which are counted in the generated contract
row. The e2e row includes tracked snapshot files under
`frontend/aura/e2e/theme-visual.spec.ts-snapshots/`.

## Dead-code scans (2026-12-16)

- `uv tool run --offline vulture app --min-confidence 100` over
  `backend/nova/app`: **one** hit, the required `HTMLParser.handle_decl`
  parameter `decl` (`app/routers/rss.py`). It cannot be renamed to `_decl`:
  `ty` enforces the base class's keyword name (LSP), so the method and
  parameter stay and the hit is a known false positive.
- The lower-confidence `vulture` pass (60%) has no other verified-dead symbol.
  Its remaining hits are FastAPI route handlers (reached through decorators),
  Pydantic validators/`model_config`, SQLAlchemy columns/attributes, ASGI
  middleware and exception handlers, and `app.cache.clear_upload_refs_cache`
  (called by the test fixture; the `clear_*` cache helpers stay deliberately).
- Verified-dead code removed in this pass: `shared_cache.clear_l1` (unused
  helper), the unused `CONTENT_LANGUAGES` frontend constant, and eleven
  unnecessary `export` markers on internal-only symbols added in 0.3/0.4.
- `knip` could not be rerun offline in this isolated worktree: `node_modules`
  is absent and the `knip` package/tarballs are not in the local pnpm store.
  Instead, an export-reference scan over every symbol added in `v0.2.0..v0.4.0`
  found the dead/unexported items above. No runtime dependency was added by
  0.3/0.4 (only version bumps), so there is nothing new to drop there.
- The previously documented `knip` exceptions still stand: `public/sw.js`
  (registered dynamically by the service-worker plugin),
  `@tailwindcss/postcss`/`autoprefixer`/`postcss-import` (read by
  `nuxt.config.ts`), `@iconify-json/lucide` (read by
  `scripts/generate-lucide-icons.mjs`), `h3` (provided by Nuxt), and generated
  schema namespace types. The dead type-only test
  (`tests/nuxt/api/transport.types.ts`) and unused `useReaderLikes` hook remain
  removed from the earlier pass.
- No app module is unreachable: every file under `app/` is imported by a
  runtime entry point (`app.main`, `app.worker`), invoked as a `python -m`
  command (`app.digest_cli`, `app.worker_health`), or exercised by a migration
  or test.

## Legacy cache fallback removal (2026-12-16)

`invalidate_from_peer` now accepts only the versioned JSON payload
`{"scope": <str>, "versions": {<namespace>: <token>}}` with a versions map of
string tokens (which may be empty for local-only namespaces such as
`upload_refs`). Malformed payloads and legacy scope-only messages (plain
`"posts"`, `"*"`, or JSON without `versions`) are ignored without clearing
any cache or resetting local version tokens. The helper
`shared_cache.reset_local_versions` existed only for that fallback and is
deleted; `clear_*` helpers are preserved.

## Previous frontend pass (2026-12-12)

The earlier dead-code change removed four dependencies with no source/config
references (`class-variance-authority`, `clsx`, `@testing-library/vue`,
`globals`), ten unused type aliases plus one re-export, and fourteen
unnecessary `export` markers; `knip` still listed the config/generator/
generated-contract false positives noted above. `git diff --stat` for that
change was **52 source/config lines deleted** and **623 lockfile lines
deleted**, plus frontend property tests. No runtime/UI behavior was removed.

## Retirement slices (for a product decision)

If the 50% target is a product-scope instruction, the largest removable
slices are feature surfaces, not dead code. Approximate tracked lines
(`git ls-files` + `wc -l`, app + UI + tests; boundaries overlap and are not
additive):

| Slice                  | Files |  Lines |
| ---------------------- | ----: | -----: |
| Admin console          |    34 | 16,064 |
| Reader accounts/auth   |    22 | 12,358 |
| Comments/threads       |    18 |  8,496 |
| Newsletter/push/digest |    15 |  5,769 |
| Series/taxonomy/pages  |    21 |  4,390 |
| Search                 |     6 |  2,862 |
| Uploads/media          |     4 |  1,305 |

Their union is roughly **51k lines, ~26% of the ~199k tracked app/UI/test
lines** — and retiring all of them would remove the blog's account, discussion,
distribution and discovery surfaces. Reaching 50% requires deleting core
plumbing (models, repositories, the generated contract) or most of the
remaining product as well.

## Why 50% cannot be removed "without breaking anything"

The repository enforces **80% line coverage** on both applications
(`backend/nova/.coveragerc.toml` + `--cov-fail-under=80`, and
`frontend/aura/vite.config.ts` thresholds 80/80/80/80). That establishes a
hard upper bound: at most ~20% of application lines are not executed by the
suites, and unexecuted is not the same as dead (error paths and platform
branches are intentionally untested locally). Deleting 50% would therefore
delete at least **30 percentage points of behavior that the suites
exercise**.

Concrete counterexamples:

- `app/models.py` (1,274 lines) is imported by the routers, repositories,
  services, migrations and tests; removing it fails collection before a single
  request runs.
- `app/routers/search.py` is three public endpoints and dozens of contract
  tests; removing it changes the API, so the OpenAPI drift gate and the
  frontend contract both fail.
- The generated OpenAPI/TS files (37,540 lines) are build artifacts, not
  optional code: deleting them breaks the frontend type gate and `api-check`.

A 50% cut is a **product-scope** decision (drop search, comments, reader
accounts, 2FA, push, newsletter, etc.), not a refactor. It requires an explicit
feature-retirement list from the owner. The honest options are:

1. Retire a named feature end to end (routes, UI, migrations, tests, docs) —
   each such retirement is reviewable and measurable.
2. Keep all behavior and delete only verified-dead code, as done above.
3. Move rarely used features behind a build flag, which reduces the shipped
   bundle but not the repository line count.

This change takes option 2. The measured safe deletion is ~30 lines plus one
dead test file; claiming more would be deleting live behavior.
