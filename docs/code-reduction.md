# Code-reduction audit

> **Historical snapshot (2026-12-16).** Records the one-time review of a
> "delete half the codebase" request. Exact line counts are deliberately not
> maintained here because they drift with every feature; measure any revision
> with `git ls-files -z -- <paths> | xargs -0 cat | wc -l`.

## Conclusion

A 50% cut cannot preserve behavior: the coverage gate requires most
application code to be exercised by tests, and the largest removable pieces are
whole product surfaces, not dead code. Verified-dead cleanup was small:
`shared_cache.clear_l1`, unused exports, the unused `CONTENT_LANGUAGES`
constant, and a dead type-only test file.

## Why dead-code removal is small

- `vulture --min-confidence 100` over `backend/nova/app` reports one false
  positive: `HTMLParser.handle_decl`'s required parameter name. At 60%, the
  remaining hits are framework entry points, Pydantic validators, SQLAlchemy
  fields, ASGI hooks, and test-used cache helpers.
- Frontend `knip` exceptions remain legitimate: `public/sw.js` (registered by
  the SW plugin), Tailwind/PostCSS tooling read by `nuxt.config.ts`,
  `@iconify-json/lucide` read by the icon generator, `h3` provided by Nuxt,
  and generated schema types. Prior passes removed unused deps/exports and
  dead tests; behavior was preserved.
- `app/models.py` is imported by routers, repositories, services, migrations
  and tests; generated OpenAPI/TS files are build artifacts checked by
  `just api-check`. Neither is removable.

## Retirement slices (product decision, not refactor)

If the 50% target is a scope instruction, the candidates are whole features:

- Admin console
- Reader accounts/auth
- Comments/threads
- Newsletter/push/digest
- Series/taxonomy/pages
- Search
- Uploads/media

Retiring these removes accounts, discussion, distribution, and discovery;
reaching 50% also requires deleting core plumbing. Options are to retire a
named feature end-to-end (routes, UI, migrations, tests, docs), keep behavior
and remove only verified-dead code, or gate rarely used features behind a
build flag (reduces shipped bundle, not repository size).

Also recorded here: legacy cache invalidation payload fallback was removed;
`invalidate_from_peer` now accepts only the versioned JSON shape, and
`shared_cache.reset_local_versions` was deleted. Prior frontend cleanup on
2026-12-12 removed unused dependencies/exports and dead tests with no
runtime/UI behavior change.
