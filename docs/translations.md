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
