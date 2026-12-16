# Backup and restore contract

X-Blog has two complementary backup/restore surfaces:

- **Portable content snapshot (JSON)** — `GET /api/admin/backup` and
  `POST /api/admin/backup/restore`, documented here. This is the
  application-level contract for moving blog content between instances.
- **Single-post Markdown** — single-post export/import and its frontmatter
  contract live in [markdown-frontmatter.md](./markdown-frontmatter.md).
- **Server-level backups** — database dumps and upload archives for the Oracle
  Cloud deployment live in [deployment-oracle.md](./deployment-oracle.md) §7.

## JSON snapshot format

Both endpoints are superuser-only and rate-limited like the admin export.
`GET /api/admin/backup` returns an `x-blog-backup` v1 JSON document:

```json
{
  "format": "x-blog-backup",
  "version": 1,
  "exported_at": "2026-12-16T05:00:00",
  "categories": [{ "name": "AI" }],
  "tags": [{ "name": "Python" }],
  "series": [{ "title": "Deep dive", "slug": "deep-dive", "description": "..." }],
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
Categories, tags, and series are keyed by natural keys (name or slug); posts
are keyed by slug; comments carry an `import_key` and `parent_ordinal` for
thread reconstruction.

## Restore rules

- `POST /api/admin/backup/restore` accepts only `format: "x-blog-backup"` and
  `version: 1`; unknown formats/versions return 422.
- The restore is transactional: a mid-import error rolls back all changes, and
  the full import commits before the response is returned.
- Categories and tags upsert by name; series upsert by slug; posts upsert by
  slug. Existing posts are updated in place and their tag list is rebuilt to
  match the snapshot.
- Comments upsert by `(post, import_key)`, so re-importing the same snapshot is
  idempotent and does not duplicate threads. Parent comments are reconciled
  after all comments are inserted.
- Caps are enforced before any write: at most 20,000 posts and 100,000 total
  comments across them; larger payloads return 422.
- **No authentication or subscription data round-trips**: admin users, reader
  accounts, password hashes, tokens, and browser push subscriptions are
  excluded from snapshots. Reader-attributed comments restore as anonymous.
- `translation_group_key` round-trips for paired posts; older snapshots that
  omit the field preserve existing pairings. Invalid group keys or
  group/language conflicts return 422.
- Search bigrams and cache invalidation are maintained through the same post
  lifecycle as normal writes.
