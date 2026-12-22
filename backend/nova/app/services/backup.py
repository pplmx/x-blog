"""Full-blog backup snapshot and restore."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import models, schemas
from app.content.comment_blocklist import normalize_block_rule_value
from app.content.search_index import replace_post_search_bigrams
from app.core.config import SUPPORTED_CONTENT_LANGUAGES, default_content_language
from app.core.encoding import b64url_decode, b64url_encode
from app.infra.cache import clear_counter_caches
from app.media.media_metadata import (
    MAX_ALT_TEXT_LENGTH,
    MAX_CAPTION_LENGTH,
    normalize_media_text,
    parse_media_original_url,
)
from app.repositories._base import POST_EAGER_TAGS, _from_iso, _iso, utc_now_naive
from app.repositories.settings import canonical_boolean_setting, upsert_site_setting
from app.services import page_translations, post_lifecycle
from app.services import publication_manifest as manifest_service
from app.services import translations as translations_service
from app.services.redirects import redirect_map_problem, valid_redirect_slug

__all__ = [
    "build_backup_snapshot",
    "preview_backup",
    "restore_backup",
]

_REDIRECT_KINDS = frozenset({"post", "series", "page"})
_REDIRECT_RESTORE_VALUE = tuple[str, str, str, bool, bool, tuple[bool, datetime | None]]
_WEBMENTION_STATUSES = frozenset({"pending", "approved", "rejected"})
_WEBMENTION_OUTBOX_STATUSES = frozenset({"pending", "sent", "failed"})
_WEBMENTION_RESTORE_VALUE = tuple[
    str,
    str,
    str,
    str | None,
    str | None,
    str,
    str | None,
    tuple[bool, datetime | None],
    tuple[bool, datetime | None],
]
_WEBMENTION_OUTBOX_RESTORE_VALUE = tuple[
    str,
    str,
    str,
    str | None,
    str,
    int,
    int | None,
    str | None,
    tuple[bool, datetime | None],
    tuple[bool, datetime | None],
    tuple[bool, datetime | None],
]
_MANIFEST_RESTORE_VALUE = tuple[
    str,
    int,
    str,
    str,
    str,
    str,
    str,
    str,
    datetime,
    str | None,
]
_LEDGER_ENTRY_RESTORE_VALUE = tuple[
    int,
    str,
    str,
    str,
    str,
    str,
    datetime,
]
_MAX_MANIFEST_CANONICAL_CHARS = 200_000
_MAX_LEDGER_CANONICAL_CHARS = 20_000


def _parse_snapshot_datetime(value: object, field: str) -> datetime | None:
    """Strict ISO-8601 parser for new v2 snapshot entities."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO 8601 string or null")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid ISO 8601 datetime") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _snapshot_datetime_field(item: dict, key: str, context: str) -> tuple[bool, datetime | None]:
    if key not in item:
        return False, None
    return True, _parse_snapshot_datetime(item.get(key), f"{context} {key}")


def _validated_pages(
    raw_pages: object,
) -> list[tuple[schemas.PageCreate, tuple[bool, datetime | None], tuple[bool, datetime | None]]]:
    if not isinstance(raw_pages, list):
        raise ValueError("pages must be a list")
    seen: set[str] = set()
    validated: list[tuple[schemas.PageCreate, tuple[bool, datetime | None], tuple[bool, datetime | None]]] = []
    for index, item in enumerate(raw_pages):
        if not isinstance(item, dict):
            raise ValueError(f"pages[{index}] must be an object")
        missing = [field for field in ("slug", "title", "content", "published") if field not in item]
        if missing:
            raise ValueError(f"pages[{index}] missing required field(s): {', '.join(missing)}")
        try:
            page = schemas.PageCreate.model_validate(item)
        except ValidationError as exc:
            message = exc.errors()[0].get("msg", "validation error")
            raise ValueError(f"pages[{index}] invalid: {message}") from exc
        if page.slug in seen:
            raise ValueError(f"Duplicate page slug in snapshot: {page.slug}")
        seen.add(page.slug)
        validated.append(
            (
                page,
                _snapshot_datetime_field(item, "created_at", f"pages[{index}]"),
                _snapshot_datetime_field(item, "updated_at", f"pages[{index}]"),
            )
        )
    return validated


def _snapshot_bool_field(item: dict, key: str, context: str) -> bool:
    if key not in item:
        raise ValueError(f"{context}.{key} is required")
    value = item.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{context}.{key} must be a boolean")
    return value


def _validated_slug_redirects(
    raw_redirects: object,
    existing_rows: list[models.SlugRedirect],
    *,
    live_slugs: dict[str, set[str]],
    snapshot_live_slugs: dict[str, set[str]],
) -> tuple[
    list[_REDIRECT_RESTORE_VALUE],
    dict[tuple[str, str], models.SlugRedirect],
]:
    if not isinstance(raw_redirects, list):
        raise ValueError("slug_redirects must be a list")
    existing_map = {(row.kind, row.old_slug): row for row in existing_rows}
    existing_by_kind: dict[str, dict[str, str]] = {kind: {} for kind in _REDIRECT_KINDS}
    for row in existing_rows:
        if row.kind in _REDIRECT_KINDS and row.enabled:
            existing_by_kind[row.kind][row.old_slug] = row.new_slug
    seen: set[tuple[str, str]] = set()
    snapshot_by_kind: dict[str, set[str]] = {kind: set() for kind in _REDIRECT_KINDS}
    validated: list[_REDIRECT_RESTORE_VALUE] = []
    for index, item in enumerate(raw_redirects):
        if not isinstance(item, dict):
            raise ValueError(f"slug_redirects[{index}] must be an object")
        kind = item.get("kind")
        old_slug = item.get("old_slug")
        new_slug = item.get("new_slug")
        if not isinstance(kind, str) or kind not in _REDIRECT_KINDS:
            raise ValueError(f"slug_redirects[{index}] has unsupported kind: {kind!r}")
        for field_name, value in (("old_slug", old_slug), ("new_slug", new_slug)):
            if not valid_redirect_slug(kind, value):
                raise ValueError(f"slug_redirects[{index}].{field_name} is invalid")
        assert isinstance(old_slug, str) and isinstance(new_slug, str)
        if old_slug == new_slug:
            raise ValueError(f"slug_redirects[{index}] would create a self-redirect")
        key = (kind, old_slug)
        if key in seen:
            raise ValueError(f"Duplicate slug redirect in snapshot: {kind}:{old_slug}")
        if old_slug in live_slugs.get(kind, set()):
            raise ValueError(
                f"slug_redirects[{index}].old_slug conflicts with a live or restored {kind} slug: {old_slug}"
            )
        seen.add(key)
        is_manual = _snapshot_bool_field(item, "is_manual", f"slug_redirects[{index}]")
        enabled = _snapshot_bool_field(item, "enabled", f"slug_redirects[{index}]")
        if enabled:
            snapshot_by_kind[kind].add(old_slug)
        validated.append(
            (
                kind,
                old_slug,
                new_slug,
                is_manual,
                enabled,
                _snapshot_datetime_field(item, "created_at", f"slug_redirects[{index}]"),
            )
        )

    # An existing redirect whose old URL is restored as a live entity would
    # shadow the live page/post/series (and leak the no-oracle draft route), so
    # reject that restored/DB conflict before writing anything.
    for row in existing_rows:
        if (row.kind, row.old_slug) in seen:
            continue
        if row.old_slug in snapshot_live_slugs.get(row.kind, set()):
            raise ValueError(
                f"Existing slug redirect {row.kind}:{row.old_slug} conflicts with a restored {row.kind} slug"
            )

    final_by_kind = {kind: dict(mapping) for kind, mapping in existing_by_kind.items()}
    for kind, old_slug, new_slug, _is_manual, enabled, _created in validated:
        if enabled:
            final_by_kind[kind][old_slug] = new_slug

    for kind in _REDIRECT_KINDS:
        existing_mapping = existing_by_kind[kind]
        final_mapping = final_by_kind[kind]
        for start in final_mapping:
            problem = redirect_map_problem(final_mapping, start)
            if problem is None:
                continue
            if start in snapshot_by_kind[kind] or redirect_map_problem(existing_mapping, start) is None:
                raise ValueError(f"Slug redirect {problem} detected for kind {kind}: {start}")
    return validated, existing_map


def _validated_comment_block_rules(raw_rules: object) -> list[tuple[str, str]]:
    if not isinstance(raw_rules, list):
        raise ValueError("comment_block_rules must be a list")
    seen: set[tuple[str, str]] = set()
    validated: list[tuple[str, str]] = []
    for index, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            raise ValueError(f"comment_block_rules[{index}] must be an object")
        kind = item.get("kind")
        value = item.get("value")
        if not isinstance(kind, str):
            raise ValueError(f"comment_block_rules[{index}].kind must be a string")
        if not isinstance(value, str):
            raise ValueError(f"comment_block_rules[{index}].value must be a string")
        try:
            normalized = normalize_block_rule_value(kind, value)
        except ValueError as exc:
            raise ValueError(f"comment_block_rules[{index}] invalid: {exc}") from exc
        key = (kind, normalized)
        if key in seen:
            raise ValueError(f"Duplicate comment block rule in snapshot: {kind}:{normalized}")
        seen.add(key)
        validated.append(key)
    return validated


def _validated_site_settings(raw_settings: object) -> list[tuple[str, str]]:
    if not isinstance(raw_settings, list):
        raise ValueError("site_settings must be a list")
    seen: set[str] = set()
    validated: list[tuple[str, str]] = []
    for index, item in enumerate(raw_settings):
        if not isinstance(item, dict):
            raise ValueError(f"site_settings[{index}] must be an object")
        key = item.get("key")
        value = item.get("value")
        if not isinstance(key, str):
            raise ValueError(f"site_settings[{index}].key must be a string")
        if not isinstance(value, str):
            raise ValueError(f"site_settings[{index}].value must be a boolean string")
        try:
            canonical = canonical_boolean_setting(key, value)
        except ValueError as exc:
            raise ValueError(f"site_settings[{index}] invalid: {exc}") from exc
        if key in seen:
            raise ValueError(f"Duplicate site setting key in snapshot: {key}")
        seen.add(key)
        validated.append((key, canonical))
    return validated


def _validated_media_metadata(raw_entries: object) -> list[tuple[str, str, str]]:
    if not isinstance(raw_entries, list):
        raise ValueError("media_metadata must be a list")
    seen: set[str] = set()
    validated: list[tuple[str, str, str]] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"media_metadata[{index}] must be an object")
        url = item.get("url")
        if not isinstance(url, str) or parse_media_original_url(url) is None:
            raise ValueError(f"media_metadata[{index}].url is invalid")
        if url in seen:
            raise ValueError(f"Duplicate media metadata URL in snapshot: {url}")
        seen.add(url)
        alt_text = normalize_media_text(
            item.get("alt_text", ""),
            field=f"media_metadata[{index}].alt_text",
            max_length=MAX_ALT_TEXT_LENGTH,
        )
        caption = normalize_media_text(
            item.get("caption", ""),
            field=f"media_metadata[{index}].caption",
            max_length=MAX_CAPTION_LENGTH,
        )
        validated.append((url, alt_text, caption))
    return validated


def _validated_post_templates(
    raw_templates: object,
) -> list[
    tuple[
        schemas.PostTemplateCreate,
        tuple[bool, datetime | None],
        tuple[bool, datetime | None],
    ]
]:
    if not isinstance(raw_templates, list):
        raise ValueError("post_templates must be a list")
    seen: set[str] = set()
    validated: list[
        tuple[
            schemas.PostTemplateCreate,
            tuple[bool, datetime | None],
            tuple[bool, datetime | None],
        ]
    ] = []
    for index, item in enumerate(raw_templates):
        if not isinstance(item, dict):
            raise ValueError(f"post_templates[{index}] must be an object")
        missing = [field for field in ("name", "body") if field not in item]
        if missing:
            raise ValueError(f"post_templates[{index}] missing required field(s): {', '.join(missing)}")
        try:
            template = schemas.PostTemplateCreate.model_validate(item)
        except ValidationError as exc:
            message = exc.errors()[0].get("msg", "validation error")
            raise ValueError(f"post_templates[{index}] invalid: {message}") from exc
        if template.name in seen:
            raise ValueError(f"Duplicate post template name in snapshot: {template.name}")
        seen.add(template.name)
        validated.append(
            (
                template,
                _snapshot_datetime_field(item, "created_at", f"post_templates[{index}]"),
                _snapshot_datetime_field(item, "updated_at", f"post_templates[{index}]"),
            )
        )
    return validated


def _checked_snapshot_text(
    value: object,
    field: str,
    *,
    max_len: int | None = None,
    allow_none: bool = False,
) -> str | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{field} must not be null")
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if "\x00" in value:
        raise ValueError(f"{field} must not contain NUL characters")
    if max_len is not None and len(value) > max_len:
        raise ValueError(f"{field} must be at most {max_len} characters")
    return value


def _validate_optional_timestamp(item: dict, field: str, context: str) -> None:
    if field in item:
        _parse_snapshot_datetime(item.get(field), f"{context}.{field}")


def _validate_named_entries(raw_entries: object, field: str, max_len: int) -> None:
    if not isinstance(raw_entries, list):
        raise ValueError(f"{field} must be a list")
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"{field}[{index}] must be an object")
        name = item.get("name")
        if name is not None:
            _checked_snapshot_text(name, f"{field}[{index}].name", max_len=max_len)


def _validate_series_entries(raw_entries: object) -> None:
    if not isinstance(raw_entries, list):
        raise ValueError("series must be a list")
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"series[{index}] must be an object")
        raw_slug = item.get("slug")
        if raw_slug is not None:
            if not isinstance(raw_slug, str):
                raise ValueError(f"series[{index}].slug must be a string")
            if raw_slug.strip() and not valid_redirect_slug("series", raw_slug.strip()):
                raise ValueError(f"series[{index}].slug is invalid")
        if item.get("title") is not None:
            _checked_snapshot_text(item.get("title"), f"series[{index}].title", max_len=200)
        if item.get("description") is not None:
            _checked_snapshot_text(item.get("description"), f"series[{index}].description", max_len=2000)


def _validate_comment_entries(comments: list, post_index: int) -> None:
    parent_map: dict[int, int] = {}
    for cindex, comment in enumerate(comments):
        context = f"posts[{post_index}].comments[{cindex}]"
        if not isinstance(comment, dict):
            raise ValueError(f"{context} must be an object")
        if comment.get("nickname") is not None:
            _checked_snapshot_text(comment.get("nickname"), f"{context}.nickname", max_len=50)
        if comment.get("email") is not None:
            _checked_snapshot_text(comment.get("email"), f"{context}.email", max_len=100)
        if comment.get("content") is not None:
            _checked_snapshot_text(comment.get("content"), f"{context}.content")
        if comment.get("quote") is not None:
            _checked_snapshot_text(comment.get("quote"), f"{context}.quote", max_len=300)
        if comment.get("ip_address") is not None:
            _checked_snapshot_text(comment.get("ip_address"), f"{context}.ip_address", max_len=50)
        if comment.get("import_key") is not None:
            _checked_snapshot_text(comment.get("import_key"), f"{context}.import_key", max_len=100)
        if comment.get("is_approved") is not None and not isinstance(comment.get("is_approved"), bool):
            raise ValueError(f"{context}.is_approved must be a boolean")
        if comment.get("is_featured") is not None and not isinstance(comment.get("is_featured"), bool):
            raise ValueError(f"{context}.is_featured must be a boolean")
        _validate_optional_timestamp(comment, "reviewed_at", context)
        _validate_optional_timestamp(comment, "created_at", context)
        parent_ordinal = comment.get("parent_ordinal")
        if parent_ordinal is not None:
            if (
                isinstance(parent_ordinal, bool)
                or not isinstance(parent_ordinal, int)
                or parent_ordinal < 0
                or parent_ordinal >= len(comments)
                or parent_ordinal == cindex
            ):
                raise ValueError(f"{context}.parent_ordinal is invalid")
            parent_map[cindex] = parent_ordinal
    for start in parent_map:
        seen: set[int] = set()
        current = start
        while current in parent_map:
            if current in seen:
                raise ValueError(f"posts[{post_index}].comments parent_ordinal contains a cycle")
            seen.add(current)
            current = parent_map[current]


def _validate_post_entries(raw_posts: object) -> None:
    if not isinstance(raw_posts, list):
        raise ValueError("posts must be a list")
    for index, item in enumerate(raw_posts):
        if not isinstance(item, dict):
            raise ValueError(f"posts[{index}] must be an object")
        raw_slug = item.get("slug")
        if raw_slug is not None and not isinstance(raw_slug, str):
            raise ValueError(f"posts[{index}].slug must be a string")
        slug = raw_slug.strip() if isinstance(raw_slug, str) else ""
        if slug and not valid_redirect_slug("post", slug):
            raise ValueError(f"posts[{index}].slug is invalid")
        if item.get("title") is not None:
            _checked_snapshot_text(item.get("title"), f"posts[{index}].title", max_len=200)
        if item.get("content") is not None:
            _checked_snapshot_text(item.get("content"), f"posts[{index}].content")
        if item.get("excerpt") is not None:
            _checked_snapshot_text(item.get("excerpt"), f"posts[{index}].excerpt", max_len=500)
        if item.get("cover_image") is not None:
            _checked_snapshot_text(item.get("cover_image"), f"posts[{index}].cover_image", max_len=500)
        if item.get("audio_url") is not None:
            _checked_snapshot_text(item.get("audio_url"), f"posts[{index}].audio_url", max_len=500)
        if item.get("audio_transcript") is not None:
            _checked_snapshot_text(item.get("audio_transcript"), f"posts[{index}].audio_transcript", max_len=100_000)
        audio_duration = item.get("audio_duration_seconds")
        if audio_duration is not None and (
            isinstance(audio_duration, bool)
            or not isinstance(audio_duration, int)
            or audio_duration < 1
            or audio_duration > 86400
        ):
            raise ValueError(f"posts[{index}].audio_duration_seconds must be an integer between 1 and 86400")
        for bool_field in ("published", "pinned", "ai_assisted"):
            if bool_field in item and not isinstance(item[bool_field], bool):
                raise ValueError(f"posts[{index}].{bool_field} must be a boolean")
        for int_field in ("views", "likes", "series_order"):
            value = item.get(int_field)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ValueError(f"posts[{index}].{int_field} must be a non-negative integer")
        for ref_field in ("category", "series"):
            value = item.get(ref_field)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"posts[{index}].{ref_field} must be a string")
        tags = item.get("tags")
        if tags is not None:
            if not isinstance(tags, list):
                raise ValueError(f"posts[{index}].tags must be a list")
            for tag in tags:
                _checked_snapshot_text(tag, f"posts[{index}].tags", max_len=50)
        for ts_field in ("publish_at", "created_at", "updated_at"):
            _validate_optional_timestamp(item, ts_field, f"posts[{index}]")
        comments = item.get("comments")
        if comments is not None:
            if not isinstance(comments, list):
                raise ValueError(f"posts[{index}].comments must be a list")
            _validate_comment_entries(comments, index)


def _validate_restore_entries(payload: dict) -> None:
    _validate_named_entries(payload.get("categories", []), "categories", 50)
    _validate_named_entries(payload.get("tags", []), "tags", 50)
    _validate_series_entries(payload.get("series", []))
    _validate_post_entries(payload.get("posts", []))
    for field in ("webmentions", "webmention_outbox", "post_manifests", "publication_ledger"):
        if not isinstance(payload.get(field, []), list):
            raise ValueError(f"{field} must be a list")


def _snapshot_required_text(item: dict, key: str, context: str, *, max_len: int | None = None) -> str:
    value = _checked_snapshot_text(item.get(key), f"{context}.{key}", max_len=max_len)
    if value is None:
        raise ValueError(f"{context}.{key} is required")
    return value


def _snapshot_optional_text(
    item: dict,
    key: str,
    context: str,
    *,
    max_len: int | None = None,
) -> str | None:
    if item.get(key) is None:
        return None
    return _checked_snapshot_text(item.get(key), f"{context}.{key}", max_len=max_len)


def _validated_http_url(item: dict, key: str, context: str) -> str:
    value = _snapshot_required_text(item, key, context, max_len=2048)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in value) or "\\" in value:
        raise ValueError(f"{context}.{key} must be a valid http(s) URL")
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{context}.{key} must be a valid http(s) URL") from exc
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"{context}.{key} must be a valid http(s) URL")
    return value


def _snapshot_non_null_datetime(item: dict, key: str, context: str) -> tuple[bool, datetime | None]:
    has_value, parsed = _snapshot_datetime_field(item, key, context)
    if has_value and parsed is None:
        raise ValueError(f"{context}.{key} must be an ISO 8601 string")
    return has_value, parsed


def _validated_webmentions(
    raw_entries: object,
    final_post_slugs: set[str],
) -> list[_WEBMENTION_RESTORE_VALUE]:
    if not isinstance(raw_entries, list):
        raise ValueError("webmentions must be a list")
    seen: set[tuple[str, str]] = set()
    validated: list[_WEBMENTION_RESTORE_VALUE] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"webmentions[{index}] must be an object")
        context = f"webmentions[{index}]"
        post_slug = _snapshot_required_text(item, "post", context, max_len=200)
        if not valid_redirect_slug("post", post_slug):
            raise ValueError(f"{context}.post is invalid")
        if post_slug not in final_post_slugs:
            raise ValueError(f"{context}.post references unknown post slug: {post_slug}")
        source_url = _validated_http_url(item, "source_url", context)
        target_url = _validated_http_url(item, "target_url", context)
        source_title = _snapshot_optional_text(item, "source_title", context, max_len=300)
        source_ip = _snapshot_optional_text(item, "source_ip", context, max_len=50)
        status = _snapshot_required_text(item, "status", context, max_len=16)
        if status not in _WEBMENTION_STATUSES:
            raise ValueError(f"{context}.status is invalid: {status!r}")
        reject_reason = _snapshot_optional_text(item, "reject_reason", context, max_len=200)
        key = (post_slug, source_url)
        if key in seen:
            raise ValueError(f"Duplicate webmention in snapshot: {post_slug}:{source_url}")
        seen.add(key)
        validated.append(
            (
                post_slug,
                source_url,
                target_url,
                source_title,
                source_ip,
                status,
                reject_reason,
                _snapshot_non_null_datetime(item, "created_at", context),
                _snapshot_datetime_field(item, "reviewed_at", context),
            )
        )
    return validated


def _validated_sha256(value: object, field: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
        raise ValueError(f"{field} must be a lowercase 64-character SHA-256 hex digest")
    return value


def _b64url_bytes(value: object, field: str, *, byte_length: int) -> tuple[bytes, str]:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty base64url string")
    if len(value) > 128 or any(
        ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value
    ):
        raise ValueError(f"{field} must be an unpadded base64url string")
    try:
        raw = b64url_decode(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be an unpadded base64url string") from exc
    if len(raw) != byte_length or b64url_encode(raw) != value:
        raise ValueError(f"{field} must encode exactly {byte_length} bytes")
    return raw, value


def _validated_post_manifests(
    raw_entries: object,
    final_post_slugs: set[str],
) -> list[_MANIFEST_RESTORE_VALUE]:
    if not isinstance(raw_entries, list):
        raise ValueError("post_manifests must be a list")
    seen: set[tuple[str, int]] = set()
    validated: list[_MANIFEST_RESTORE_VALUE] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"post_manifests[{index}] must be an object")
        context = f"post_manifests[{index}]"
        post_slug = _snapshot_required_text(item, "post", context, max_len=200)
        if not valid_redirect_slug("post", post_slug):
            raise ValueError(f"{context}.post is invalid")
        if post_slug not in final_post_slugs:
            raise ValueError(f"{context}.post references unknown post slug: {post_slug}")
        version = item.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ValueError(f"{context}.version must be a positive integer")
        publication_sha256 = _validated_sha256(item.get("publication_sha256"), f"{context}.publication_sha256")
        manifest_sha256 = _validated_sha256(item.get("manifest_sha256"), f"{context}.manifest_sha256")
        canonical_json = _snapshot_required_text(item, "canonical_json", context, max_len=_MAX_MANIFEST_CANONICAL_CHARS)
        _signature_raw, signature = _b64url_bytes(item.get("signature"), f"{context}.signature", byte_length=64)
        key_id = _snapshot_required_text(item, "key_id", context, max_len=80)
        public_raw, public_key = _b64url_bytes(item.get("public_key"), f"{context}.public_key", byte_length=32)
        derived_key_id = manifest_service.KEY_ID_PREFIX + hashlib.sha256(public_raw).hexdigest()[:16]
        if key_id != derived_key_id:
            raise ValueError(f"{context}.key_id does not match public_key")
        signed_has, signed_at = _snapshot_non_null_datetime(item, "signed_at", context)
        if not signed_has or signed_at is None:
            raise ValueError(f"{context}.signed_at is required")
        try:
            payload = json.loads(canonical_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{context}.canonical_json must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{context}.canonical_json must be a JSON object")
        try:
            canonical = manifest_service.canonical_json_bytes(payload)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{context}.canonical_json must be canonicalizable JSON") from exc
        if canonical != canonical_json.encode("utf-8"):
            raise ValueError(f"{context}.canonical_json is not canonical JSON")
        if hashlib.sha256(canonical).hexdigest() != manifest_sha256:
            raise ValueError(f"{context}.manifest_sha256 does not match canonical_json")
        if payload.get("schema") != manifest_service.MANIFEST_SCHEMA:
            raise ValueError(f"{context}.canonical_json has an unsupported schema")
        if payload.get("canonicalization") != manifest_service.CANONICALIZATION:
            raise ValueError(f"{context}.canonical_json has an unsupported canonicalization")
        if payload.get("version") != version:
            raise ValueError(f"{context}.version does not match canonical_json")
        if payload.get("key_id") != key_id:
            raise ValueError(f"{context}.key_id does not match canonical_json")
        if payload.get("publication_sha256") != publication_sha256:
            raise ValueError(f"{context}.publication_sha256 does not match canonical_json")
        publication = payload.get("publication")
        if not isinstance(publication, dict):
            raise ValueError(f"{context}.canonical_json publication must be an object")
        try:
            publication_bytes = manifest_service.canonical_json_bytes(publication)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{context}.canonical_json publication must be canonicalizable JSON") from exc
        if hashlib.sha256(publication_bytes).hexdigest() != publication_sha256:
            raise ValueError(f"{context}.publication_sha256 does not match canonical publication")
        payload_signed_at = _parse_snapshot_datetime(payload.get("signed_at"), f"{context}.canonical_json.signed_at")
        if payload_signed_at is None or signed_at.replace(microsecond=0) != payload_signed_at.replace(microsecond=0):
            raise ValueError(f"{context}.signed_at does not match canonical_json")
        if not manifest_service.verify_signature(canonical, signature, public_key):
            raise ValueError(f"{context}.signature is invalid for public_key")
        previous = payload.get("previous_manifest_sha256")
        previous_sha256 = (
            None if previous is None else _validated_sha256(previous, f"{context}.previous_manifest_sha256")
        )
        if version == 1 and previous_sha256 is not None:
            raise ValueError(f"{context}.previous_manifest_sha256 must be null for version 1")
        if version > 1 and previous_sha256 is None:
            raise ValueError(f"{context}.previous_manifest_sha256 is required for version > 1")
        key = (post_slug, version)
        if key in seen:
            raise ValueError(f"Duplicate publication manifest in snapshot: {post_slug} v{version}")
        seen.add(key)
        validated.append(
            (
                post_slug,
                version,
                publication_sha256,
                manifest_sha256,
                canonical_json,
                signature,
                key_id,
                public_key,
                signed_at,
                previous_sha256,
            )
        )
    return validated


def _validated_ledger_entries(raw_entries: object) -> list[_LEDGER_ENTRY_RESTORE_VALUE]:
    if not isinstance(raw_entries, list):
        raise ValueError("publication_ledger must be a list")
    validated: list[_LEDGER_ENTRY_RESTORE_VALUE] = []
    previous_hash: str | None = None
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"publication_ledger[{index}] must be an object")
        context = f"publication_ledger[{index}]"
        sequence = item.get("sequence")
        expected_sequence = index + 1
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence != expected_sequence:
            raise ValueError(f"{context}.sequence must be {expected_sequence}")
        entry_hash = _validated_sha256(item.get("entry_hash"), f"{context}.entry_hash")
        canonical_json = _snapshot_required_text(
            item,
            "canonical_json",
            context,
            max_len=_MAX_LEDGER_CANONICAL_CHARS,
        )
        _sig_raw, signature = _b64url_bytes(item.get("signature"), f"{context}.signature", byte_length=64)
        key_id = _snapshot_required_text(item, "key_id", context, max_len=80)
        public_raw, public_key = _b64url_bytes(item.get("public_key"), f"{context}.public_key", byte_length=32)
        derived_key_id = manifest_service.KEY_ID_PREFIX + hashlib.sha256(public_raw).hexdigest()[:16]
        if key_id != derived_key_id:
            raise ValueError(f"{context}.key_id does not match public_key")
        has_recorded, recorded_at = _snapshot_non_null_datetime(item, "recorded_at", context)
        if not has_recorded or recorded_at is None:
            raise ValueError(f"{context}.recorded_at is required")
        try:
            payload = json.loads(canonical_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{context}.canonical_json must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{context}.canonical_json must be a JSON object")
        try:
            canonical = manifest_service.canonical_json_bytes(payload)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{context}.canonical_json must be canonicalizable JSON") from exc
        if canonical != canonical_json.encode("utf-8"):
            raise ValueError(f"{context}.canonical_json is not canonical JSON")
        if hashlib.sha256(canonical).hexdigest() != entry_hash:
            raise ValueError(f"{context}.entry_hash does not match canonical_json")
        if payload.get("schema") != manifest_service.LEDGER_ENTRY_SCHEMA:
            raise ValueError(f"{context}.canonical_json has an unsupported schema")
        if payload.get("canonicalization") != manifest_service.CANONICALIZATION:
            raise ValueError(f"{context}.canonical_json has an unsupported canonicalization")
        if payload.get("event") != "manifest.issued":
            raise ValueError(f"{context}.canonical_json has an unsupported event")
        if payload.get("sequence") != sequence:
            raise ValueError(f"{context}.sequence does not match canonical_json")
        if payload.get("key_id") != key_id:
            raise ValueError(f"{context}.key_id does not match canonical_json")
        posted = payload.get("post")
        if not isinstance(posted, dict):
            raise ValueError(f"{context}.canonical_json post must be an object")
        post_slug = posted.get("slug")
        if not isinstance(post_slug, str) or not valid_redirect_slug("post", post_slug):
            raise ValueError(f"{context}.canonical_json post.slug is invalid")
        manifest_version = posted.get("manifest_version")
        if isinstance(manifest_version, bool) or not isinstance(manifest_version, int) or manifest_version < 1:
            raise ValueError(f"{context}.canonical_json post.manifest_version must be a positive integer")
        _validated_sha256(posted.get("manifest_sha256"), f"{context}.canonical_json post.manifest_sha256")
        payload_recorded_at = _parse_snapshot_datetime(
            payload.get("recorded_at"),
            f"{context}.canonical_json.recorded_at",
        )
        if payload_recorded_at is None or recorded_at.replace(microsecond=0) != payload_recorded_at.replace(
            microsecond=0
        ):
            raise ValueError(f"{context}.recorded_at does not match canonical_json")
        expected_previous = None if sequence == 1 else previous_hash
        if payload.get("previous_entry_hash") != expected_previous:
            raise ValueError(f"{context}.previous_entry_hash does not match the ledger chain")
        if not manifest_service.verify_signature(canonical, signature, public_key):
            raise ValueError(f"{context}.signature is invalid for public_key")
        previous_hash = entry_hash
        validated.append(
            (
                sequence,
                entry_hash,
                canonical_json,
                signature,
                key_id,
                public_key,
                recorded_at,
            )
        )
    return validated


def _validated_webmention_outbox(
    raw_entries: object,
    final_post_slugs: set[str],
) -> list[_WEBMENTION_OUTBOX_RESTORE_VALUE]:
    if not isinstance(raw_entries, list):
        raise ValueError("webmention_outbox must be a list")
    seen: set[tuple[str, str]] = set()
    validated: list[_WEBMENTION_OUTBOX_RESTORE_VALUE] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise ValueError(f"webmention_outbox[{index}] must be an object")
        context = f"webmention_outbox[{index}]"
        post_slug = _snapshot_required_text(item, "post", context, max_len=200)
        if not valid_redirect_slug("post", post_slug):
            raise ValueError(f"{context}.post is invalid")
        if post_slug not in final_post_slugs:
            raise ValueError(f"{context}.post references unknown post slug: {post_slug}")
        source_url = _validated_http_url(item, "source_url", context)
        target_url = _validated_http_url(item, "target_url", context)
        endpoint_url: str | None = None
        if item.get("endpoint_url") is not None:
            endpoint_url = _validated_http_url(item, "endpoint_url", context)
        status = _snapshot_required_text(item, "status", context, max_len=16)
        if status not in _WEBMENTION_OUTBOX_STATUSES:
            raise ValueError(f"{context}.status is invalid: {status!r}")
        attempts = item.get("attempts", 0)
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise ValueError(f"{context}.attempts must be a non-negative integer")
        response_status = item.get("response_status")
        if response_status is not None and (
            isinstance(response_status, bool)
            or not isinstance(response_status, int)
            or response_status < 100
            or response_status > 599
        ):
            raise ValueError(f"{context}.response_status must be an HTTP status code")
        last_error = _snapshot_optional_text(item, "last_error", context, max_len=300)
        key = (post_slug, target_url)
        if key in seen:
            raise ValueError(f"Duplicate webmention outbox entry in snapshot: {post_slug}:{target_url}")
        seen.add(key)
        validated.append(
            (
                post_slug,
                source_url,
                target_url,
                endpoint_url,
                status,
                attempts,
                response_status,
                last_error,
                _snapshot_datetime_field(item, "last_attempt_at", context),
                _snapshot_non_null_datetime(item, "created_at", context),
                _snapshot_non_null_datetime(item, "updated_at", context),
            )
        )
    return validated


async def build_backup_snapshot(db: AsyncSession) -> dict:
    """Serialize the whole blog into a portable JSON snapshot.

    Content and runtime configuration: categories, tags, series, pages, slug
    redirects, site settings, posts (with their category/tags/series links,
    view/like counters), each post's comment threads (parents referenced by
    their export ordinal), Webmention moderation/outbox rows, and signed
    publication manifests (with their historical public keys, never the private
    signing key). Deliberately EXCLUDES auth/private data — admin and
    reader credentials, password resets, 2FA secrets, push subscriptions,
    newsletter subscriber tokens, preview/session tokens, and uploaded media
    files — so a backup never carries a credential. Reader-attributed comments
    are exported with a ``reader`` marker; on restore they degrade to anonymous
    because reader accounts don't round-trip.
    """
    categories = [
        {"name": c.name}
        for c in list((await db.execute(select(models.Category).order_by(models.Category.name))).scalars())
    ]
    tags = [{"name": t.name} for t in list((await db.execute(select(models.Tag).order_by(models.Tag.name))).scalars())]
    series = [
        {"title": s.title, "slug": s.slug, "description": s.description}
        for s in list((await db.execute(select(models.Series).order_by(models.Series.slug))).scalars())
    ]
    pages = [
        {
            "slug": page.slug,
            "title": page.title,
            "language": page.language,
            "translation_group_key": page.translation_group_key,
            "content": page.content,
            "published": bool(page.published),
            "created_at": _iso(page.created_at),
            "updated_at": _iso(page.updated_at),
        }
        for page in list((await db.execute(select(models.Page).order_by(models.Page.slug))).scalars())
    ]
    slug_redirects = [
        {
            "kind": row.kind,
            "old_slug": row.old_slug,
            "new_slug": row.new_slug,
            "is_manual": bool(row.is_manual),
            "enabled": bool(row.enabled),
            "created_at": _iso(row.created_at),
        }
        for row in list(
            (
                await db.execute(
                    select(models.SlugRedirect).order_by(models.SlugRedirect.kind, models.SlugRedirect.old_slug)
                )
            ).scalars()
        )
    ]
    site_settings = [
        {"key": row.key, "value": row.value}
        for row in list((await db.execute(select(models.SiteSetting).order_by(models.SiteSetting.key))).scalars())
    ]
    media_metadata = [
        {"url": row.url, "alt_text": row.alt_text, "caption": row.caption}
        for row in list((await db.execute(select(models.MediaMetadata).order_by(models.MediaMetadata.url))).scalars())
    ]
    comment_block_rules = [
        {"kind": row.kind, "value": row.value}
        for row in list(
            (
                await db.execute(
                    select(models.CommentBlockRule).order_by(
                        models.CommentBlockRule.kind, models.CommentBlockRule.value
                    )
                )
            ).scalars()
        )
    ]
    post_templates = [
        {
            "name": row.name,
            "description": row.description,
            "title": row.title,
            "slug": row.slug,
            "body": row.body,
            "category_name": row.category_name,
            "tags": row.tags,
            "series_slug": row.series_slug,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }
        for row in list(
            (await db.execute(select(models.PostTemplate).order_by(models.PostTemplate.name))).scalars().all()
        )
    ]
    posts_out: list[dict] = []
    for post in list(
        (
            await db.execute(
                select(models.Post)
                # category/series are read per row below (name/slug); eager-load them
                # with the joinedloads so a full-blog snapshot stays a handful of
                # queries, not 2 per post.
                .options(
                    joinedload(models.Post.category),
                    joinedload(models.Post.series),
                    joinedload(models.Post.tags),
                    joinedload(models.Post.comments),
                )
                .order_by(models.Post.slug)
            )
        )
        .unique()
        .scalars()
    ):
        comments = sorted(post.comments, key=lambda c: (c.created_at or datetime.min, c.id))
        ordinal_by_id = {c.id: i for i, c in enumerate(comments)}
        posts_out.append(
            {
                "slug": post.slug,
                "title": post.title,
                "language": post.language,
                "translation_group_key": post.translation_group_key,
                "content": post.content,
                "excerpt": post.excerpt,
                "published": bool(post.published),
                "pinned": bool(post.pinned),
                "ai_assisted": bool(post.ai_assisted),
                "publish_at": _iso(post.publish_at),
                "created_at": _iso(post.created_at),
                "updated_at": _iso(post.updated_at),
                "cover_image": post.cover_image,
                "audio_url": post.audio_url,
                "audio_transcript": post.audio_transcript,
                "audio_duration_seconds": post.audio_duration_seconds,
                "views": post.views or 0,
                "likes": post.likes or 0,
                "category": post.category.name if post.category else None,
                "tags": [t.name for t in sorted(post.tags, key=lambda t: t.name)],
                "series": post.series.slug if post.series else None,
                "series_order": post.series_order,
                "comments": [
                    {
                        "import_key": f"{post.slug}#{i}",
                        "nickname": c.nickname,
                        "email": c.email,
                        "content": c.content,
                        "quote": c.quote,
                        "ip_address": c.ip_address,
                        "is_approved": bool(c.is_approved),
                        "is_featured": bool(c.is_featured),
                        "reviewed_at": _iso(c.reviewed_at),
                        "created_at": _iso(c.created_at),
                        "parent_ordinal": (ordinal_by_id.get(c.parent_id) if c.parent_id is not None else None),
                        "reader": c.reader_id is not None,
                    }
                    for i, c in enumerate(comments)
                ],
            }
        )
    webmentions_out = [
        {
            "post": post_slug,
            "source_url": row.source_url,
            "target_url": row.target_url,
            "source_title": row.source_title,
            "source_ip": row.source_ip,
            "status": row.status,
            "reject_reason": row.reject_reason,
            "created_at": _iso(row.created_at),
            "reviewed_at": _iso(row.reviewed_at),
        }
        for row, post_slug in list(
            (
                await db.execute(
                    select(models.Webmention, models.Post.slug)
                    .join(models.Post, models.Webmention.post_id == models.Post.id)
                    .order_by(models.Post.slug, models.Webmention.source_url)
                )
            ).all()
        )
    ]
    post_manifests_out = [
        {
            "post": post_slug,
            "version": row.version,
            "publication_sha256": row.publication_sha256,
            "manifest_sha256": row.manifest_sha256,
            "canonical_json": row.canonical_json,
            "signature": row.signature,
            "key_id": row.key_id,
            "public_key": row.public_key,
            "signed_at": _iso(row.signed_at),
        }
        for row, post_slug in list(
            (
                await db.execute(
                    select(models.PostManifest, models.Post.slug)
                    .join(models.Post, models.PostManifest.post_id == models.Post.id)
                    .order_by(models.Post.slug, models.PostManifest.version)
                )
            ).all()
        )
    ]
    webmention_outbox_out = [
        {
            "post": post_slug,
            "source_url": row.source_url,
            "target_url": row.target_url,
            "endpoint_url": row.endpoint_url,
            "status": row.status,
            "attempts": row.attempts,
            "response_status": row.response_status,
            "last_error": row.last_error,
            "last_attempt_at": _iso(row.last_attempt_at),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }
        for row, post_slug in list(
            (
                await db.execute(
                    select(models.WebmentionOutbox, models.Post.slug)
                    .join(models.Post, models.WebmentionOutbox.post_id == models.Post.id)
                    .order_by(models.Post.slug, models.WebmentionOutbox.target_url)
                )
            ).all()
        )
    ]
    ledger_entries_out = [
        {
            "sequence": row.sequence,
            "entry_hash": row.entry_hash,
            "canonical_json": row.canonical_json,
            "signature": row.signature,
            "key_id": row.key_id,
            "public_key": row.public_key,
            "recorded_at": _iso(row.recorded_at),
        }
        for row in list(
            (
                await db.execute(select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence))
            ).scalars()
        )
    ]
    return {
        "format": "x-blog-backup",
        "version": 2,
        # Naive UTC, matching every other timestamp in the bundle:
        # an aware "+00:00" exported_at next to zone-less created_at/viewed_at
        # made a client that parses datetimes uniformly see mixed semantics.
        #
        "exported_at": utc_now_naive().isoformat(),
        "categories": categories,
        "tags": tags,
        "series": series,
        "pages": pages,
        "slug_redirects": slug_redirects,
        "site_settings": site_settings,
        "media_metadata": media_metadata,
        "comment_block_rules": comment_block_rules,
        "post_templates": post_templates,
        "webmentions": webmentions_out,
        "webmention_outbox": webmention_outbox_out,
        "post_manifests": post_manifests_out,
        "publication_ledger": ledger_entries_out,
        "posts": posts_out,
    }


_RESTORE_PRESERVED_WARNING = "Existing content that is not present in the snapshot is preserved."


@dataclass
class _RestorePlan:
    payload: dict
    counts: dict[str, int]
    validated_pages: list[tuple[schemas.PageCreate, tuple[bool, datetime | None], tuple[bool, datetime | None]]]
    existing_pages_by_slug: dict[str, models.Page]
    validated_settings: list[tuple[str, str]]
    validated_media_metadata: list[tuple[str, str, str]]
    validated_comment_block_rules: list[tuple[str, str]]
    validated_webmentions: list[_WEBMENTION_RESTORE_VALUE]
    validated_webmention_outbox: list[_WEBMENTION_OUTBOX_RESTORE_VALUE]
    validated_post_manifests: list[_MANIFEST_RESTORE_VALUE]
    validated_ledger_entries: list[_LEDGER_ENTRY_RESTORE_VALUE]
    validated_post_templates: list[
        tuple[
            schemas.PostTemplateCreate,
            tuple[bool, datetime | None],
            tuple[bool, datetime | None],
        ]
    ]
    existing_templates_by_name: dict[str, models.PostTemplate]
    prepared_posts: list[tuple[dict, str, str | None]]
    post_by_slug: dict[str, models.Post]
    snapshot_post_slugs: set[str]
    validated_redirects: list[_REDIRECT_RESTORE_VALUE]
    redirect_by_key: dict[tuple[str, str], models.SlugRedirect]
    affected_page_group_keys: set[str]
    affected_group_keys: set[str]
    categories_by_name: dict[str, models.Category]
    tags_by_name: dict[str, models.Tag]
    series_by_slug: dict[str, models.Series]


async def _plan_restore(db: AsyncSession, payload: dict) -> _RestorePlan:
    """Validate a snapshot and compute the exact counts a restore would apply.

    Purely read-only: the preview endpoint calls this without touching any
    row, cache, notification, or preview link. ``restore_backup`` runs the same
    plan before writing, so preview and apply accept/reject identical snapshots
    and report matching counts.
    """
    if payload.get("format") != "x-blog-backup" or payload.get("version") != 2:
        raise ValueError("Unsupported backup format (expected x-blog-backup v2)")
    counts = {
        "categories": 0,
        "tags": 0,
        "series": 0,
        "pages_created": 0,
        "pages_updated": 0,
        "redirects_created": 0,
        "redirects_updated": 0,
        "settings_restored": 0,
        "media_metadata_restored": 0,
        "block_rules_restored": 0,
        "templates_created": 0,
        "templates_updated": 0,
        "posts_created": 0,
        "posts_updated": 0,
        "comments_created": 0,
        "comments_skipped": 0,
        "webmentions_restored": 0,
        "webmention_outbox_restored": 0,
        "manifests_restored": 0,
        "ledger_entries_restored": 0,
    }
    _validate_restore_entries(payload)

    existing_pages_by_slug = {p.slug: p for p in list((await db.execute(select(models.Page))).scalars())}
    validated_pages = _validated_pages(payload.get("pages", []))
    validated_settings = _validated_site_settings(payload.get("site_settings", []))
    validated_media_metadata = _validated_media_metadata(payload.get("media_metadata", []))
    validated_comment_block_rules = _validated_comment_block_rules(payload.get("comment_block_rules", []))
    existing_templates_by_name = {
        row.name: row for row in list((await db.execute(select(models.PostTemplate))).scalars())
    }
    validated_post_templates = _validated_post_templates(payload.get("post_templates", []))
    final_page_languages = {slug: page.language for slug, page in existing_pages_by_slug.items()}
    final_page_groups = {slug: page.translation_group_key for slug, page in existing_pages_by_slug.items()}
    for page_in, _created, _updated in validated_pages:
        final_page_languages[page_in.slug] = page_in.language
        final_page_groups[page_in.slug] = page_in.translation_group_key
    try:
        page_translations.ensure_group_assignments_valid(
            (final_page_languages[slug], final_page_groups[slug]) for slug in final_page_groups
        )
    except page_translations.TranslationError as exc:
        raise ValueError("Restore conflicts with an existing page translation group and language pairing") from exc
    affected_page_group_keys: set[str] = {
        page_in.translation_group_key
        for page_in, _created, _updated in validated_pages
        if page_in.translation_group_key is not None
    }
    for page_in, _created, _updated in validated_pages:
        existing_page = existing_pages_by_slug.get(page_in.slug)
        if existing_page is not None and existing_page.translation_group_key:
            affected_page_group_keys.add(existing_page.translation_group_key)

    post_by_slug = {
        p.slug: p for p in list((await db.execute(select(models.Post).options(*POST_EAGER_TAGS))).unique().scalars())
    }
    existing_post_slugs = set(post_by_slug)
    final_languages = {slug: post.language for slug, post in post_by_slug.items()}
    final_groups = {slug: post.translation_group_key for slug, post in post_by_slug.items()}
    prepared_posts: list[tuple[dict, str, str | None]] = []
    snapshot_post_slugs: set[str] = set()
    for item in payload.get("posts", []):
        slug = (item.get("slug") or "").strip()
        if not slug:
            continue
        snapshot_post_slugs.add(slug)
        raw_language = item.get("language")
        if raw_language is None:
            language = default_content_language()
        elif isinstance(raw_language, str) and raw_language in SUPPORTED_CONTENT_LANGUAGES:
            language = raw_language
        else:
            raise ValueError(f"Unsupported language: {raw_language!r}")
        raw_group = item.get("translation_group_key")
        if raw_group is None:
            group_key = None
        elif translations_service.is_valid_translation_group_key(raw_group):
            group_key = raw_group
        else:
            raise ValueError(f"Invalid translation_group_key: {raw_group!r}")
        final_languages[slug] = language
        final_groups[slug] = group_key
        prepared_posts.append((item, language, group_key))
    try:
        translations_service.ensure_group_assignments_valid(
            (final_languages[slug], final_groups[slug]) for slug in final_groups
        )
    except translations_service.TranslationError as exc:
        raise ValueError("Restore conflicts with an existing translation group and language pairing") from exc
    final_post_slugs = existing_post_slugs | snapshot_post_slugs
    validated_webmentions = _validated_webmentions(payload.get("webmentions", []), final_post_slugs)
    validated_webmention_outbox = _validated_webmention_outbox(payload.get("webmention_outbox", []), final_post_slugs)
    validated_post_manifests = _validated_post_manifests(payload.get("post_manifests", []), final_post_slugs)
    existing_manifests: dict[tuple[str, int], models.PostManifest] = {
        (post_slug, row.version): row
        for row, post_slug in list(
            (
                await db.execute(
                    select(models.PostManifest, models.Post.slug).join(
                        models.Post, models.PostManifest.post_id == models.Post.id
                    )
                )
            ).all()
        )
    }
    final_manifest_hashes = {key: row.manifest_sha256 for key, row in existing_manifests.items()}
    for (
        post_slug,
        version,
        publication_sha256,
        manifest_sha256,
        canonical_json,
        signature,
        key_id,
        public_key,
        signed_at,
        _previous_sha256,
    ) in validated_post_manifests:
        key = (post_slug, version)
        existing = existing_manifests.get(key)
        if existing is not None and (
            existing.publication_sha256 != publication_sha256
            or existing.manifest_sha256 != manifest_sha256
            or existing.canonical_json != canonical_json
            or existing.signature != signature
            or existing.key_id != key_id
            or existing.public_key != public_key
            or existing.signed_at != signed_at
        ):
            raise ValueError(
                f"Snapshot publication manifest conflicts with existing immutable manifest: {post_slug} v{version}"
            )
        final_manifest_hashes[key] = manifest_sha256
    for manifest in validated_post_manifests:
        post_slug, version, _pub, _manifest, _canon, _sig, _key, _key_id, _signed, previous_sha256 = manifest
        if version == 1:
            continue
        predecessor_hash = final_manifest_hashes.get((post_slug, version - 1))
        if predecessor_hash is None:
            raise ValueError(
                f"Snapshot publication manifest chain for {post_slug} v{version} is missing previous version"
            )
        if predecessor_hash != previous_sha256:
            raise ValueError(f"Snapshot publication manifest chain mismatch for {post_slug} v{version}")
    validated_ledger_entries = _validated_ledger_entries(payload.get("publication_ledger", []))
    existing_ledger = {
        row.sequence: row for row in list((await db.execute(select(models.PublicationLedgerEntry))).scalars())
    }
    for entry in validated_ledger_entries:
        sequence, entry_hash, canonical_json, signature, key_id, public_key, recorded_at = entry
        existing = existing_ledger.get(sequence)
        if existing is not None and (
            existing.entry_hash != entry_hash
            or existing.canonical_json != canonical_json
            or existing.signature != signature
            or existing.key_id != key_id
            or existing.public_key != public_key
            or existing.recorded_at != recorded_at
        ):
            raise ValueError(f"Snapshot publication ledger conflicts with existing entry: sequence {sequence}")

    affected_group_keys: set[str] = {
        group_key for _item, _language, group_key in prepared_posts if group_key is not None
    }
    for slug in snapshot_post_slugs:
        existing_post = post_by_slug.get(slug)
        if existing_post is not None and existing_post.translation_group_key:
            affected_group_keys.add(existing_post.translation_group_key)

    existing_redirects = list((await db.execute(select(models.SlugRedirect))).scalars())
    existing_page_slugs = set((await db.execute(select(models.Page.slug))).scalars())
    existing_series_slugs = set((await db.execute(select(models.Series.slug))).scalars())
    snapshot_page_slugs = {page.slug for page, _created, _updated in validated_pages}
    snapshot_series_slugs = {
        slug
        for item in payload.get("series", [])
        if isinstance(item, dict)
        for raw_slug in [item.get("slug")]
        if isinstance(raw_slug, str) and (slug := raw_slug.strip())
    }
    snapshot_live_slugs = {
        "page": snapshot_page_slugs,
        "series": snapshot_series_slugs,
        "post": snapshot_post_slugs,
    }
    live_slugs = {
        "page": existing_page_slugs | snapshot_page_slugs,
        "series": existing_series_slugs | snapshot_series_slugs,
        "post": existing_post_slugs | snapshot_post_slugs,
    }
    validated_redirects, redirect_by_key = _validated_slug_redirects(
        payload.get("slug_redirects", []),
        existing_redirects,
        live_slugs=live_slugs,
        snapshot_live_slugs=snapshot_live_slugs,
    )

    categories_by_name = {c.name: c for c in list((await db.execute(select(models.Category))).scalars())}
    seen_categories = set(categories_by_name)
    for item in payload.get("categories", []):
        name = (item.get("name") or "").strip()
        if not name or name in seen_categories:
            continue
        seen_categories.add(name)
        counts["categories"] += 1

    tags_by_name = {t.name: t for t in list((await db.execute(select(models.Tag))).scalars())}
    seen_tags = set(tags_by_name)
    for item in payload.get("tags", []):
        name = (item.get("name") or "").strip()
        if not name or name in seen_tags:
            continue
        seen_tags.add(name)
        counts["tags"] += 1

    series_by_slug = {s.slug: s for s in list((await db.execute(select(models.Series))).scalars())}
    seen_series = set(series_by_slug)
    for item in payload.get("series", []):
        slug = (item.get("slug") or "").strip()
        if not slug or slug in seen_series:
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"series {slug!r} requires a title")
        seen_series.add(slug)
        counts["series"] += 1

    for page_in, _created, _updated in validated_pages:
        if page_in.slug in existing_pages_by_slug:
            counts["pages_updated"] += 1
        else:
            counts["pages_created"] += 1
    for kind, old_slug, _new_slug, _is_manual, _enabled, _created in validated_redirects:
        if (kind, old_slug) in redirect_by_key:
            counts["redirects_updated"] += 1
        else:
            counts["redirects_created"] += 1
    counts["settings_restored"] = len(validated_settings)
    counts["media_metadata_restored"] = len(validated_media_metadata)
    counts["block_rules_restored"] = len(validated_comment_block_rules)
    for template_in, _created, _updated in validated_post_templates:
        if template_in.name in existing_templates_by_name:
            counts["templates_updated"] += 1
        else:
            counts["templates_created"] += 1

    known_post_slugs = set(post_by_slug)
    for item, _language, _group_key in prepared_posts:
        slug = (item.get("slug") or "").strip()
        if slug in known_post_slugs:
            counts["posts_updated"] += 1
        else:
            counts["posts_created"] += 1
            known_post_slugs.add(slug)

    touched_existing_post_ids = {
        post.id
        for item, _language, _group_key in prepared_posts
        if (slug := (item.get("slug") or "").strip())
        and (post := post_by_slug.get(slug)) is not None
        and post.id is not None
    }
    existing_comment_keys: dict[int, set[str]] = {}
    if touched_existing_post_ids:
        rows = await db.execute(
            select(models.Comment.post_id, models.Comment.import_key).where(
                models.Comment.post_id.in_(touched_existing_post_ids)
            )
        )
        for post_id, import_key in rows.all():
            if import_key is not None:
                existing_comment_keys.setdefault(post_id, set()).add(import_key)
    comment_keys_by_slug: dict[str, set[str]] = {}
    for item, _language, _group_key in prepared_posts:
        slug = (item.get("slug") or "").strip()
        existing_post = post_by_slug.get(slug)
        if existing_post is not None and existing_post.id is not None:
            comment_keys_by_slug[slug] = set(existing_comment_keys.get(existing_post.id, set()))
    for item, _language, _group_key in prepared_posts:
        slug = (item.get("slug") or "").strip()
        keys = comment_keys_by_slug.setdefault(slug, set())
        for cmeta in item.get("comments") or []:
            key = cmeta.get("import_key")
            if key is not None and key in keys:
                counts["comments_skipped"] += 1
                continue
            counts["comments_created"] += 1
            if key is not None:
                keys.add(key)
    counts["webmentions_restored"] = len(validated_webmentions)
    counts["webmention_outbox_restored"] = len(validated_webmention_outbox)
    counts["manifests_restored"] = len(validated_post_manifests)
    counts["ledger_entries_restored"] = len(validated_ledger_entries)

    return _RestorePlan(
        payload=payload,
        counts=counts,
        validated_pages=validated_pages,
        existing_pages_by_slug=existing_pages_by_slug,
        validated_settings=validated_settings,
        validated_media_metadata=validated_media_metadata,
        validated_comment_block_rules=validated_comment_block_rules,
        validated_webmentions=validated_webmentions,
        validated_webmention_outbox=validated_webmention_outbox,
        validated_post_manifests=validated_post_manifests,
        validated_ledger_entries=validated_ledger_entries,
        validated_post_templates=validated_post_templates,
        existing_templates_by_name=existing_templates_by_name,
        prepared_posts=prepared_posts,
        post_by_slug=post_by_slug,
        snapshot_post_slugs=snapshot_post_slugs,
        validated_redirects=validated_redirects,
        redirect_by_key=redirect_by_key,
        affected_page_group_keys=affected_page_group_keys,
        affected_group_keys=affected_group_keys,
        categories_by_name=categories_by_name,
        tags_by_name=tags_by_name,
        series_by_slug=series_by_slug,
    )


async def preview_backup(db: AsyncSession, payload: dict) -> dict:
    """Validate a snapshot and report its counts and preservation warning."""
    plan = await _plan_restore(db, payload)
    return {**plan.counts, "warnings": [_RESTORE_PRESERVED_WARNING]}


async def restore_backup(db: AsyncSession, payload: dict) -> dict:
    """Import an ``x-blog-backup`` snapshot via natural-key upserts.

    Validation and planned counts come from the same read-only plan the
    preview endpoint uses. Categories/tags upsert by name, series by slug,
    pages by slug, slug redirects by (kind, old_slug), site settings by key,
    media metadata by upload URL, comment block rules by (kind, value), posts
    by slug, and comments by (post, import_key). Raises ``ValueError`` for
    validation errors or invariant conflicts so the route can return 422.
    """
    plan = await _plan_restore(db, payload)
    payload = plan.payload
    validated_pages = plan.validated_pages
    existing_pages_by_slug = plan.existing_pages_by_slug
    validated_settings = plan.validated_settings
    validated_media_metadata = plan.validated_media_metadata
    validated_comment_block_rules = plan.validated_comment_block_rules
    validated_webmentions = plan.validated_webmentions
    validated_webmention_outbox = plan.validated_webmention_outbox
    validated_post_manifests = plan.validated_post_manifests
    validated_ledger_entries = plan.validated_ledger_entries
    validated_post_templates = plan.validated_post_templates
    existing_templates_by_name = plan.existing_templates_by_name
    prepared_posts = plan.prepared_posts
    post_by_slug = plan.post_by_slug
    validated_redirects = plan.validated_redirects
    redirect_by_key = plan.redirect_by_key
    affected_page_group_keys = plan.affected_page_group_keys
    affected_group_keys = plan.affected_group_keys
    cat_by_name = plan.categories_by_name
    tag_by_name = plan.tags_by_name
    series_by_slug = plan.series_by_slug

    # The whole import must COMMIT: get_db closes the session without committing
    # (a bare db.close() rolls back the pending transaction), so flush-only work
    # here silently persisted nothing in production even though the endpoint
    # returned 200 with created/updated counts. Every other write path commits
    # explicitly for exactly this reason. A mid-import exception rolls back so
    # no half-imported state survives.
    restored_post_ids: set[int] = set()
    restore_changes: list[tuple[models.Post, post_lifecycle.PostState]] = []
    announce_candidates: list[models.Post] = []
    now = utc_now_naive()
    try:
        # Categories, tags, series — upsert by natural key, then flush so ids
        # exist for the post FK/relationship assignments below.
        for item in payload.get("categories", []):
            name = (item.get("name") or "").strip()
            if not name or name in cat_by_name:
                continue
            cat_by_name[name] = models.Category(name=name)
            db.add(cat_by_name[name])

        for item in payload.get("tags", []):
            name = (item.get("name") or "").strip()
            if not name or name in tag_by_name:
                continue
            tag_by_name[name] = models.Tag(name=name)
            db.add(tag_by_name[name])

        for item in payload.get("series", []):
            slug = (item.get("slug") or "").strip()
            if not slug:
                continue
            series = series_by_slug.get(slug)
            if series is None:
                title = item.get("title")
                if not isinstance(title, str) or not title.strip():
                    raise ValueError(f"series {slug!r} requires a title")
                series = models.Series(slug=slug, title=title.strip())
                db.add(series)
                series_by_slug[slug] = series
            else:
                series.title = item.get("title") or series.title
            series.description = item.get("description")

        for template_in, created_field, updated_field in validated_post_templates:
            template = existing_templates_by_name.get(template_in.name)
            if template is None:
                template = models.PostTemplate(name=template_in.name)
                db.add(template)
                existing_templates_by_name[template_in.name] = template
            template.description = template_in.description
            template.title = template_in.title
            template.slug = template_in.slug
            template.body = template_in.body
            template.category_name = template_in.category_name
            template.tags_json = json.dumps(template_in.tags, ensure_ascii=False)
            template.series_slug = template_in.series_slug
            has_created, created_at = created_field
            if has_created and created_at is not None:
                template.created_at = created_at
            has_updated, updated_at = updated_field
            if has_updated and updated_at is not None:
                template.updated_at = updated_at

        # Pages, redirects, and runtime settings (v2 entities). All values were
        # validated above; updates and creates share the transaction below.
        page_by_slug = existing_pages_by_slug
        # Temporarily ungroup pages whose pairing this snapshot rewrites so
        # swapping languages between paired members cannot trip the unique
        # (group, language) index on an intermediate flush.
        touched_page_groups = [
            existing_page
            for page_in, _created, _updated in validated_pages
            if (existing_page := page_by_slug.get(page_in.slug)) is not None and existing_page.translation_group_key
        ]
        for existing_page in touched_page_groups:
            existing_page.translation_group_key = None
        if touched_page_groups:
            await db.flush()
        for page_in, created_field, updated_field in validated_pages:
            page = page_by_slug.get(page_in.slug)
            if page is None:
                page = models.Page(
                    slug=page_in.slug,
                    title=page_in.title,
                    language=page_in.language,
                    translation_group_key=page_in.translation_group_key,
                    content=page_in.content,
                    published=page_in.published,
                )
                db.add(page)
                page_by_slug[page_in.slug] = page
            else:
                page.title = page_in.title
                page.language = page_in.language
                page.translation_group_key = page_in.translation_group_key
                page.content = page_in.content
                page.published = page_in.published
            has_created, created_at = created_field
            if has_created:
                page.created_at = created_at
            has_updated, updated_at = updated_field
            if has_updated:
                page.updated_at = updated_at

        for kind, old_slug, new_slug, is_manual, enabled, created_field in validated_redirects:
            key = (kind, old_slug)
            redirect = redirect_by_key.get(key)
            if redirect is None:
                redirect = models.SlugRedirect(
                    kind=kind,
                    old_slug=old_slug,
                    new_slug=new_slug,
                    is_manual=is_manual,
                    enabled=enabled,
                )
                db.add(redirect)
                redirect_by_key[key] = redirect
            else:
                redirect.new_slug = new_slug
                redirect.is_manual = is_manual
                redirect.enabled = enabled
            has_created, created_at = created_field
            if has_created:
                redirect.created_at = created_at

        for key, canonical_value in validated_settings:
            await upsert_site_setting(db, key, canonical_value, commit=False)

        media_metadata_by_url = {
            row.url: row for row in list((await db.execute(select(models.MediaMetadata))).scalars())
        }
        for url, alt_text, caption in validated_media_metadata:
            row = media_metadata_by_url.get(url)
            if not alt_text and not caption:
                if row is not None:
                    await db.delete(row)
                    del media_metadata_by_url[url]
                continue
            if row is None:
                row = models.MediaMetadata(url=url, alt_text=alt_text, caption=caption)
                db.add(row)
                media_metadata_by_url[url] = row
            else:
                row.alt_text = alt_text
                row.caption = caption

        existing_block_rules = {
            (row.kind, row.value): row for row in list((await db.execute(select(models.CommentBlockRule))).scalars())
        }
        for kind, normalized in validated_comment_block_rules:
            key = (kind, normalized)
            if key not in existing_block_rules:
                rule = models.CommentBlockRule(kind=kind, value=normalized)
                db.add(rule)
                existing_block_rules[key] = rule

        await db.flush()
        await page_translations.clear_singleton_groups(db, affected_page_group_keys)

        # Temporarily ungroup existing posts whose pairing is rewritten by this
        # snapshot: swapping languages between paired members must not trip the
        # unique (group, language) index on an intermediate flush.
        touched_slugs = {(item.get("slug") or "").strip() for item, _, _ in prepared_posts}
        touched_existing = [
            post_by_slug[slug]
            for slug in touched_slugs
            if slug in post_by_slug and post_by_slug[slug].translation_group_key
        ]
        for post in touched_existing:
            post.translation_group_key = None
        if touched_existing:
            await db.flush()

        # Pass 1: upsert every post's own fields (comments/search wait for ids).
        post_records: list[tuple[models.Post, dict]] = []
        for item, language, group_key in prepared_posts:
            slug = (item.get("slug") or "").strip()
            post = post_by_slug.get(slug)
            before: post_lifecycle.PostState | None = None
            if post is None:
                post = models.Post(slug=slug)
                db.add(post)
                post_by_slug[slug] = post
            else:
                before = post_lifecycle.capture_post_state(post)
            post.title = (item.get("title") or "Untitled")[:200]
            post.language = language
            post.translation_group_key = group_key
            post.content = item.get("content") or ""
            post.excerpt = item.get("excerpt")
            post.pinned = bool(item.get("pinned", False))
            post.ai_assisted = bool(item.get("ai_assisted", False))
            target_published = bool(item.get("published", True))
            # A restored snapshot of an already-published post is not a
            # draft->published transition (preserve its stored publish_at/None
            # like created_at); restoring a draft/scheduled post to published
            # does normalize publish_at through the shared rule.
            before_status = before.status if before is not None else ("published" if target_published else "draft")
            post_lifecycle.apply_publish_transition(
                post,
                before_status=before_status,
                published=target_published,
                publish_at_provided=True,
                publish_at=_from_iso(item.get("publish_at")),
                now=now,
            )
            if before is not None:
                restore_changes.append((post, before))
            if before is None or not before.visible:
                announce_candidates.append(post)
            restored_created = _from_iso(item.get("created_at"))
            if restored_created is not None:
                post.created_at = restored_created
            post.cover_image = item.get("cover_image")
            post.audio_url = item.get("audio_url")
            post.audio_transcript = item.get("audio_transcript")
            post.audio_duration_seconds = item.get("audio_duration_seconds")
            post.views = int(item.get("views") or 0)
            post.likes = int(item.get("likes") or 0)
            category_name = item.get("category")
            post.category = cat_by_name.get(category_name) if category_name else None
            post.series = series_by_slug.get(item.get("series")) if item.get("series") else None
            post.series_order = int(item.get("series_order") or 0)
            post.tags = [tag_by_name[t] for t in (item.get("tags") or []) if t in tag_by_name]
            post_records.append((post, item))

        await db.flush()  # post ids (and link rows) for the search/comment passes
        for post, _item in post_records:
            if post.id is not None:
                restored_post_ids.add(post.id)
        await translations_service.clear_singleton_groups(db, affected_group_keys)

        existing_manifests = {
            (post_slug, row.version): row
            for row, post_slug in (
                await db.execute(
                    select(models.PostManifest, models.Post.slug).join(
                        models.Post, models.PostManifest.post_id == models.Post.id
                    )
                )
            ).all()
        }
        for (
            post_slug,
            version,
            publication_sha256,
            manifest_sha256,
            canonical_json,
            signature,
            key_id,
            public_key,
            signed_at,
            _previous_sha256,
        ) in validated_post_manifests:
            key = (post_slug, version)
            if key in existing_manifests:
                continue
            post = post_by_slug[post_slug]
            row = models.PostManifest(
                post_id=post.id,
                version=version,
                publication_sha256=publication_sha256,
                manifest_sha256=manifest_sha256,
                canonical_json=canonical_json,
                signature=signature,
                key_id=key_id,
                public_key=public_key,
                signed_at=signed_at,
            )
            db.add(row)
            existing_manifests[key] = row

        existing_ledger_sequences = set((await db.execute(select(models.PublicationLedgerEntry.sequence))).scalars())
        for entry in validated_ledger_entries:
            sequence, entry_hash, canonical_json, signature, key_id, public_key, recorded_at = entry
            if sequence in existing_ledger_sequences:
                continue
            db.add(
                models.PublicationLedgerEntry(
                    sequence=sequence,
                    entry_hash=entry_hash,
                    canonical_json=canonical_json,
                    signature=signature,
                    key_id=key_id,
                    public_key=public_key,
                    recorded_at=recorded_at,
                )
            )

        existing_webmentions = {
            (slug, row.source_url): row
            for row, slug in (
                await db.execute(
                    select(models.Webmention, models.Post.slug).join(
                        models.Post, models.Webmention.post_id == models.Post.id
                    )
                )
            ).all()
        }
        for (
            post_slug,
            source_url,
            target_url,
            source_title,
            source_ip,
            status,
            reject_reason,
            created_field,
            reviewed_field,
        ) in validated_webmentions:
            post = post_by_slug[post_slug]
            row = existing_webmentions.get((post_slug, source_url))
            if row is None:
                row = models.Webmention(post_id=post.id, source_url=source_url)
                db.add(row)
                existing_webmentions[(post_slug, source_url)] = row
            else:
                row.post_id = post.id
            row.target_url = target_url
            row.source_title = source_title
            row.source_ip = source_ip
            row.status = status
            row.reject_reason = reject_reason
            has_created, created_at = created_field
            if has_created and created_at is not None:
                row.created_at = created_at
            has_reviewed, reviewed_at = reviewed_field
            if has_reviewed:
                row.reviewed_at = reviewed_at

        existing_outbox = {
            (slug, row.target_url): row
            for row, slug in (
                await db.execute(
                    select(models.WebmentionOutbox, models.Post.slug).join(
                        models.Post, models.WebmentionOutbox.post_id == models.Post.id
                    )
                )
            ).all()
        }
        for (
            post_slug,
            source_url,
            target_url,
            endpoint_url,
            status,
            attempts,
            response_status,
            last_error,
            last_attempt_field,
            created_field,
            updated_field,
        ) in validated_webmention_outbox:
            post = post_by_slug[post_slug]
            row = existing_outbox.get((post_slug, target_url))
            if row is None:
                row = models.WebmentionOutbox(post_id=post.id, source_url=source_url, target_url=target_url)
                db.add(row)
                existing_outbox[(post_slug, target_url)] = row
            else:
                row.post_id = post.id
            row.source_url = source_url
            row.endpoint_url = endpoint_url
            row.status = status
            row.attempts = attempts
            row.response_status = response_status
            row.last_error = last_error
            has_attempt, last_attempt_at = last_attempt_field
            if has_attempt:
                row.last_attempt_at = last_attempt_at
            has_created, created_at = created_field
            if has_created and created_at is not None:
                row.created_at = created_at
            has_updated, updated_at = updated_field
            if has_updated and updated_at is not None:
                row.updated_at = updated_at
        await db.flush()

        # Pass 2: search bigrams and comment threads, keyed by now-stable ids.
        for post, item in post_records:
            await replace_post_search_bigrams(db, post)

            new_by_ordinal: dict[int, models.Comment] = {}
            metas = item.get("comments") or []
            for ordinal, cmeta in enumerate(metas):
                key = cmeta.get("import_key")
                if key is not None:
                    existing = (
                        (
                            await db.execute(
                                select(models.Comment).where(
                                    models.Comment.import_key == key, models.Comment.post_id == post.id
                                )
                            )
                        )
                        .scalars()
                        .first()
                    )
                    if existing is not None:
                        new_by_ordinal[ordinal] = existing
                        continue
                comment = models.Comment(
                    post_id=post.id,
                    nickname=(cmeta.get("nickname") or "")[:50],
                    email=cmeta.get("email"),
                    content=cmeta.get("content") or "",
                    quote=(cmeta.get("quote") or None),
                    ip_address=cmeta.get("ip_address"),
                    is_approved=bool(cmeta.get("is_approved", True)),
                    is_featured=bool(cmeta.get("is_featured", False)) and bool(cmeta.get("is_approved", True)),
                    reviewed_at=_from_iso(cmeta.get("reviewed_at")),
                    created_at=_from_iso(cmeta.get("created_at")),
                    # Reader accounts don't round-trip: a reader-attributed
                    # comment restores as anonymous free-text.
                    import_key=key,
                )
                db.add(comment)
                new_by_ordinal[ordinal] = comment
            await db.flush()  # comment ids for parent re-wiring
            for ordinal, cmeta in enumerate(metas):
                parent_ordinal = cmeta.get("parent_ordinal")
                if parent_ordinal is not None and parent_ordinal in new_by_ordinal:
                    new_by_ordinal[ordinal].parent_id = new_by_ordinal[parent_ordinal].id

        # Restore rewinds each post's published views/likes counter to the
        # snapshot, but a backup carries NO per-day breakdown — so the pre-restore
        # post_views_daily rows from the live instance would keep summing into the
        # admin trend chart, permanently disagreeing with the restored counter
        # (re-restoring never fixes it deep-dive). Delete the
        # daily rows for every restored post in the same transaction: the trend
        # restarts from the restored counter and only tracks views forward, which
        # matches both the fresh-instance case (no rows) and the documented
        # "tracks forward only, no backfill" trend.
        if restored_post_ids:
            await db.execute(delete(models.PostViewsDaily).where(models.PostViewsDaily.post_id.in_(restored_post_ids)))
        await post_lifecycle.revoke_stale_preview_links(db, restore_changes)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise ValueError("Restore conflicts with an existing translation group and language pairing") from exc
        raise
    except Exception:
        await db.rollback()
        raise
    # Restored content is live immediately, so every public cache the restore
    # could have changed is invalidated through the shared post lifecycle
    # boundary (posts, feeds/sitemap, series, search, upload refs, categories,
    # tags) plus the view/like counter caches (restore rewinds those counters),
    # and every newly visible restored post gets the publish fan-out the same
    # as a freshly authored post.
    post_lifecycle.invalidate_post_caches()
    clear_counter_caches()
    await post_lifecycle.announce_published_posts(db, announce_candidates)
    return plan.counts
