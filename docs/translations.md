# Translation health review

The admin translation-health report (`GET /api/admin/translations/health`)
reviews the bilingual health of post translation groups. It is an authenticated
admin surface (`get_current_admin`, so editors are allowed) and never exposes
unpublished content publicly. The UI lives at `/admin/translations`.

## Grouping

A post's `translation_group_key` defines its translation group; the database
unique index allows at most one post per content language (zh/en) in a group.
Unpaired posts (NULL key) are **not** merged with each other: each is reviewed
as its own singleton group so an untranslated post is reported as missing its
counterpart. A keyed group that currently holds only one member is treated the
same way.

## Findings and thresholds

Every group is classified with the shared `post_status` helper
(`draft` / `scheduled` / `published`). A group is returned in `findings` only
when at least one issue applies; clean pairs are excluded from `findings` but
still counted in `coverage`.

| Issue                 | Rule                                                                                                                                                                                                                                               |
| --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `missing_counterpart` | One of the supported content languages (`zh`, `en`) has no post in the group. Reported in `missing_languages`.                                                                                                                                     |
| `visibility_mismatch` | Members disagree on editor-facing status (`published` paired with `draft` or `scheduled`, or `draft` paired with `scheduled`).                                                                                                                     |
| `drift`               | The newest and oldest `updated_at` timestamps in the group differ by **at least 24 hours** (`TRANSLATION_DRIFT_HOURS = 24`, inclusive threshold: exactly 24 h is flagged). If fewer than two members have an `updated_at`, drift is not evaluated. |

The threshold is returned as `drift_threshold_hours` and is owned by
`app.services.translations`; keep this document in sync if it changes.

## Response

- `coverage` — `total_groups`, `total_posts`, `complete_groups` (all supported
  languages present), `healthy_groups` (no issue), `flagged_groups`, and one
  count per issue type (`missing_counterpart_groups`,
  `visibility_mismatch_groups`, `drift_groups`).
- `findings` — each flagged group carries `group_key` (NULL for an unpaired
  singleton), `issues`, `missing_languages`, `drift_seconds` (absolute
  difference between the group's newest and oldest `updated_at` when
  computable), and its `posts`.
- Each post entry includes `id`, `title`, `slug`, `language`, `status`,
  `published`, `publish_at`, `created_at`, `updated_at`, and `editor_path`
  (`/admin/posts/{id}`).

## Actions

The UI opens existing posts through `editor_path` and creates a missing
counterpart by calling the existing
`POST /api/admin/posts/{source_id}/translations/new` endpoint with the target
language. That endpoint owns the translation business rules (different
language, one post per language per group, slug derivation, draft creation),
so the report adds no parallel validation path. Unlinked source posts are
paired by the existing translation service when the draft is created.

## Dialect parity

The report reads all posts in one query and performs grouping/classification in
Python using `post_status`, avoiding dialect-specific date or string SQL. The
backend tests in `tests/test_translation_health.py` run unchanged under both
SQLite and PostgreSQL (`just test-backend-postgres`).

## Static pages

Static pages carry a `language` and an optional `translation_group_key` using
the same pairing rules as posts: a unique `(translation_group_key, language)`
index allows at most one page per content language in a group, and ungrouped
pages keep `NULL`. The admin Pages manager can filter by language, create an
opposite-language draft, and link/unlink existing pages by id or slug.

### Public language switcher and SEO

A published page's public detail (`GET /api/pages/{slug}`) includes
`language` and `translations` — **published** peers only, never drafts (the
same no-oracle 404 rule applies to unpublished slugs). The `/pages/{slug}`
detail renders a language switcher with the current language marked and links
to each published translation.

Page SEO follows the post rules:

- The page URL is its own canonical (`/pages/{slug}`), independent of the
  translation group.
- A translated page emits `hreflang` alternates for every published member
  (including itself) plus `x-default` pointing at the configured default
  content language (`default_post_language`) or the only published member when
  that default is absent; unpaired pages emit no alternate links.
- `og:locale` comes from the page's content language (`zh_CN` / `en_US`) and
  `og:locale:alternate` lists the other published content languages, not the
  UI locale.

### Sitemap

`/sitemap.xml` lists published pages only and emits the same `xhtml:link`
alternate set per page group as posts, restricted to published members. Page
writes, translation link/unlink, and publish/unpublish clear the shared feed
cache so the sitemap reflects the change immediately.

### Public link list and footer

`GET /api/pages` returns published pages only (identity + language; no body).
An optional `language=zh|en` parameter narrows the list to that content
language so a translated page pair contributes a single variant. The footer
requests pages for the active UI language and filters defensively so draft
rows or duplicate slugs never appear as links.

### Search and suggestions

- `GET /api/search/all` accepts the existing optional `language=zh|en` filter;
  when present it narrows both posts and static pages (series and authors have
  no content language and stay neutral). Without `language`, all languages are
  returned unchanged. Draft pages never enter search results.
- Combined-search page rows expose `language`-filtered titles/content counts
  and pagination totals through the same filtered window.
- `GET /api/search/suggest` includes published page titles in its vocabulary
  (`kind: "page"`); the optional `language` filter scopes page titles (and the
  existing taxonomy/post-title vocabulary) to that content language, while
  unfiltered suggestions keep all languages. Draft page titles are never
  suggested.

Backend coverage lives in `tests/test_pages.py`, `tests/test_rss.py`, and
`tests/test_search_language.py`; frontend coverage lives in the page detail,
footer, SEO composable, and public pages API specs.
