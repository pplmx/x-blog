# Architecture

X-Blog is a two-app monorepo. Entry point: [README.md](../README.md); doc map:
[docs/README.md](./README.md). Interactive diagram:
[x-blog-architecture.html](./x-blog-architecture.html).

![Architecture Diagram](./x-blog-architecture.png)

## System shape

- **Frontend (`frontend/aura`, Aura)** — Nuxt 4 + Vue SSR, same-origin `/api`
  proxy, PWA service worker + offline bookmarks/explicit offline posts, bilingual UI, reader/admin
  surfaces, generated OpenAPI types.
- **Backend (`backend/nova`, Nova)** — FastAPI + SQLAlchemy 2 async API with
  router/service/repository layers, Alembic migrations, optional
  Valkey-backed caches/rate limiting, and Procrastinate jobs in a separate
  worker process.
- **Data & runtime** — PostgreSQL in production (SQLite for dev/tests),
  Valkey for shared state, local upload storage, Caddy reverse proxy.
- **Observability** — optional backend Sentry tracing, Prometheus/Grafana
  metrics, browser Web Vitals, and edge-to-backend `X-Request-ID` correlation
  with slow-request logs on both proxy and backend.
- **Delivery** — `just ci` local gate; GitHub Actions test/build/scan; manual
  `workflow_dispatch` production deploy (CD paused), see
  [deployment.md](./deployment.md) and [RELEASING.md](./RELEASING.md).
- **Contracts** — Security in [security.md](./security.md); backup in
  [backup.md](./backup.md); Markdown in
  [markdown-frontmatter.md](./markdown-frontmatter.md); translation in
  [translations.md](./translations.md); offline behavior in
  [offline.md](./offline.md).

## Project structure

```text
x-blog/
├── backend/nova/            # FastAPI backend (uv)
│   ├── app/                 # entrypoints + shared models/schemas/auth
│   │   ├── core/            # config, database, migrations, dates, pagination
│   │   ├── infra/           # cache, valkey, limiter, mail, webpush, telemetry
│   │   ├── content/         # search index, suggestions, templates, block rules
│   │   ├── media/           # upload paths, metadata limits, image processing
│   │   ├── ops/             # Procrastinate tasks and periodic job bodies
│   │   ├── middleware/      # HTTP middleware package
│   │   ├── repositories/    # async SQLAlchemy data access
│   │   ├── services/        # business orchestration (incl. digest)
│   │   └── routers/         # HTTP shells, validation, rate limits
│   ├── migrations/          # Alembic
│   └── tests/               # pytest grouped by domain
├── frontend/aura/           # Nuxt 4 + Vue app (pnpm)
│   ├── app/                 # route-shaped pages, layouts, plugins
│   ├── api/                 # generated + domain clients (admin/public/reader)
│   ├── components/          # flat Nuxt auto-imported Vue components
│   ├── composables/         # flat Nuxt auto-imported client/server state
│   ├── server/              # proxy, RSS, sitemap, OG routes, middleware
│   ├── public/              # assets + sw.js
│   ├── tests/               # Vitest grouped by domain
│   └── e2e/                 # Playwright
├── docs/                    # guides; start at docs/README.md
├── infra/                   # Caddy, Prometheus, Grafana
├── justfile                 # task runner entry point
└── .rumdl.toml              # Markdown lint config
```

Directory conventions:

- **Backend `app/` root** holds only ASGI/worker/CLI entrypoints and the shared
  `models`/`schemas`/`auth` surfaces. Supporting concerns live in `core`
  (config, DB, migrations, request primitives), `infra` (cache, Valkey, rate
  limiting, mail, Web Push, telemetry), `content` (search, suggestions,
  templates, block rules), `media` (upload paths, metadata, image processing)
  and `ops` (Procrastinate tasks and periodic job bodies). `repositories`,
  `services`, `routers` and `middleware` are already separated by layer and stay
  flat by role. Backend `tests/` mirrors domains (`admin`, `auth`, `reader`,
  `content`, `media`, `search`, `comments`, `communications`, `public`, `ops`,
  `platform`, `contracts`) so `pytest` discovers them recursively with the root
  `conftest.py`. Backend and test directories are Python namespace packages:
  `pytest.toml` sets `pythonpath` and `consider_namespace_packages`, so no empty
  `__init__.py` markers are needed. The only package marker kept is
  `app/repositories/__init__.py`, the explicit repository-layer barrel.
  `scripts/` stays flat because every file is a documented CLI entrypoint.
- **Frontend `app/`** is route-shaped by Nuxt convention; moving a page changes
  its URL. `api/` and `server/` are split by domain/layer, and `tests/` mirrors
  those domains. `components/` and `composables/` stay flat because Nuxt/Vite
  auto-import them from the configured top-level directories (with
  `pathPrefix: false` for components); nesting them would require extra
  auto-import configuration and broad import-path churn without functional
  gain. `e2e/` stays flat because Playwright discovers specs recursively from
  `testDir` and several npm scripts point at explicit spec paths.

## Tech stack

- **Backend**: FastAPI · SQLAlchemy 2 async · Pydantic · pytest
- **Frontend**: Nuxt 4 + Vue 3 · Tailwind CSS v4 · Vitest · Playwright
- **Tooling**: uv · pnpm · just · ruff · ty · rumdl
