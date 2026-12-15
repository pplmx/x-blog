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
  scalars. Importers may parse the file with any YAML parser. YAML-incompatible
  control characters are escaped while non-ASCII/astral text stays readable.
- The body after the closing delimiter is **byte-for-byte** the stored
  Markdown, including its trailing newline, an empty draft body, and media
  references such as `/static/uploads/...`.
- The file contains no database IDs, author credentials, admin tokens, or
  other private fields.
- `status` and `published_at` describe the post at export time; importing the
  file always creates a draft and does not carry `published_at` over.
- Category names, tag names, and series slugs are natural keys. Import must
  resolve them explicitly and reject unknown values rather than silently
  creating or dropping them.

## Import

- `POST /api/admin/posts/import/preview` validates a file and returns the
  draft that would be created; it never writes.
- `POST /api/admin/posts/import` creates that draft. Both endpoints are
  admin-only, accept `.md`/`.markdown` files up to 2 MB, and use the same
  parser and validation rules.
- Category names, tag names, and series slugs must already exist; unknown
  natural keys fail the import before any post is written.
- A slug collision returns 409 with the conflicting slug; edit the frontmatter
  and retry. A missing slug is derived with the editor's ASCII slug rule,
  including its deterministic fallback for pure-CJK and all-digit titles.
  Explicit all-digit slugs are rejected (the public route treats them as ids).
- Frontmatter is capped at 64,000 characters; files with NUL characters,
  non-string/null tag entries, or unknown/non-string keys are rejected with a
  422 field-level error. Both upload endpoints validate the final draft through
  the same post schema, so preview and creation agree.
- `status` and `published_at` are accepted for compatibility with exported
  files but ignored: imports always create `draft` posts with no publication
  timestamp.
- Unknown frontmatter fields are rejected rather than silently dropped.
