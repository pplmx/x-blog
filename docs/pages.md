# Static pages CMS

Static pages are admin-curated Markdown documents served at `/pages/{slug}`
(privacy policy, terms, contact, changelog, ...). The manager lives at
`/admin/pages` and exposes create, inline edit, publish toggle, delete,
translation pairing, Markdown export/import, and per-page version history.

## Content model and visibility

- A page stores `title`, unique `slug`, `language` (`zh` or `en`), optional
  `translation_group_key`, Markdown `content`, and `published`.
- Drafts and unknown slugs return the same public 404 (no-oracle); drafts are
  also excluded from the public list, sitemap, and language switcher.
- A translation group holds at most one page per content language, enforced
  by the unique `(translation_group_key, language)` index and the shared
  `page_translations` service. Linking, unlinking, and translation-draft
  creation use the same service as the page editor.
- Page bodies render through the post Markdown pipeline (same sanitization,
  image metadata, and responsive image handling as posts).
- Slug changes record a one-hop `page` redirect so old links keep resolving
  while the target page remains public.

## Preview links

Draft pages can be shared for read-only preview without an admin session:

- `POST /api/admin/pages/{page_id}/preview-link` mints a purpose-scoped token
  (audience `x-blog-page-preview`, default lifetime 7 days via
  `PAGE_PREVIEW_EXPIRE_DAYS`) and returns `{id, token, path, expires_at}` with
  `path: "/preview/pages/{token}"`. Published pages return 400.
- `GET /api/admin/pages/{page_id}/preview-links` lists active links (newest
  first, without tokens), `DELETE .../preview-links/{link_id}` revokes one,
  and `DELETE .../preview-links` revokes all outstanding links for the page.
- `GET /api/preview/pages/{token}` returns the draft page with the same
  Markdown/image metadata shape as a public page. Every failure (expired,
  tampered, audience mismatch, revoked, deleted, published, creator lost
  admin access or changed credentials/language/slug) is a uniform 404. The
  response carries `Cache-Control: no-store`, `X-Robots-Tag: noindex, nofollow`,
  and `Referrer-Policy: no-referrer`; the frontend preview route
  `/preview/pages/{token}` repeats those document headers.

Preview links are bound to the page's language and slug at mint time. A
content-only edit keeps active links working, while publishing the page,
renaming it, or changing its language permanently revokes outstanding links
(so a later draft round-trip cannot revive them). Deleting an admin user or
changing an admin password also invalidates that creator's links. Preview
links are excluded from backup snapshots, consistent with other
purpose-scoped tokens.

## Admin manager

The `/admin/pages` page provides:

- Create/edit with language selection and a CJK-safe slug fallback.
- Publish/unpublish toggle and confirmed delete.
- Translation pairing: link an existing page by slug, create a translation
  draft in the other language, or unlink the pair.
- **Export Markdown** and **Import Markdown** actions. The import contract,
  frontmatter fields, validation limits, and draft-only behavior are defined
  in [markdown-frontmatter.md](./markdown-frontmatter.md#static-page-markdown-import).
- **Preview links** inside the inline editor for drafts (mint/copy, list,
  revoke one/all; described above).
- **Version history** inside the inline editor (described below).

## Version history

Each page mutation snapshots the editable fields (`title`, `slug`, `language`,
`content`, `published`) into append-only `page_revisions` rows. Snapshots are
captured on create, Markdown import, translation-draft creation, inline
update, and before a restore so restoring is itself undoable. The newest 100
revisions per page are retained, and deleting a page purges its revisions.
Translation-group pairing is structural metadata and is intentionally not
stored in revisions. Revision history is also excluded from portable JSON
snapshots and preserved across content restores ([backup.md](./backup.md)).

Restoring a revision:

- applies `title`, `slug`, `language`, `content`, and `published` to the live
  page;
- validates a restored language against the page's current translation group
  (422 if the group already has a page in that language);
- checks slug collisions (409) and records a slug redirect when the restore
  renames the page;
- snapshots the pre-restore state first, so the restore can be undone.

Admin endpoints (all admin-only; editor role is sufficient):

| Endpoint                                                          | Purpose                                                     |
| ----------------------------------------------------------------- | ----------------------------------------------------------- |
| `GET /api/admin/pages/{page_id}/revisions`                        | Newest-first revision summaries (bounded to 100)            |
| `GET /api/admin/pages/{page_id}/revisions/{revision_id}`          | Full revision snapshot (including content and metadata)     |
| `GET /api/admin/pages/{page_id}/revisions/{revision_id}/diff`     | Bounded line diff to the live page or `against_revision_id` |
| `POST /api/admin/pages/{page_id}/revisions/{revision_id}/restore` | Restore a snapshot and return the updated admin page detail |

The diff endpoint returns only line kinds, 1-based line numbers, line text,
and added/removed/truncated counts; it never returns full page fields. The
inline editor lazily loads history when expanded, shows the same bounded diff
view as the post editor, and asks for confirmation before restoring.

## Related contracts

- Public and agent-readable reads (page Markdown, `llms.txt`, MCP
  `list_pages` / `get_page`): [agent-surface.md](./agent-surface.md).
- Markdown export/import frontmatter: [markdown-frontmatter.md](./markdown-frontmatter.md#static-page-markdown-import).
- Whole-blog backup/restore includes page rows by slug:
  [backup.md](./backup.md).
