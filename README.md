# X-Blog

<div align="center">

![Nuxt](https://img.shields.io/badge/Nuxt-4-0F172A?style=for-the-badge&logo=nuxt)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009989?style=for-the-badge&logo=fastapi)
![TypeScript](https://img.shields.io/badge/TypeScript-7-3178C6?style=for-the-badge&logo=typescript)
![Python](https://img.shields.io/badge/Python-3.15%2B-3776AB?style=for-the-badge&logo=python)

A modern full-stack blog engine: a **FastAPI + SQLAlchemy 2** backend and a **Nuxt 4 + Vue** frontend, driven end-to-end by `just`. Highlights: bilingual publishing with translation pairing, content operations (preview links, Markdown import/export, bulk edits), an installable PWA with offline reading of saved posts, cloud-synced reader data, a full notification stack, and a hermetic local CI gate.

[English](./README.md) · [中文](./README.zh-CN.md)

</div>

## ✨ Features

**Publishing & content**

- Markdown posts with code highlighting, Mermaid diagrams, and KaTeX math
- Tags, categories, **series** (ordered multi-part), pinned posts, and a static-pages CMS
- **Bilingual publishing** — per-post content language (`zh`/`en`), translation pairing with a published-language switcher, language-aware browsing/search/comments/RSS/Atom, and `hreflang` / Open Graph locale / sitemap language metadata
- **Optional AI translation drafts, excerpt suggestions, and review suggestions** — default-off remote model API (Chat Completions, Responses, or Anthropic Messages), explicit confirmation, human-reviewed unpublished drafts and editor-only suggestions
- **Content operations** — shareable draft preview links, portable Markdown export/import with frontmatter v2, and bulk post publish/draft or taxonomy editing
- Editorial calendar with scheduled publishing and exactly-once fan-out; one-click duplicate-post seeding; per-post comment control
- Slug-change **301 redirects**, so re-slugging never orphans an old URL

**Reader experience**

- Cloud-synced **bookmarks** (with a To-read/Done queue) and **likes**, plus liked-posts lists
- Reading history: streaks, a 52-week heatmap, resume-reading, insights, and per-day trends
- Follow categories, tags, series, authors, and readers — each with a durable inbox + push + email

**Engagement & notifications**

- Nested, moderated comments with live preview, image lightbox, and @-mention autocomplete
- Email reply/thread/newsletter + weekly digest, per-kind preferences, and guest opt-in
- Optional Web Push (needs VAPID keys) and admin moderation alerts

**Identity & privacy**

- Reader accounts with **2FA (TOTP)**, password reset, email change, and GDPR-style data export
- **Passkeys (WebAuthn)**: passwordless admin and reader sign-in plus reader passkeys as a second factor, with password/TOTP fallback
- Public reader profiles, avatars, bios, opt-in public liked/saved lists, and reader blocks

**Admin, search & SEO**

- Admin dashboard, media library, JSON backup/restore, CSV export
- Full-text + comment search (CJK-aware), language-scoped RSS/Atom/JSON Feed feeds, sitemap, Open Graph / JSON-LD
- **Agent-readable content surface**: `/llms.txt`, per-post and page Markdown (`/posts/{slug}.md`, `/pages/{slug}.md`), and a read-only MCP server at `/mcp`
- **Installable PWA** with offline reading of saved posts, offline full-text search, and local editor draft recovery

## 📚 Documentation

The [documentation map](./docs/README.md) lists every guide with its authority
and status (current vs historical snapshot). Long-lived facts have one owner:

- [Architecture](./docs/architecture.md) — system shape, diagrams, project structure, tech stack
- [Deployment](./docs/deployment.md) and [Oracle Cloud runbook](./docs/deployment-oracle.md) — options, manual deployment, server operations
- [Release process](./docs/RELEASING.md) — versioning and release checklist; CD is paused and production deploys are manual
- [CI and local gates](./docs/ci.md) — workflows, hooks, and Docker rationale
- [Security](./docs/security.md) — headers/CSP, auth boundaries, HTTP caching
- [Passkeys](./docs/passkeys.md) and [agent surface](./docs/agent-surface.md) — WebAuthn passkeys, llms.txt/Markdown/MCP contracts
- [Backup/restore](./docs/backup.md) and [Markdown frontmatter](./docs/markdown-frontmatter.md) — portable data contracts

## 🚀 Getting Started

### Prerequisites

| Tool    | Version | Install                               |
| ------- | ------- | ------------------------------------- |
| Python  | 3.15+   | [uv](https://github.com/astral-sh/uv) |
| Node.js | 26+     | [Node.js](https://nodejs.org/)        |
| pnpm    | 12+     | `npm install -g pnpm`                 |
| just    | 1.0+    | [just](https://github.com/casey/just) |

These are minimum prerequisites; exact pins live in
`backend/nova/pyproject.toml`, `frontend/aura/package.json`, and
`frontend/aura/pnpm-workspace.yaml`.

```bash
# Install uv (Python package manager)
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Install & seed

```bash
just install   # cd backend/nova && uv sync; also installs git hooks (just hooks)
just init-db   # seed the dev DB with sample data (admin/admin123)
```

### Run

```bash
just backend   # FastAPI (uvicorn) on :18888
just nuxt      # Nuxt dev server on :34567   (alias: just frontend)
just dev       # both — on Windows run the two in separate terminals
just e2e       # Playwright e2e against a production Nuxt preview (auto-starts backend + preview)
```

## 🛠️ Commands

The root [`justfile`](./justfile) is the single authority — run `just --list`
for the full surface. Common entries: `just dev`, `just worker`, `just valkey`,
`just test-backend`, `just test-backend-postgres`, `just test-nuxt`,
`just lint`, `just fmt-check`, `just typecheck`, `just e2e`, `just audit`,
`just ci`, `just ci-full`, and the `just openapi` / `just migration` contracts
family.

## 🔒 Development & Quality Gates

- **`just ci`** is the hermetic local CI gate:
  `lock-check fmt-check typecheck frontend-typecheck api-check migrate-check caddy-check test frontend-build`
  (`fmt-check` includes the repository `rumdl check .`). The network-bound
  dependency audit and Playwright e2e are enforced in CI; run
  `just ci-full` locally when you want to include them. See
  [docs/ci.md](./docs/ci.md) for workflow and Docker rationale.
- The backend suite is gated at **80% app coverage** (`just test-backend`); don't
  weaken it. PostgreSQL parity runs via `just test-backend-postgres [workers]`
  with `TEST_DATABASE_URL`.
- Git hooks (`just hooks`): **pre-commit** runs ruff / ty / rumdl / uv-lock /
  frontend-lint; **pre-push** runs the hermetic `just ci`.
- `ty`, `ruff`, and `rumdl` are **global `uv tool` installs**, not project
  dependencies.
- **`just e2e`** includes the axe accessibility gate, theme visual snapshots,
  and route JS budgets; pixel baselines are Linux/CI-only.

## 📡 API Reference

The HTTP contract is owned by the FastAPI routers in
`backend/nova/app/routers/` and the generated OpenAPI artifacts
(`frontend/aura/api/openapi.json` and `frontend/aura/api/generated/schema.d.ts`;
`just openapi` / `just gen-api` refresh them). At runtime the backend serves
the live schema and docs at `/docs` and `/openapi.json` on its loopback bind
(`http://127.0.0.1:18888`); the public Caddy edge deliberately returns 404 for
`/docs`, `/redoc`, and `/openapi.json`. Route groups cover public
posts/comments/feeds/sitemap, reader accounts/bookmarks/history/notifications,
and admin auth/posts/media/search/backup/Markdown import-export/CSV export.

Web push is opt-in and off until `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` are set
(see `backend/nova/.env.example`); without them push endpoints fail closed with 503.

## 🏗️ Architecture

See [docs/architecture.md](./docs/architecture.md) for the authoritative
architecture overview, diagrams ([PNG](./docs/x-blog-architecture.png),
[interactive HTML](./docs/x-blog-architecture.html)), project structure, and
tech stack.

## 🗄️ Docker Deployment

```bash
git clone https://github.com/pplmx/x-blog.git && cd x-blog
cp .env.example .env
# Edit .env and set JWT_SECRET_KEY to a unique random value, e.g.:
# python -c "import secrets; print(secrets.token_hex(32))"
docker compose up -d
```

Compose reads the project-root `.env`; local `uv run` development uses
`backend/nova/.env.example` instead.

See [docs/deployment.md](./docs/deployment.md) for full deployment options.

**Production deployment is manual.** Continuous deployment is paused; pushing
commits or release tags to `main` does not deploy. The `Deploy` workflow runs
only through an explicit `workflow_dispatch` and requires the server
secrets (`SERVER_HOST`, `SERVER_USER`, `SSH_KEY`, `SERVER_KNOWN_HOSTS`); it
fails fast when any of them is missing. See
[docs/RELEASING.md](./docs/RELEASING.md) and
[docs/deployment-oracle.md](./docs/deployment-oracle.md).

## 🤝 Contributing

1. Fork the repo and create a feature branch (`git checkout -b feature/...`)
2. Ensure everything passes: `just ci`
3. Commit using [Conventional Commits](https://www.conventionalcommits.org/)
   (`type(scope): subject` + bulleted body)
4. Push and open a Pull Request

Run `just hooks` after cloning so the pre-commit/pre-push gates are active.

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.

---

<div align="center">

Built with ❤️ using FastAPI + Nuxt

</div>
