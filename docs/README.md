# Documentation map

This is the authoritative index of X-Blog documentation. The root
[README.md](../README.md) is the project entry point (features, quick start,
and links); [AGENTS.md](../AGENTS.md) holds engineering working conventions.
Long-lived facts below have one owning document — update that authority rather
than copying it elsewhere. Fast-moving counts (test totals, router/file/line
counts, patch versions) are deliberately not repeated here; point to manifests,
`just --list`, or dated historical snapshots instead.

## Current guides (authoritative)

| Document                                                       | Authority / owns                                                                 | Status                     |
| -------------------------------------------------------------- | -------------------------------------------------------------------------------- | -------------------------- |
| [architecture.md](./architecture.md)                           | System architecture, component/data flow, project structure, tech stack          | Current (authoritative)    |
| [deployment.md](./deployment.md)                               | Deployment topology and options, server environment, rate limits, observability  | Current (authoritative)    |
| [deployment-oracle.md](./deployment-oracle.md)                 | Oracle Cloud Always Free runbook, manual deploy steps, server backup/restore ops | Current (authoritative)    |
| [RELEASING.md](./RELEASING.md)                                 | Version policy, release checklist, release/deploy relationship (CD paused)       | Current (authoritative)    |
| [ci.md](./ci.md)                                               | CI workflows, action pinning, pre-commit/hooks, Docker build rationale           | Current (authoritative)    |
| [security.md](./security.md)                                   | Security headers/CSP, admin/reader auth separation, HTTP caching                 | Current (authoritative)    |
| [backup.md](./backup.md)                                       | Portable JSON backup/restore contract and server-backup pointers                 | Current (authoritative)    |
| [markdown-frontmatter.md](./markdown-frontmatter.md)           | Markdown export/import contract (frontmatter v2)                                 | Current (authoritative)    |
| [translations.md](./translations.md)                           | Translation-group invariants, language switching/SEO/search, admin health report | Current (authoritative)    |
| [content-health.md](./content-health.md)                       | Admin content health audit checks, thresholds, caps, and navigation links        | Current (authoritative)    |
| [search-router-integration.md](./search-router-integration.md) | Implemented CJK search routing, sidecar backfill, observability                  | Current (authoritative)    |
| [media-derivatives.md](./media-derivatives.md)                 | Responsive image derivative storage/API contract and backfill command            | Current (authoritative)    |
| [verification.md](./verification.md)                           | Invariants, property tests, proofs, and regression evidence                      | Current (authoritative)    |
| [agents/domain.md](./agents/domain.md)                         | How engineering skills consume domain docs                                       | Current (agent workflow)   |
| [agents/issue-tracker.md](./agents/issue-tracker.md)           | GitHub issue/PR tracker operations and wayfinding                                | Current (agent workflow)   |
| [agents/triage-labels.md](./agents/triage-labels.md)           | Triage role-to-label mapping                                                     | Current (agent workflow)   |
| [../frontend/aura/README.md](../frontend/aura/README.md)       | Aura frontend toolchain, dev proxy, environment variables                        | Current (component README) |
| [../infra/README.md](../infra/README.md)                       | Deployment-side infra files, deploy flow, what stays outside `infra/`            | Current (component README) |

## Historical snapshots (not current operating docs)

These notes record point-in-time experiments and measurements. They are kept
for rationale and tuning history; current behavior is owned by
[search-router-integration.md](./search-router-integration.md) and the current
guides above.

| Document                                                           | What it records                                                               | Status              |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------- | ------------------- |
| [cjk-search-prototype.md](./cjk-search-prototype.md)               | 50k-post prototype comparing `pg_trgm` and a CJK bigram sidecar (not shipped) | Historical snapshot |
| [cjk-selectivity-router.md](./cjk-selectivity-router.md)           | 50k-post selectivity-aware router prototype (pre-integration)                 | Historical snapshot |
| [search-selectivity-sampling.md](./search-selectivity-sampling.md) | Real-search-log sampling attempt and threshold-sweep findings                 | Historical snapshot |
| [search-router-benchmark.md](./search-router-benchmark.md)         | Integrated 50k benchmark and threshold decision (2026-12-10/12)               | Historical snapshot |
| [performance-baseline.md](./performance-baseline.md)               | Hot-path, bundle, Lighthouse, and frontend performance measurements (2026-12) | Historical snapshot |
| [code-reduction.md](./code-reduction.md)                           | 2026-12-16 code-reduction audit for the 50% request (no live line counts)     | Historical snapshot |

## Other entry points

- [../README.md](../README.md) / [../README.zh-CN.md](../README.zh-CN.md) — bilingual project entry.
- [../AGENTS.md](../AGENTS.md) — engineering rules and gotchas for agents.
- [../CHANGELOG.md](../CHANGELOG.md) / [../CHANGELOG.zh-CN.md](../CHANGELOG.zh-CN.md) — release history.
- [architecture diagram (PNG)](./x-blog-architecture.png) / [interactive HTML](./x-blog-architecture.html) — visual architecture assets.
- Root `justfile` (`just --list`) — single authority for the command surface.
