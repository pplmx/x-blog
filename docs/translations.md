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
backend tests in `tests/content/test_translation_health.py` run unchanged under both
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

Backend coverage lives in `tests/content/test_pages.py`, `tests/public/test_rss.py`, and
`tests/search/test_search_language.py`; frontend coverage lives in the page detail,
footer, SEO composable, and public pages API specs.

## AI translation drafts, excerpt suggestions, and review suggestions (default off, remote API)

The editor can optionally generate a counterpart draft with a remote model API
using one of three request/response formats: OpenAI-compatible Chat Completions
(`chat-completions`, default), OpenAI Responses API (`responses`), or Anthropic
Messages API (`anthropic-messages`). There is no self-hosted model runtime and
no local model deployment; the backend only makes an outbound HTTPS request to
the operator-configured API when an admin explicitly clicks the action.

### Configuration

Backend env (all default off/unset; `AI_TRANSLATION_ENABLED=false` keeps the
route returning 404 and the editor hides the button when the frontend flag is
unset):

- `AI_TRANSLATION_ENABLED` — master switch for translation drafts (default `false`).
- `AI_SUMMARY_ENABLED` — master switch for editor excerpt suggestions
  (default `false`); reuses the provider connection settings below with its
  own endpoint `POST /api/admin/posts/{post_id}/ai-summary`.
- `AI_REVIEW_ENABLED` — master switch for editorial review suggestions
  (default `false`); reuses the provider connection settings below with its
  own endpoint `POST /api/admin/posts/{post_id}/ai-review`.
- `AI_DAILY_REQUEST_LIMIT` — optional shared UTC-day request cap across all AI
  endpoints (default `0` = unlimited). When `VALKEY_URL` is configured the
  counter is shared across workers, with an in-process fallback during outage;
  exceeded requests return 429 before calling the provider. Provider attempts
  count even if the upstream call later fails.
- `AI_TRANSLATION_API_URL` — remote API base URL (`https://host/v1`) or full
  endpoint URL; base URLs have the format's endpoint appended automatically
  (`/chat/completions`, `/responses`, or `/messages`) and must be `https://`
  without embedded credentials (default `https://api.openai.com/v1`).
- `AI_TRANSLATION_API_FORMAT` — `chat-completions` (default), `responses`, or
  `anthropic-messages`. Examples: OpenAI Responses uses URL
  `https://api.openai.com/v1` + `responses`; Claude uses
  `https://api.anthropic.com/v1` + `anthropic-messages` (backend sends
  `x-api-key` and `anthropic-version: 2023-06-01`, body uses
  `system`/`messages`/`max_tokens` and parses `content[].text` blocks).
  OpenAI-compatible servers (OpenAI Chat, DeepSeek, vLLM, many LAN gateways)
  use the default `chat-completions`.
- `AI_TRANSLATION_API_KEY` — provider key, stored server-side only; never sent
  to the frontend, logged, or stored in audit metadata.
- `AI_TRANSLATION_ALLOW_INSECURE_HTTP` — default `false`. Set `true` only for a
  trusted LAN/loopback endpoint such as `http://10.0.0.5:6789/v1`; the API key
  then travels in cleartext on that network, so never use it on public links.
- `AI_TRANSLATION_MODEL` — provider model id; required when enabled.
- `AI_TRANSLATION_TIMEOUT_SECONDS` — request timeout (default `60`, capped at
  180).
- `AI_TRANSLATION_MAX_INPUT_CHARS` — source title+excerpt+content cap (default
  `30_000`).
- `AI_TRANSLATION_MAX_OUTPUT_TOKENS` — output cap sent as `max_tokens` (chat
  completions / Anthropic) or `max_output_tokens` (Responses); default `8192`,
  capped at `65536`.
- `RATE_LIMIT_AI_PER_MINUTE` — per-client limit for all AI endpoints
  (default `10`).
- Frontend pairing: `NUXT_PUBLIC_AI_TRANSLATION_ENABLED=true` shows the
  “生成 … AI 翻译草稿” action in the editor's Translations panel;
  `NUXT_PUBLIC_AI_SUMMARY_ENABLED=true` shows the “AI 生成摘要” action next to
  the excerpt field; `NUXT_PUBLIC_AI_REVIEW_ENABLED=true` shows the “AI 审阅”
  action in the content editor. All flags are read at runtime and default off.

### Flow and human-review rule

1. An editor/admin opens a post and clicks **生成 AI 翻译草稿** (explicit button;
   a confirmation dialog explains that the current post's title, excerpt, and
   content will be sent to the configured model API).
2. Unsaved edits are flushed first (same autosave gate as creating a manual
   translation draft).
3. `POST /api/admin/posts/{post_id}/translations/ai-draft` with
   `{"language": "zh"|"en"}` (defaults to the opposite content language) calls
   the remote API using the configured API format with a system prompt
   requiring a strict JSON object `{title, excerpt, content}`. Only title,
   excerpt, and content are sent; no credentials, taxonomy, or author data are
   included. Chat Completions expects `choices[0].message.content`, Responses
   extracts `output` message `output_text` blocks (or `output_text`), and
   Anthropic extracts `content[].text` blocks.
4. The endpoint validates the assistant JSON, bounds title (200), excerpt
   (500), and content (200,000 chars) plus the 2 MB provider response, and
   creates a **normal unpublished draft** in the source post's translation
   group (slug derived with `unique_translation_slug`, taxonomy/cover/series
   copied, `published=false`, `publish_at=null`). AI never publishes; the editor
   opens the draft for human editing and later publishes through the normal
   review flow.
5. Every successful generation writes admin audit action
   `ai_translation.generate` with source/draft post ids, target language, and
   model id (no API key or prompt/body text).

Errors: disabled → 404; missing API key/model or non-HTTPS endpoint → 503;
same-language target, missing source, empty/oversized input → 422; provider
HTTP/transport failure or invalid response → 502 with a safe message (upstream
response bodies and keys are never returned or logged). Failed generations
create no draft.

### AI excerpt suggestions

When `AI_SUMMARY_ENABLED=true` and the frontend flag is on, an editor can click
**AI 生成摘要** next to the excerpt field:

1. A confirmation dialog explains that the post title and content will be sent
   to the configured model API. Unsaved edits are flushed through the normal
   autosave gate first.
2. `POST /api/admin/posts/{post_id}/ai-summary` calls the same configured
   provider/format with a prompt requiring a strict JSON object
   `{"excerpt": "..."}` in the post's language, at most 500 characters. No
   database post or draft is created or modified by the endpoint.
3. The suggestion is displayed in the editor; the post is only changed after
   the admin clicks **应用摘要** (or discarded). The normal autosave/save flow
   then persists the excerpt, so the model output stays human-reviewed.
4. Every successful generation writes admin audit action
   `ai_summary.generate` with post id, language, and model id (no API key,
   prompt, or body text).

### AI editorial review suggestions

When `AI_REVIEW_ENABLED=true` and the frontend flag is on, an editor can click
**AI 审阅** in the content editor header:

1. A confirmation dialog explains that the post title, excerpt, and content
   will be sent to the configured model API. Unsaved edits are flushed through
   the normal autosave gate first.
2. `POST /api/admin/posts/{post_id}/ai-review` calls the same configured
   provider/format with a prompt requiring a strict JSON object
   `{"summary": "...", "suggestions": [{"category", "priority", "issue",
   "suggestion"}]}` in the post's language. Priority is `low`, `medium`, or
   `high`; the parser bounds up to 8 suggestions, summary 500 chars, category
   40 chars, issue 500 chars, and suggestion 1000 chars. No database post or
   draft is created or modified by the endpoint.
3. Suggestions are rendered in the editor panel for human review only; the
   admin can close the panel and nothing is auto-applied or auto-published.
4. Every successful generation writes admin audit action
   `ai_review.generate` with post id, language, model id, and suggestion count
   (no API key, prompt, or body text).

Review errors mirror translation errors (404 disabled, 503 unconfigured,
422 empty/missing/oversized source, 502 provider failure/invalid response)
and failed calls create no audit record. All AI features share the provider
settings and server-side rate limit.

Coverage: backend `tests/content/test_ai_translation.py` (translation, summary, and
review parsers, HTTP request/headers, credential non-leakage, config guards,
draft/audit creation, suggestion/review audit without mutation, validation and
provider failures); frontend API/page tests cover hidden-when-off,
confirmation cancel/accept, suggestion apply/discard, review panel
display/close/empty state, navigation to the new draft, and error display.
