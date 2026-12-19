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
│   ├── app/                 # main.py, config, models, schemas
│   │   ├── repositories/    # async SQLAlchemy data access
│   │   ├── services/        # business orchestration
│   │   └── routers/         # HTTP shells, validation, rate limits
│   ├── migrations/          # Alembic
│   └── tests/               # pytest
├── frontend/aura/           # Nuxt 4 + Vue app (pnpm)
│   ├── app/                 # pages, layouts, plugins
│   ├── components/          # Vue components
│   ├── composables/         # client/server state
│   ├── server/              # proxy, RSS, sitemap, OG routes
│   ├── public/              # assets + sw.js
│   ├── tests/               # Vitest
│   └── e2e/                 # Playwright
├── docs/                    # guides; start at docs/README.md
├── infra/                   # Caddy, Prometheus, Grafana
├── justfile                 # task runner entry point
└── .rumdl.toml              # Markdown lint config
```

## Tech stack

- **Backend**: FastAPI · SQLAlchemy 2 async · Pydantic · pytest
- **Frontend**: Nuxt 4 + Vue 3 · Tailwind CSS v4 · Vitest · Playwright
- **Tooling**: uv · pnpm · just · ruff · ty · rumdl
