# Architecture

This guide is the authoritative architecture overview for X-Blog. The project
entry point is [README.md](../README.md); the full guide map is
[docs/README.md](./README.md).

![Architecture Diagram](./x-blog-architecture.png)

> Open the [interactive HTML diagram](./x-blog-architecture.html) locally in a
> browser for zoom/pan. It covers the Nuxt 4/Vue frontend, FastAPI backend,
> PostgreSQL (SQLite for dev/tests), Valkey shared state, the Procrastinate
> worker, auth, admin, and DevOps tooling.

## System shape

- **Frontend (`frontend/aura`, Aura)** — Nuxt 4 + Vue SSR app with a same-origin
  `/api` proxy, PWA service worker and offline bookmarks cache, language
  switcher and translation pairing UI, reader/admin surfaces, and generated
  OpenAPI typing.
- **Backend (`backend/nova`, Nova)** — FastAPI + SQLAlchemy 2 async API with
  thin routers, service and repository layers, Alembic migrations, optional
  Valkey-backed shared caches/rate limiting, and Procrastinate periodic jobs
  in a separate worker process.
- **Data & runtime** — PostgreSQL in production (SQLite for development and
  most tests), Valkey for shared state/rate limits/cache invalidation,
  local/upload storage, and Caddy as the host reverse proxy (`infra/`).
- **Delivery** — hermetic local CI through `just ci`; GitHub Actions build and
  test the stack. Production deployment is manual `workflow_dispatch` only
  (CD is paused); see [deployment.md](./deployment.md),
  [deployment-oracle.md](./deployment-oracle.md), and
  [RELEASING.md](./RELEASING.md).
- **Security & contracts** — security headers/CSP/auth boundaries live in
  [security.md](./security.md); portable JSON backup/restore lives in
  [backup.md](./backup.md); Markdown export/import frontmatter lives in
  [markdown-frontmatter.md](./markdown-frontmatter.md).

## Taxonomy merge semantics

Admin-only merge endpoints (`POST /api/admin/categories/{id}/merge` and
`POST /api/admin/tags/{id}/merge`, body `{"target_id": <id>}`) fold one duplicate
source taxonomy into an existing target in a single transaction: posts move
(tag associations deduplicate per post; category single assignment is
preserved), follows move and duplicate reader rows are collapsed with `notify`
OR-ed, affected public caches are invalidated, and the source row is deleted.
Merged source ids are **not aliased**: the public item endpoints return 404,
old `?category_id=` / `?tag_id=` deep links match no posts, and the existing
`slug_redirects` table (post/page/series slugs only) is left untouched.
Backups continue to export/restore taxonomies by natural name, and content
health needs no taxonomy allowlist. Both merges require admin auth (editor or
superuser) and append a `category.merge` / `tag.merge` audit event.

## Project structure

```text
x-blog/
├── backend/nova/            # FastAPI backend (Python 3.15, uv)
│   ├── app/                 # main.py, config, models, schemas
│   │   ├── repositories/    # data-access layer (async SQLAlchemy)
│   │   ├── services/        # business-orchestration layer
│   │   └── routers/         # thin HTTP shells (validation, rate limits)
│   ├── migrations/          # Alembic migrations
│   ├── tests/               # pytest suite
│   └── pyproject.toml       # Python config
├── frontend/aura/           # Nuxt 4 + Vue app (pnpm)
│   ├── app/                 # pages, layouts, plugins
│   ├── components/          # Vue components
│   ├── composables/         # composables (useApi, useI18n, useOfflineBookmarks, …)
│   ├── server/              # server routes (RSS, sitemap, …)
│   ├── public/              # static assets + service worker (sw.js)
│   ├── tests/               # unit tests
│   ├── e2e/                 # Playwright e2e tests
│   └── package.json
├── docs/                    # guides; start at docs/README.md
├── infra/                   # Caddy/Prometheus/Grafana deployment-side files
├── justfile                 # task runner (recommended entry point)
└── .rumdl.toml              # markdown lint config
```

## Tech stack

- **Backend**: [FastAPI](https://fastapi.tiangolo.com/) · [SQLAlchemy 2](https://www.sqlalchemy.org/) (async) · [Pydantic](https://docs.pydantic.dev/) · [pytest](https://pytest.org/)
- **Frontend**: [Nuxt 4](https://nuxt.com/) + [Vue 3](https://vuejs.org/) · [Tailwind CSS v4](https://tailwindcss.com/) · [Vitest](https://vitest.dev/) · [Playwright](https://playwright.dev/)
- **Tooling**: [uv](https://github.com/astral-sh/uv) · [pnpm](https://pnpm.io/) · [just](https://github.com/casey/just) · [ruff](https://docs.astral.sh/ruff/) · `ty` · [rumdl](https://github.com/astral-sh/rumdl)
