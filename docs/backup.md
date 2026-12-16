# Backup and restore contract

X-Blog has two complementary backup/restore surfaces:

- **Portable content snapshot (JSON)** — `GET /api/admin/backup` and
  `POST /api/admin/backup/restore`, documented here. This is the
  application-level contract for moving blog content and runtime settings
  between instances.
- **Single-post Markdown** — single-post export/import and its frontmatter
  contract live in [markdown-frontmatter.md](./markdown-frontmatter.md).
- **Server-level backups** — database dumps and upload archives for the Oracle
  Cloud deployment live in [deployment-oracle.md](./deployment-oracle.md) §7.

## JSON snapshot format (v2)

Both endpoints are superuser-only and rate-limited like the admin export.
`GET /api/admin/backup` returns an `x-blog-backup` v2 JSON document:

```json
{
  "format": "x-blog-backup",
  "version": 2,
  "exported_at": "2026-12-16T05:00:00",
  "categories": [{ "name": "AI" }],
  "tags": [{ "name": "Python" }],
  "series": [{ "title": "Deep dive", "slug": "deep-dive", "description": "..." }],
  "pages": [
    {
      "slug": "privacy",
      "title": "Privacy policy",
      "language": "en",
      "translation_group_key": null,
      "content": "...",
      "published": true,
      "created_at": "2026-01-01T00:00:00",
      "updated_at": "2026-01-02T03:04:05"
    }
  ],
  "slug_redirects": [
    {
      "kind": "page",
      "old_slug": "privacy-old",
      "new_slug": "privacy",
      "created_at": "2026-01-02T00:00:00"
    }
  ],
  "site_settings": [
    { "key": "auto_approve_reader_comments", "value": "true" }
  ],
  "posts": [
    {
      "slug": "a-post",
      "title": "A post",
      "language": "en",
      "translation_group_key": null,
      "content": "...",
      "excerpt": "...",
      "published": true,
      "pinned": false,
      "publish_at": "2026-01-02T03:04:05",
      "created_at": "2026-01-01T00:00:00",
      "updated_at": "2026-01-02T03:04:05",
      "cover_image": null,
      "views": 0,
      "likes": 0,
      "category": "AI",
      "tags": ["Python"],
      "series": "deep-dive",
      "series_order": 0,
      "comments": [
        {
          "import_key": "a-post#0",
          "nickname": "Reader",
          "email": "reader@example.com",
          "content": "Hello",
          "ip_address": null,
          "is_approved": true,
          "reviewed_at": null,
          "created_at": "2026-01-03T00:00:00",
          "parent_ordinal": null,
          "reader": false
        }
      ]
    }
  ]
}
```

Timestamps are naive UTC ISO 8601 strings. `exported_at` is informational.
Collections are sorted deterministically by natural key:

| Entity        | Natural key          | Fields                                                                                    |
| ------------- | -------------------- | ----------------------------------------------------------------------------------------- |
| Category      | `name`               | `name`                                                                                    |
| Tag           | `name`               | `name`                                                                                    |
| Series        | `slug`               | `title`, `slug`, `description`                                                            |
| Page          | `slug`               | `title`, language, translation group, `content`, `published`, timestamps                  |
| Slug redirect | `(kind, old_slug)`   | `kind` (`post`/`series`/`page`), `old_slug`, `new_slug`, `created_at`                     |
| Site setting  | `key`                | known runtime key, canonical boolean value (`true`/`false`)                               |
| Post          | `slug`               | content, language, translation group, taxonomy links, counters, publish state, timestamps |
| Comment       | `(post, import_key)` | author display fields, content, moderation state, `parent_ordinal`                        |

## Excluded data

The JSON snapshot is a portable content/config backup, not a full instance
image. The following never round-trip and are never emitted:

- admin users, reader accounts, password hashes, and session/access tokens
- password-reset tokens and 2FA secrets
- browser push subscriptions
- newsletter subscriber addresses/tokens
- preview links and other purpose-scoped tokens
- uploaded media files (the snapshot keeps media URL strings only)

Restore validates any v2 `site_settings` entry against the same whitelist and
boolean canonicalizer as the admin settings endpoint; an unknown key or invalid
value fails the restore with 422.

## Restore rules

- `POST /api/admin/backup/restore` accepts `format: "x-blog-backup"` and
  `version: 2` or `version: 1`; unknown formats/versions return 422.
- The restore is transactional: validation runs before writing where feasible,
  a mid-import error rolls back all changes, and the full import commits before
  the response is returned.
- Categories and tags upsert by name; series by slug; pages by slug; slug
  redirects by `(kind, old_slug)`; site settings by key; posts by slug.
  Existing posts are updated in place and their tag list is rebuilt to match
  the snapshot. Existing pages, redirects, and settings are updated in place.
- Comments upsert by `(post, import_key)`, so re-importing the same snapshot is
  idempotent and does not duplicate threads. Parent comments are reconciled
  after all comments are inserted.
- v1 snapshots remain restorable: omitted `pages`, `slug_redirects`, and
  `site_settings` sections (or v2 keys carried by a v1 document) leave those
  tables untouched, and omitted post or page
  `language`/`translation_group_key` fields preserve existing values instead of
  silently clearing them.
- **v2 restore validation happens before partial writes**: page entries require
  `slug`/`title`/`content`/`published` plus an optional supported `language`
  and canonical translation-group key; they reject NUL/invalid slugs, bad
  timestamps, and duplicate page slugs; redirects must use valid slugs, be one
  hop without cycles, and
  must not use a live or restored entity slug as `old_slug`; setting keys/values
  use the shared whitelist and boolean canonicalizer. Legacy categories/tags/
  series/posts/comments are also validated for field types, lengths, NULs,
  booleans, numeric counters, and comment-parent cycles before writes. Post
  language and translation-group assignments go through the shared translation
  invariant checks; page language and translation-group assignments use the
  same duplicate-language/format checks as admin page mutations and clear
  orphaned singleton group keys after restore. Post lifecycle writes go through
  the shared lifecycle helpers.
- Caps are enforced before any write: at most 20,000 posts, 100,000 total
  comments, 2,000 pages, 20,000 slug redirects, and 500 site settings; larger
  payloads return 422.
- **No authentication or subscription data round-trips**: admin users, reader
  accounts, password hashes, tokens, and browser push subscriptions are
  excluded from snapshots. Reader-attributed comments restore as anonymous.
- Post broadcast/fan-out uses the same publish-transition semantics as fresh
  writes. Public read caches (posts, feeds/sitemap, series, search, upload
  references, categories, tags, and view/like counters) are invalidated after
  the commit.
- The restore response returns per-entity counts: `categories`, `tags`,
  `series`, `pages_created`, `pages_updated`, `redirects_created`,
  `redirects_updated`, `settings_restored`, `posts_created`, `posts_updated`,
  `comments_created`, and `comments_skipped`. The admin dashboard summarizes
  these counts and surfaces validation errors inline.
