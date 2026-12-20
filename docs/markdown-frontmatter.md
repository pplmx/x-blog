# Markdown export frontmatter (v2)

`GET /api/admin/posts/{id}/export` downloads one post as a UTF-8 Markdown
file named `<slug>.md`. The file is the portable import format: YAML
frontmatter followed by the post's stored Markdown body.

## Contract

```markdown
---
title: "A post title"
slug: "a-post-title"
status: "draft"
language: "zh"
translation_group: "0123456789abcdef0123456789abcdef"
category: "AI"
tags: ["Python", "Rust"]
series: "deep-dive"
published_at: "2026-01-02T03:04:05+00:00"
---

# Body

The body starts immediately after the closing `---` delimiter.
```

| Field               | Presence              | Meaning                                                   |
| ------------------- | --------------------- | --------------------------------------------------------- |
| `title`             | always                | Human-facing title                                        |
| `slug`              | always                | Stable post slug; also the download filename              |
| `status`            | always                | `draft`, `scheduled`, or `published`                      |
| `language`          | always                | Content language: `zh` or `en`                            |
| `translation_group` | when paired           | Opaque 32-character lowercase hex key shared by the pair  |
| `category`          | when assigned         | Category **name** (natural key)                           |
| `tags`              | always                | Tag **names**, sorted; `[]` when none                     |
| `series`            | when assigned         | Series **slug** (natural key)                             |
| `published_at`      | when stored           | Stored `publish_at` as ISO 8601 UTC                       |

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
- `translation_group` is written only when the exported post currently has a
  paired translation. Unpaired posts (including a temporarily single-member
  group) omit it.
- v1 files that omit `language` and `translation_group` remain valid: import
  uses the configured `DEFAULT_POST_LANGUAGE` (default `zh`) and leaves the
  draft unpaired.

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
  including its deterministic fallback for titles with no ASCII alphanumerics.
- `language` must be `zh` or `en`; `translation_group` must be a 32-character
  lowercase hex key. Invalid values return a 422 field-level error before any
  write, matching the v1 frontmatter/natural-key validation behavior.
- Importing a file whose `translation_group` already has members joins that
  group. If a post in the same language already belongs to the group, both
  preview and import return a 409 conflict without mutating anything. Importing
  two paired files in either order therefore recreates the translation pairing;
  the first file creates the group and the second joins it.
- The preview surfaces the resolved `language`, the `translation_group` key,
  and whether the draft will join an existing group.
- `status` and `published_at` are accepted for compatibility with exported
  files but ignored: imports always create `draft` posts with no publication
  timestamp.
- Frontmatter is capped at 64,000 characters; files with NUL characters,
  non-string/null tag entries, or unknown/non-string keys are rejected with a
  422 field-level error. Both upload endpoints validate the final draft through
  the same post schema, so preview and creation agree.
- Unknown frontmatter fields are rejected rather than silently dropped.

## Static page Markdown export

The static pages CMS (manager, translation pairing, and version history) is
documented in [pages.md](./pages.md).

`GET /api/admin/pages/{id}/export` downloads one static page as UTF-8
Markdown named `<slug>.md` (`page-<id>.md` if the slug sanitizes to empty).
It round-trips through the page importer (see
[Static page Markdown import](#static-page-markdown-import)): the frontmatter
carries an explicit `kind: "page"` field that the post importer rejects as
unknown.

```markdown
---
kind: "page"
title: "Privacy Policy"
slug: "privacy"
status: "published"
language: "zh"
translation_group: "0123456789abcdef0123456789abcdef"
---

## Body
```

| Field               | Presence    | Meaning                                                            |
| ------------------- | ----------- | ------------------------------------------------------------------ |
| `kind`              | always      | Always `"page"`; distinguishes page exports from post import files |
| `title`             | always      | Human-facing title                                                 |
| `slug`              | always      | Stored page slug; also the download filename                       |
| `status`            | always      | `draft` or `published`                                             |
| `language`          | always      | Content language: `zh` or `en`                                     |
| `translation_group` | when paired | Opaque 32-character lowercase hex key shared by the pair           |

The body after the closing `---` delimiter is byte-for-byte the stored
Markdown, including trailing newlines. The admin pages manager exposes an
**Export Markdown / 导出 Markdown** row action that downloads this file.

## Static page Markdown import

`POST /api/admin/pages/import/preview` and `POST /api/admin/pages/import`
accept a UTF-8 page Markdown file (`.md`/`.markdown`, max 2 MB) as multipart
field `file`. The preview validates the file and returns `PageImportPreview`
without writing;
the import endpoint re-validates and creates a **draft** page, never
publishing it. Both endpoints are admin-only and rate-limited.

- `kind` is required and must equal `"page"`.
- Allowed frontmatter fields are `kind`, `title`, `slug`, `status`,
  `language`, and `translation_group`; unknown fields are rejected with 422.
- `title` is required; `slug` is optional and derived with the same
  CJK-safe hash fallback as the editor (using the `page-` prefix). Slugs
  already used by a page return 409.
- `status` accepts `draft` or `published` for compatibility with exports,
  but import always creates a draft.
- `language` defaults to the site default language and must be `zh` or `en`.
- `translation_group` is an optional 32-character lowercase hex key. When
  present, the preview reports whether it joins an existing page group;
  adding a second page in the same language to that group returns 409.
- The body after the closing `---` delimiter is preserved byte-for-byte.

The admin pages manager exposes an **Import Markdown / 导入 Markdown** file
picker with a preview of the draft and an explicit confirmation step.
