# Documentation map

This is the authoritative index of X-Blog documentation. The root
[README.md](../README.md) is the project entry point (features, quick start,
and links); [AGENTS.md](../AGENTS.md) holds engineering working conventions.
Long-lived facts below have one owning document — update that authority rather
than copying it elsewhere. Fast-moving counts (test totals, router/file/line
counts, patch versions) are deliberately not repeated here; point to manifests
or `just --list` instead.

## Current guides (authoritative)

| Document                                                           | Authority / owns                                                                                            | Status                     |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- | -------------------------- |
| [architecture.md](./architecture.md)                               | System architecture, component/data flow, project structure, tech stack                                     | Current (authoritative)    |
| [roadmap.md](./roadmap.md)                                         | Active product/technology roadmap, experiment gates, phases and non-goals                                   | Current (planning)         |
| [experiments.md](./experiments.md)                                 | Experiment/feature flag convention, validation path, and experiment records                                 | Current (authoritative)    |
| [deployment.md](./deployment.md)                                   | Deployment topology and options, server environment, rate limits, observability                             | Current (authoritative)    |
| [deployment-oracle.md](./deployment-oracle.md)                     | Oracle Cloud Always Free runbook, manual deploy steps, server backup/restore ops                            | Current (authoritative)    |
| [RELEASING.md](./RELEASING.md)                                     | Version policy, release checklist, release/deploy relationship (CD paused)                                  | Current (authoritative)    |
| [ci.md](./ci.md)                                                   | CI workflows, action pinning, pre-commit/hooks, Docker build rationale                                      | Current (authoritative)    |
| [security.md](./security.md)                                       | Security headers/CSP, admin/reader auth separation, HTTP caching                                            | Current (authoritative)    |
| [passkeys.md](./passkeys.md)                                       | Admin/reader WebAuthn passkeys: registration, passwordless/conditional login                                | Current (authoritative)    |
| [agent-surface.md](./agent-surface.md)                             | Public llms.txt, Markdown post URLs, and read-only MCP endpoint contract                                    | Current (authoritative)    |
| [webmentions.md](./webmentions.md)                                 | Default-off Webmention receiver/sender, SSRF boundary, admin/public UI, rate limits                         | Current (experimental)     |
| [backup.md](./backup.md)                                           | Portable JSON backup/restore contract and server-backup pointers                                            | Current (authoritative)    |
| [offline.md](./offline.md)                                         | PWA offline caches, explicit offline saves, message acks, UX rules                                          | Current (authoritative)    |
| [markdown-frontmatter.md](./markdown-frontmatter.md)               | Markdown export/import contract (frontmatter v2)                                                            | Current (authoritative)    |
| [translations.md](./translations.md)                               | Translation groups, language SEO/search, health report, optional AI draft API                               | Current (authoritative)    |
| [publication-manifests.md](./publication-manifests.md)             | Default-off walletless Ed25519 publication manifests, optional OpenTimestamps anchors, verification, limits | Current (experimental)     |
| [content-health.md](./content-health.md)                           | Admin content health audit checks, thresholds, caps, and navigation links                                   | Current (authoritative)    |
| [search-router-integration.md](./search-router-integration.md)     | Implemented CJK search routing, sidecar backfill, observability                                             | Current (authoritative)    |
| [bilingual-search-evaluation.md](./bilingual-search-evaluation.md) | Bilingual embedding hybrid-search feasibility evaluation (not adopted)                                      | Current (evaluation)       |
| [media-derivatives.md](./media-derivatives.md)                     | Responsive image derivative storage/API contract and backfill command                                       | Current (authoritative)    |
| [verification.md](./verification.md)                               | Invariants, property tests, proofs, and regression evidence                                                 | Current (authoritative)    |
| [agents/domain.md](./agents/domain.md)                             | How engineering skills consume domain docs                                                                  | Current (agent workflow)   |
| [agents/issue-tracker.md](./agents/issue-tracker.md)               | GitHub issue/PR tracker operations and wayfinding                                                           | Current (agent workflow)   |
| [agents/triage-labels.md](./agents/triage-labels.md)               | Triage role-to-label mapping                                                                                | Current (agent workflow)   |
| [../frontend/aura/README.md](../frontend/aura/README.md)           | Aura frontend toolchain, dev proxy, environment variables                                                   | Current (component README) |
| [../infra/README.md](../infra/README.md)                           | Deployment-side infra files, deploy flow, what stays outside `infra/`                                       | Current (component README) |

## Other entry points

- [../README.md](../README.md) / [../README.zh-CN.md](../README.zh-CN.md) — bilingual project entry.
- [../AGENTS.md](../AGENTS.md) — engineering rules and gotchas for agents.
- [../CHANGELOG.md](../CHANGELOG.md) / [../CHANGELOG.zh-CN.md](../CHANGELOG.zh-CN.md) — release history.
- [architecture diagram (PNG)](./x-blog-architecture.png) / [interactive HTML](./x-blog-architecture.html) — visual architecture assets.
- Root `justfile` (`just --list`) — single authority for the command surface.
