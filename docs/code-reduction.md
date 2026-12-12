# Code-reduction audit

The request was to delete half the codebase without breaking anything. This
document records what is actually removable, what was removed, and why the
50% target is not compatible with the second half of that sentence.

## Measurements (2026-12-12)

Tracked source lines (`git ls-files`, `wc -l`):

| Area                                     |   Lines |
| ---------------------------------------- | ------: |
| Backend application (`backend/nova/app`) |  29,167 |
| Backend tests                            |  37,595 |
| Frontend app/components/composables/api  |  43,990 |
| Frontend tests                           |  51,025 |
| Generated OpenAPI + TS contract          |  34,560 |
| Migrations                               |   4,182 |
| Locales                                  |   3,924 |
| All tracked `.py`/`.ts`/`.vue`/`.js`     | 200,920 |

## Dead-code scans

- `vulture --min-confidence 100` over `backend/nova/app`: **one** hit, the
  required `HTMLParser.handle_decl` parameter. It cannot be renamed to `_decl`
  either: `ty` enforces the base class's keyword name (LSP), so the method and
  parameter stay and the hit is a known false positive.
- `knip` over `frontend/aura`: after this cleanup it reports one "unused
  file", `public/sw.js`, which is registered dynamically by the service-worker
  plugin and is live. The dead type-only test
  (`tests/nuxt/api/transport.types.ts`) is removed. The one genuinely unused
  hook (`useReaderLikes`) is removed.
- The second frontend pass removed four dependencies with no source/config
  references (`class-variance-authority`, `clsx`, `@testing-library/vue`,
  `globals`), ten unused type aliases plus one re-export, and fourteen
  unnecessary `export` markers where the symbol is only used inside its module. `knip`
  still lists `@tailwindcss/postcss`/`autoprefixer`/`postcss-import` (read by
  `nuxt.config.ts`), `@iconify-json/lucide` (read by
  `scripts/generate-lucide-icons.mjs`), `h3` (provided by Nuxt), and generated
  schema namespace types; those are retained deliberately.
- No app module is unreachable: every file under `app/` is imported by a
  runtime entry point (`app.main`, `app.worker`), invoked as a `python -m`
  command (`app.digest_cli`, `app.worker_health`), or exercised by a migration
  or test.

## Frontend pass (2026-12-12)

`git diff --stat` for the dead-code change: **52 source/config lines deleted**
and **623 lockfile lines deleted**, plus the new frontend property tests.
No runtime/UI behavior was removed; `pnpm check`, `pnpm typecheck`, the full
Vitest suite, and the Nuxt build are the verification.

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

Their union is roughly **51k lines, ~26% of the ~197k tracked app/UI/test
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

- `app/models.py` (1,210 lines) is imported by the routers, repositories,
  services, migrations and tests; removing it fails collection before a single
  request runs.
- `app/routers/search.py` is three public endpoints and dozens of contract
  tests; removing it changes the API, so the OpenAPI drift gate and the
  frontend contract both fail.
- The generated OpenAPI/TS files (34,560 lines) are build artifacts, not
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
