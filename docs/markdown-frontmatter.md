# Markdown export frontmatter (v1)

`GET /api/admin/posts/{id}/export` downloads one post as a UTF-8 Markdown
file named `<slug>.md`. The file is the portable import format: YAML
frontmatter followed by the post's stored Markdown body.

## Contract

```markdown
---
title: "A post title"
slug: "a-post-title"
status: "draft"
category: "AI"
tags: ["Python", "Rust"]
series: "deep-dive"
published_at: "2026-01-02T03:04:05+00:00"
---

# Body

The body starts immediately after the closing `---` delimiter.
```

| Field          | Presence      | Meaning                                      |
| -------------- | ------------- | -------------------------------------------- |
| `title`        | always        | Human-facing title                           |
| `slug`         | always        | Stable post slug; also the download filename |
| `status`       | always        | `draft`, `scheduled`, or `published`         |
| `category`     | when assigned | Category **name** (natural key)              |
| `tags`         | always        | Tag **names**, sorted; `[]` when none        |
| `series`       | when assigned | Series **slug** (natural key)                |
| `published_at` | when stored   | Stored `publish_at` as ISO 8601 UTC          |

## Rules

- Frontmatter is a single YAML document delimited by `---` lines.
- Values are emitted as JSON-encoded strings/arrays, which are valid YAML
  scalars. Importers may parse the file with any YAML parser.
- The body after the closing delimiter is **byte-for-byte** the stored
  Markdown, including its trailing newline and media references such as
  `/static/uploads/...`.
- The file contains no database IDs, author credentials, admin tokens, or
  other private fields.
- `status` and `published_at` describe the post at export time; importing the
  file always creates a draft and does not carry `published_at` over.
- Category names, tag names, and series slugs are natural keys. Import must
  resolve them explicitly and reject unknown values rather than silently
  creating or dropping them.
