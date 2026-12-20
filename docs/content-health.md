# Content health audit

The admin content health audit surfaces actionable content defects without any
outbound network access. It is served by the admin-only endpoint
`GET /api/admin/content-health` (superuser or editor admin role; never exposed
on a public API) and rendered at `/admin/content-health` from the admin
sidebar. The admin dashboard panel supports loading/empty/error states, a
refresh action, and direct links to the affected post editor, pages manager,
media library, or redirect target management area.

## Response shape and bounds

- `summary` holds the exact count for each defect class and their total.
- Each finding list is capped by `limit` (query parameter `1..100`, default
  `50`). The exact total remains in `summary`; the UI shows a truncation notice
  when a list is capped. `limits.finding_limit` reports the applied cap.
- Ordering is deterministic:
    - broken links, missing media, missing alt text: `(source_kind, source_id,
      target/src/url)`;
    - unreferenced uploads: URL ascending;
    - stale drafts: last activity timestamp ascending, then post/page id;
    - invalid redirects: `(kind, old_slug, id)`.
- The scan reads only the database and the local `static/uploads/` directory;
  it never performs HTTP requests. Links to external origins are ignored.

## Checks

| Check                  | What it inspects                                                                                | Threshold / rule                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ---------------------- | ----------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `broken_links`         | Markdown links in all post and page content (drafts included)                                   | Same-origin `/posts/{slug-or-id}`, `/pages/{slug}`, and `/series/{slug}` links only. A target that exists but is not publicly visible is `unpublished`; a missing target (after following one valid slug redirect hop) is `missing`. External URLs, protocol-relative URLs, fragments, query-only differences, relative document links, and links inside code spans/fences are ignored. Deduplicated per source+target with the target path. |
| `missing_media`        | `/static/uploads/YYYY/MM/<uuid>.<ext>` references in post/page content and post `cover_image`   | Flagged when the referenced file is absent from `static/uploads/`. One finding per source+URL.                                                                                                                                                                                                                                                                                                                                               |
| `missing_alt_text`     | Rendered Markdown images in post/page content (inline, reference-style, and raw `<img>` output) | Flagged when `alt` is missing or whitespace-only. One finding per source+image src.                                                                                                                                                                                                                                                                                                                                                          |
| `unreferenced_uploads` | Files under `static/uploads/YYYY/MM/`                                                           | Flagged when no post/page content or post `cover_image` references the canonical URL.                                                                                                                                                                                                                                                                                                                                                        |
| `stale_drafts`         | Unpublished posts (`published = false`)                                                         | Flagged when last activity (`updated_at`, falling back to `created_at`) is strictly older than **30 days** (`limits.stale_draft_days = 30`). Published and scheduled posts are excluded.                                                                                                                                                                                                                                                     |
| `stale_page_drafts`    | Unpublished static pages (`published = false`)                                                  | Flagged with the same **30 days** threshold (`limits.stale_draft_days = 30`); published pages are excluded. Findings carry `page_id`, `title`, `slug`, `last_updated_at`, and `age_days`.                                                                                                                                                                                                                                                    |
| `invalid_redirects`    | Every enabled `slug_redirects` row                                                              | Flagged for `self_loop` (`old_slug == new_slug`), `shadowed` (a live post/page/series already owns `old_slug`), `chain` (`new_slug` is itself the `old_slug` of another redirect of the same kind), `target_missing`, or `target_unpublished` (post/page target is not publicly visible). A one-hop redirect to a publicly visible target is valid; disabled rows are ignored.                                                               |

## Frontend navigation

- Broken link / missing media / missing alt / stale draft findings link to the
  source post editor (`/admin/posts/{id}`) or pages manager (`/admin/pages`);
  stale page draft findings also open the pages manager.
- Missing media and unreferenced upload findings also link to the media
  library, with unreferenced uploads pre-filtering by filename via
  `/admin/media?q=<filename>`.
- Invalid redirect findings link to the affected target post editor when a
  target row exists, otherwise to the kind's management area (`/admin/posts`,
  `/admin/pages`, `/admin/series`).
