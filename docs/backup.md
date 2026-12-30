# Backup and restore contract

X-Blog has several complementary backup/restore surfaces:

- **Portable content snapshot (JSON)** — `GET /api/admin/backup`,
  `POST /api/admin/backup/preview`, and `POST /api/admin/backup/restore`,
  documented here. This is the application-level contract for moving blog
  content and runtime settings between instances.
- **Portable media archive (ZIP)** — `GET /api/admin/backup/media` and
  `POST /api/admin/backup/media/restore`, documented below. This moves every
  uploaded original and responsive derivative with a versioned checksummed
  manifest while excluding database data, credentials, and unrelated files.
  Successful archive restores are recorded in the admin audit log.
- **Single-post Markdown** — single-post export/import and its frontmatter
  contract live in [markdown-frontmatter.md](./markdown-frontmatter.md).
- **Server-level backups** — database dumps and upload archives for the Oracle
  Cloud deployment live in [deployment-oracle.md](./deployment-oracle.md) §7.

## JSON snapshot format (v2)

All three endpoints are superuser-only and rate-limited like the admin export.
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
      "is_manual": true,
      "enabled": true,
      "created_at": "2026-01-02T00:00:00"
    }
  ],
  "site_settings": [
    { "key": "auto_approve_reader_comments", "value": "true" }
  ],
  "media_metadata": [
    {
      "url": "/static/uploads/2026/12/0f7c...e1.jpg",
      "alt_text": "A sunset over the bay",
      "caption": "Shot from the west ridge"
    }
  ],
  "comment_block_rules": [
    { "kind": "keyword", "value": "buy now" },
    { "kind": "domain", "value": "spam.example.com" }
  ],
  "post_templates": [
    {
      "name": "Weekly digest",
      "description": "Recurring weekly roundup scaffold",
      "title": "Weekly digest",
      "slug": "weekly-digest",
      "body": "## Highlights\n\n- ",
      "category_name": "AI",
      "tags": ["Python"],
      "series_slug": "deep-dive",
      "created_at": "2026-01-01T00:00:00",
      "updated_at": "2026-01-02T03:04:05"
    }
  ],
  "webmentions": [
    {
      "post": "a-post",
      "source_url": "https://other.example/note",
      "target_url": "https://blog.example/posts/a-post",
      "source_title": "A note",
      "source_ip": "203.0.113.5",
      "status": "approved",
      "reject_reason": null,
      "created_at": "2026-01-03T00:00:00",
      "reviewed_at": "2026-01-03T01:00:00"
    }
  ],
  "webmention_outbox": [
    {
      "post": "a-post",
      "source_url": "https://blog.example/posts/a-post",
      "target_url": "https://other.example/note",
      "endpoint_url": "https://other.example/webmention",
      "status": "sent",
      "attempts": 1,
      "response_status": 202,
      "last_error": null,
      "last_attempt_at": "2026-01-03T02:00:00",
      "created_at": "2026-01-03T02:00:00",
      "updated_at": "2026-01-03T02:00:00"
    }
  ],
  "post_manifests": [
    {
      "post": "a-post",
      "version": 2,
      "publication_sha256": "<64-char sha256>",
      "manifest_sha256": "<64-char sha256>",
      "canonical_json": "{...canonical manifest JSON...}",
      "signature": "<unpadded base64url Ed25519 signature>",
      "key_id": "ed25519:0123456789abcdef",
      "public_key": "<unpadded base64url raw public key>",
      "signed_at": "2026-01-03T02:00:00"
    }
  ],
  "publication_ledger": [
    {
      "sequence": 1,
      "entry_hash": "<64-char sha256>",
      "canonical_json": "{...canonical ledger entry JSON...}",
      "signature": "<unpadded base64url Ed25519 signature>",
      "key_id": "ed25519:0123456789abcdef",
      "public_key": "<unpadded base64url raw public key>",
      "recorded_at": "2026-01-03T02:00:00"
    }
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
      "ai_assisted": false,
      "comments_enabled": true,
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
          "quote": null,
          "ip_address": null,
          "is_approved": true,
          "is_featured": false,
          "is_author_reply": false,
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

| Entity         | Natural key          | Fields                                                                                                                       |
| -------------- | -------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Category       | `name`               | `name`                                                                                                                       |
| Tag            | `name`               | `name`                                                                                                                       |
| Series         | `slug`               | `title`, `slug`, `description`                                                                                               |
| Page           | `slug`               | `title`, language, translation group, `content`, `published`, timestamps                                                     |
| Slug redirect  | `(kind, old_slug)`   | `kind` (`post`/`series`/`page`), `old_slug`, `new_slug`, `is_manual`, `enabled`, `created_at`                                |
| Site setting   | `key`                | known runtime key, canonical boolean value (`true`/`false`)                                                                  |
| Media metadata | `url`                | canonical original upload URL, trimmed plain-text `alt_text` and `caption`                                                   |
| Block rule     | `(kind, value)`      | `kind` (`keyword`/`domain`), normalized `value`                                                                              |
| Post template  | `name`               | description, optional title/slug, Markdown `body`, taxonomy natural keys, timestamps                                         |
| Webmention     | `(post, source_url)` | post slug, source/target URLs, source title/IP, moderation status/reason, timestamps                                         |
| Outbox entry   | `(post, target_url)` | post slug, source/target/endpoint URLs, status, attempts, response/error, timestamps                                         |
| Post manifest  | `(post, version)`    | publication/manifest SHA-256, canonical JSON, Ed25519 signature, key id, public key, signed timestamp                        |
| Ledger entry   | `sequence`           | canonical entry JSON, entry hash, Ed25519 signature, key id/public key, recorded timestamp                                   |
| Post           | `slug`               | content, language, translation group, taxonomy links, counters, publish state, `ai_assisted`, `comments_enabled`, timestamps |
| Comment        | `(post, import_key)` | author display fields, content, `quote`, moderation state (`is_approved`/`is_featured`/`is_author_reply`), `parent_ordinal`  |

## Excluded data

The JSON snapshot is a portable content/config backup, not a full instance
image. The following never round-trip and are never emitted:

- admin users, reader accounts, password hashes, and session/access tokens
- password-reset tokens and 2FA secrets
- browser push subscriptions
- newsletter subscriber addresses/tokens (a superuser can explicitly export
  subscriber rows via `/api/export/newsletter.csv`, which never includes the
  secret confirmation token)
- preview links and other purpose-scoped tokens
- page revision history (`page_revisions`) — edit snapshots stay instance-local
  and are preserved across content restores
- uploaded media files (the snapshot keeps media metadata URLs, alt text, and
  captions only — never the image bytes or derivatives)
- admin audit log entries (`audit_logs`) — instance-local security records,
  excluded from snapshots and preserved across content restores
- the publication manifest signing private key — manifests export only their
  signatures, public keys, and canonical payloads; the signing key stays in
  server configuration

Webmention moderation and outbox rows are included because they are part of
admin-managed content state; like comment `ip_address`, the superuser-only
snapshot carries `source_ip` and `source_title`. Restoring those records never
fetches external URLs, verifies sources, or sends Webmentions — it only restores
the recorded moderation/delivery state.

Restore validates any v2 `site_settings` entry against the same whitelist and
boolean canonicalizer as the admin settings endpoint; an unknown key or invalid
value fails the restore with 422. Restore validates v2 `comment_block_rules`
entries with the same normalization and domain/keyword rules as the admin
endpoint; invalid or duplicate rules fail the restore with 422 before any
writes.

## Restore preview

- `POST /api/admin/backup/preview` accepts the same JSON snapshot body as
  restore and runs the identical validation and cap checks (format/version,
  entity rules, page/post translation invariants, redirects, site settings,
  and collection limits). It returns the same 422
  errors as restore, or the planned per-entity counts plus a `warnings` list
  stating that existing content not present in the snapshot is preserved.
- Preview is strictly read-only: it performs no database writes, cache
  invalidation, notification fan-out, or preview-link revocation.

## Restore rules

- `POST /api/admin/backup/restore` accepts `format: "x-blog-backup"` and
  `version: 2` only; unknown formats/versions return 422.
- The restore is transactional: validation runs before writing where feasible,
  a mid-import error rolls back all changes, and the full import commits before
  the response is returned.
- Categories and tags upsert by name; series by slug; pages by slug; slug
  redirects by `(kind, old_slug)` (preserving `is_manual` and `enabled`); site
  settings by key; comment block rules by `(kind, value)`; post templates by
  name; posts by slug; Webmentions by `(post, source_url)`; Webmention outbox
  entries by `(post, target_url)`; publication manifests by `(post, version)`;
  local publication ledger entries by `sequence` (existing newer entries are
  preserved and snapshot entries must match the overlap).
  Existing posts are updated in place and their tag list is rebuilt to match
  the snapshot. Existing pages, redirects, settings, block rules, and post
  templates are updated in place. Omitted Webmention/outbox rows are preserved.
- Media metadata upserts by canonical original upload `url`, so re-importing
  the same snapshot is idempotent. Omitting an existing URL leaves its metadata
  untouched; an entry whose `alt_text` and `caption` are both empty clears it.
- Comment block rules upsert by `(kind, value)` and are idempotent; omitting a
  rule leaves existing rules untouched.
- Comments upsert by `(post, import_key)`, so re-importing the same snapshot is
  idempotent and does not duplicate threads. Parent comments are reconciled
  after all comments are inserted.
- **v2 restore validation happens before partial writes**: page entries require
  `slug`/`title`/`content`/`published` plus an optional supported `language`
  and canonical translation-group key; they reject NUL/invalid slugs, bad
  timestamps, and duplicate page slugs; redirects must use valid slugs, be one
  hop without cycles, and must not use a live or restored entity slug as
  `old_slug`. Redirect `is_manual`/`enabled` flags are required booleans;
  disabled redirects keep their status without being treated as active
  hops; setting keys/values
  use the shared whitelist and boolean canonicalizer. `post_templates` entries
  require a unique bounded `name`, a non-empty bounded Markdown `body` with no
  NUL/control characters, optional bounded title/slug/description and taxonomy
  natural keys, and valid timestamps; invalid or duplicate names fail the
  restore with 422 before any writes. `media_metadata` entries
  require a canonical original upload URL (not a derivative or external URL),
  unique URLs, and trimmed plain-text `alt_text`/`caption` within their length
  bounds with no NUL/control characters; block rules use the shared
  normalization/validation and reject duplicates. Categories/tags/series/
  posts/comments are also validated for field types, lengths, NULs,
  booleans, numeric counters, and comment-parent cycles before writes. A post
  referencing a category/tag/series natural key that exists neither in the
  snapshot nor in the database fails with 422 instead of silently dropping the
  link. Post
  language and translation-group assignments go through the shared translation
  invariant checks; page language and translation-group assignments use the
  same duplicate-language/format checks as admin page mutations and clear
  orphaned singleton group keys after restore. Post lifecycle writes go through
  the shared lifecycle helpers.
- Webmention entries require a known existing or restored post slug, valid
  HTTP(S) source/target URLs, a `pending`/`approved`/`rejected` status, bounded
  title/IP/reject-reason fields, unique `(post, source_url)` keys, and valid
  timestamps; outbox entries require a known post slug, valid HTTP(S)
  source/target/optional endpoint URLs, a `pending`/`sent`/`failed` status,
  non-negative attempts, an optional 100–599 response status, bounded error
  text, unique `(post, target_url)` keys, and valid timestamps.
- Publication manifest entries require a known existing or restored post slug,
  positive version, lowercase SHA-256 publication/manifest digests, canonical
  JSON matching the manifest schema/canonicalization/version/key id/signed
  timestamp, a matching publication digest, a valid key id derived from the
  embedded raw public key, a valid Ed25519 signature, and a continuous
  `previous_manifest_sha256` hash chain starting at version 1 (`null`
  predecessor). Manifest records are immutable: re-importing identical entries
  is idempotent, while a snapshot entry for an existing `(post, version)` with
  different data fails with 422 instead of rewriting history.
- Local publication ledger entries must start at sequence 1 and be contiguous;
  each entry requires canonical JSON matching the ledger entry schema/event/
  key id/recorded time, a matching `entry_hash`, a valid Ed25519 signature, a
  valid post slug/version/manifest SHA-256, and a continuous
  `previous_entry_hash` chain starting at `null`. Entries are retained without
  requiring the referenced manifest to still exist, so deleted-post history
  restores losslessly; conflicts with existing sequences fail with 422.
- Caps are enforced before any write: at most 20,000 posts, 100,000 total
  comments, 2,000 pages, 20,000 slug redirects, 500 site settings, 20,000 media
  metadata entries, 500 comment block rules, 500 post templates, 20,000
  Webmentions, 20,000 Webmention outbox entries, 20,000 publication manifests,
  and 20,000 publication ledger entries; larger payloads return 422.
- **No authentication or subscription data round-trips**: admin users, reader
  accounts, password hashes, tokens, and browser push subscriptions are
  excluded from snapshots. Reader-attributed comments restore as anonymous.
- Post broadcast/fan-out uses the same publish-transition semantics as fresh
  writes. Public read caches (posts, feeds/sitemap, series, search, upload
  references, categories, tags, and view/like counters) are invalidated after
  the commit.
- The restore response returns per-entity counts: `categories`, `tags`,
  `series`, `pages_created`, `pages_updated`, `redirects_created`,
  `redirects_updated`, `settings_restored`, `media_metadata_restored`,
  `block_rules_restored`, `templates_created`, `templates_updated`,
  `posts_created`, `posts_updated`, `comments_created`, `comments_skipped`,
  `webmentions_restored`, `webmention_outbox_restored`, `manifests_restored`,
  and `ledger_entries_restored`.
  The admin dashboard summarizes these counts and surfaces validation errors
  inline. The dashboard previews a selected backup
  file first, shows the planned counts and warnings, keeps confirmation
  disabled until preview succeeds, and lets the operator cancel without
  changing any data.
- **Audit log persistence**: `audit_logs` rows are never part of the snapshot
  and a content restore never deletes them. After a successful restore commits,
  the API appends a `backup.restore` audit event; a media archive restore
  similarly appends `media_archive.restore`. Failed restores do not emit a
  success event.

## Portable media archive format (v1)

The admin dashboard backup card offers a media-archive download and restore
alongside the JSON snapshot. Both endpoints are superuser-only and rate-limited
like the JSON backup (`RATE_LIMIT_EXPORT`). The archive is a ZIP file with a
versioned, checksummed manifest:

```text
manifest.json
uploads/2026/12/0f7c...e1.jpg
uploads/2026/12/0f7c...e1-w480.webp
uploads/2026/12/0f7c...e1-w960.avif
```

`manifest.json` is a single UTF-8 JSON object:

```json
{
  "format": "x-blog-media-archive",
  "version": 1,
  "exported_at": "2026-12-16T05:00:00",
  "files": [
    {
      "path": "uploads/2026/12/0f7c...e1.jpg",
      "size": 123456,
      "sha256": "64 lowercase hex characters"
    }
  ]
}
```

| Field         | Meaning                                                             |
| ------------- | ------------------------------------------------------------------- |
| `format`      | Always `x-blog-media-archive`; any other value is rejected          |
| `version`     | Archive format version; this contract defines version `1` only      |
| `exported_at` | Informational naive-UTC ISO 8601 timestamp                          |
| `files`       | Deterministically sorted manifest entries                           |
| `path`        | Archive-relative managed upload path (`uploads/YYYY/MM/<filename>`) |
| `size`        | Exact stored file size in bytes                                     |
| `sha256`      | Lowercase SHA-256 digest of the stored file bytes                   |

### Export contract

- `GET /api/admin/backup/media` returns `application/zip` with an attachment
  filename (`x-blog-media-YYYY-MM-DD.zip`).
- It includes every managed upload file under `static/uploads/YYYY/MM/`:
  originals (`<uuid>.<jpg|jpeg|png|gif|webp>`) and responsive derivatives
  (`<uuid>-w<width>.<webp|avif>`), sorted by path. File bytes are stored
  unchanged; responsive derivatives are not regenerated during export.
- It excludes database rows, admin/reader credentials, avatars
  (`static/avatars/`), hidden/temporary files, symlinks, and any static file
  outside the managed upload path contract.
- The download is built in a temporary file and removed after the response; an
  upload tree with no files still produces a valid archive with an empty
  `files` list.

### Restore contract

- `POST /api/admin/backup/media/restore` accepts `multipart/form-data` with one
  `file` part containing the ZIP archive.
- Validation happens before any file is written into `static/uploads/`, and the
  whole archive is staged in a temporary directory that is removed on success
  and failure. Rejected input returns 422 (413 for an archive over the byte
  cap); conflicts return 409:
    - manifest must exist exactly once, be valid JSON, and use `format:
      "x-blog-media-archive"` and `version: 1`;
    - every manifest entry must be unique and match a managed upload path
      (`uploads/YYYY/MM/<uuid>.<ext>` or its derivative contract); absolute paths,
      `..` traversal, backslashes, NULs, nested directories, hidden files, and
      unrelated files are rejected;
    - archive entries and manifest entries must match one-to-one — missing,
      unexpected, duplicate, directory, encrypted, or symlink entries are
      rejected without extraction via any unsafe path;
    - declared/actual sizes and SHA-256 checksums must match;
    - caps are enforced before staging/commit: 128 MiB archive upload, 20,000
      files, 256 MiB total uncompressed bytes, and 8 MiB manifest.
- After staging and verification, each file is compared against the existing
  upload tree:
    - absent files are written atomically;
    - existing files with identical bytes are skipped (counted as skipped);
    - any existing file that differs aborts the whole restore with 409 and lists
      the conflicting paths; no new files from that archive are written and
      existing files are untouched;
    - destination symlinks are treated as conflicts.
- A clean archive restore is idempotent: re-running it restores 0 files and
  skips every file. The response reports `{ "restored": n, "skipped": n,
  "total": n }`, and the dashboard displays those counts.
- A successful commit invalidates the upload-reference cache; restored files
  are immediately served through the existing `/static/uploads/...` mount and
  appear in the media library API with derivative metadata. Archives may omit
  derivatives; run `just media-backfill` locally or
  `docker compose exec -T backend python scripts/backfill_image_derivatives.py`
  on a Compose deployment (see [media-derivatives.md](./media-derivatives.md))
  to regenerate missing variants idempotently after restore.
