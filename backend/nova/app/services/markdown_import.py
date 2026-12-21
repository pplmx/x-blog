"""Markdown import: parse the v2 frontmatter contract, resolve natural keys.

All validation happens before any write, so a malformed file or an unknown
taxonomy can never leave a partial post behind. The parser intentionally
accepts the exported contract (YAML frontmatter, JSON-compatible scalars) and
also normal hand-written YAML through ``yaml.safe_load``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import get_args

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.core.config import ContentLanguage, default_content_language
from app.repositories import posts as posts_repo
from app.services import page_translations
from app.services import translations as translations_service

MAX_IMPORT_BYTES = 2_000_000
# Frontmatter is metadata only; cap it before YAML parsing so a 2 MB metadata
# blob cannot burn CPU/memory in the event loop (import is admin-only, but one
# request should never pin a worker).
MAX_FRONTMATTER_CHARS = 64_000
MAX_TAGS = 50
MAX_TAG_LEN = 50
MAX_TITLE_LEN = 200
MAX_SLUG_LEN = 200
_SUPPORTED_LANGUAGES = set(get_args(ContentLanguage))
_ALLOWED_FRONTMATTER_KEYS = {
    "title",
    "slug",
    "status",
    "category",
    "tags",
    "series",
    "published_at",
    "language",
    "translation_group",
}
_PAGE_ALLOWED_FRONTMATTER_KEYS = {
    "kind",
    "title",
    "slug",
    "status",
    "language",
    "translation_group",
}


class ImportValidationError(Exception):
    def __init__(self, errors: list[tuple[str, str]]):
        self.errors = errors
        super().__init__("; ".join(f"{field}: {message}" for field, message in errors))


class ImportConflictError(Exception):
    def __init__(self, slug: str):
        self.slug = slug
        super().__init__(f"Slug '{slug}' already exists")


class ImportGroupConflictError(Exception):
    """Import would add a second post in the same language to a group."""


@dataclass(frozen=True)
class ParsedImport:
    title: str
    slug: str
    content: str
    category: str | None
    tags: list[str]
    series: str | None
    language: str
    translation_group: str | None


@dataclass(frozen=True)
class ResolvedImport:
    category_id: int | None
    series_id: int | None
    tags: list[str]
    translation_group_key: str | None
    joins_existing_translation_group: bool


@dataclass(frozen=True)
class ParsedPageImport:
    title: str
    slug: str
    content: str
    language: str
    translation_group: str | None


@dataclass(frozen=True)
class ResolvedPageImport:
    translation_group_key: str | None
    joins_existing_translation_group: bool


def _base36(value: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if value == 0:
        return "0"
    out: list[str] = []
    while value:
        value, rem = divmod(value, 36)
        out.append(digits[rem])
    return "".join(reversed(out))


def derive_slug(title: str, *, prefix: str = "post") -> str:
    """Match the editor's ASCII slug rule, with a deterministic fallback.

    All-digit slugs are rejected by the post schema (the public route treats
    them as ids), so a numeric-only result falls back to the hash slug too.
    """
    slug = re.sub(r"[^a-z0-9\s-]", "", title.lower())
    slug = re.sub(r"\s+", "-", slug)
    slug = re.sub(r"-+", "-", slug).strip("-")
    if slug and not (slug.isdigit() and slug.isascii()):
        return slug
    # JS charCodeAt iterates UTF-16 code units; use the same unit sequence so
    # the fallback matches the admin editor's generateSlug().
    encoded = title.encode("utf-16-le", errors="surrogatepass")
    value = 0
    for index in range(0, len(encoded), 2):
        code_unit = encoded[index] | (encoded[index + 1] << 8)
        value = (value * 31 + code_unit) & 0x7FFFFFFF
    return f"{prefix}-{_base36(value)}"


def _split_frontmatter(text: str) -> tuple[str, str]:
    # Accept LF and CRLF delimiters without normalizing line endings: the body
    # is preserved byte-for-byte (a Windows-edited file still round-trips).
    opening = re.match(r"---\r?\n", text)
    if opening is None:
        raise ImportValidationError([("frontmatter", "file must start with a YAML frontmatter block")])
    rest = text[opening.end() :]
    closing = re.search(r"\r?\n---(?:\r?\n|$)", rest)
    if closing is None:
        raise ImportValidationError([("frontmatter", "frontmatter is missing its closing --- delimiter")])
    return rest[: closing.start()], rest[closing.end() :]


def _as_string(value: object, field: str, errors: list[tuple[str, str]], *, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append((field, "must be a string"))
        return None
    if "\x00" in value:
        errors.append((field, "must not contain NUL characters"))
        return None
    value = value.strip()
    if not value:
        errors.append((field, "must not be empty"))
        return None
    if len(value) > max_len:
        errors.append((field, f"must be at most {max_len} characters"))
        return None
    return value


def parse_markdown_import(text: str) -> ParsedImport:
    frontmatter, body = _split_frontmatter(text)
    if len(frontmatter) > MAX_FRONTMATTER_CHARS:
        raise ImportValidationError([("frontmatter", f"must be at most {MAX_FRONTMATTER_CHARS} characters")])
    try:
        raw = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        raise ImportValidationError([("frontmatter", f"invalid YAML: {exc}")]) from exc
    if not isinstance(raw, dict):
        raise ImportValidationError([("frontmatter", "must be a YAML mapping")])
    # Unknown keys are not silently imported (likely typos in a hand-edited
    # file); non-string YAML keys are rejected too rather than crashing sorting.
    unknown = [key for key in raw if not isinstance(key, str) or key not in _ALLOWED_FRONTMATTER_KEYS]
    if unknown:
        labels = ", ".join(sorted(str(key) for key in unknown))
        raise ImportValidationError([("frontmatter", f"unknown field(s): {labels}")])

    errors: list[tuple[str, str]] = []
    raw_title = raw.get("title")
    title = _as_string(raw_title, "title", errors, max_len=MAX_TITLE_LEN)
    if raw_title is None:
        errors.append(("title", "is required"))

    raw_slug = raw.get("slug")
    slug: str | None = None
    if raw_slug is not None:
        slug = _as_string(raw_slug, "slug", errors, max_len=MAX_SLUG_LEN)
        if slug is not None:
            if not schemas.SLUG_PATTERN.fullmatch(slug):
                errors.append(("slug", "must match lowercase ASCII words separated by hyphens"))
                slug = None
            elif slug.isdigit() and slug.isascii():
                errors.append(("slug", "must contain at least one non-digit character"))
                slug = None
    elif title is not None:
        slug = derive_slug(title)

    category = _as_string(raw.get("category"), "category", errors, max_len=50)
    series = _as_string(raw.get("series"), "series", errors, max_len=MAX_SLUG_LEN)

    language = default_content_language()
    if "language" in raw:
        raw_language = raw.get("language")
        if not isinstance(raw_language, str):
            errors.append(("language", "must be a string"))
        else:
            candidate_language = raw_language.strip()
            if candidate_language not in _SUPPORTED_LANGUAGES:
                errors.append(("language", "must be one of: en, zh"))
            else:
                language = candidate_language

    translation_group: str | None = None
    if "translation_group" in raw:
        raw_group = raw.get("translation_group")
        if not isinstance(raw_group, str):
            errors.append(("translation_group", "must be a string"))
        else:
            candidate_group = raw_group.strip()
            if not translations_service.is_valid_translation_group_key(candidate_group):
                errors.append(("translation_group", "must be a 32-character lowercase hex key"))
            else:
                translation_group = candidate_group

    raw_tags = raw.get("tags")
    tags: list[str] = []
    if raw_tags is not None:
        if not isinstance(raw_tags, list):
            errors.append(("tags", "must be a list"))
        elif len(raw_tags) > MAX_TAGS:
            errors.append(("tags", f"must contain at most {MAX_TAGS} entries"))
        else:
            seen_tags: set[str] = set()
            for item in raw_tags:
                if item is None:
                    errors.append(("tags", "must contain only non-empty strings"))
                    continue
                tag = _as_string(item, "tags", errors, max_len=MAX_TAG_LEN)
                if tag is not None and tag not in seen_tags:
                    seen_tags.add(tag)
                    tags.append(tag)

    # Empty/whitespace bodies are valid drafts (matching PostCreate and the
    # editor autosave path), so export -> import round-trips them. NUL bytes
    # are rejected by schemas.NonNulStr and by PostgreSQL text columns.
    if "\x00" in body:
        errors.append(("content", "must not contain NUL characters"))
    if errors or title is None or slug is None:
        raise ImportValidationError(errors or [("frontmatter", "title and slug are required")])
    return ParsedImport(
        title=title,
        slug=slug,
        content=body,
        category=category,
        tags=tags,
        series=series,
        language=language,
        translation_group=translation_group,
    )


def parse_page_markdown_import(text: str) -> ParsedPageImport:
    """Parse a page Markdown export/import file (``kind: "page"``)."""
    frontmatter, body = _split_frontmatter(text)
    if len(frontmatter) > MAX_FRONTMATTER_CHARS:
        raise ImportValidationError([("frontmatter", f"must be at most {MAX_FRONTMATTER_CHARS} characters")])
    try:
        raw = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        raise ImportValidationError([("frontmatter", f"invalid YAML: {exc}")]) from exc
    if not isinstance(raw, dict):
        raise ImportValidationError([("frontmatter", "must be a YAML mapping")])
    unknown = [key for key in raw if not isinstance(key, str) or key not in _PAGE_ALLOWED_FRONTMATTER_KEYS]
    if unknown:
        labels = ", ".join(sorted(str(key) for key in unknown))
        raise ImportValidationError([("frontmatter", f"unknown field(s): {labels}")])

    errors: list[tuple[str, str]] = []
    if raw.get("kind") != "page":
        errors.append(("kind", 'must be "page"'))
    raw_title = raw.get("title")
    title = _as_string(raw_title, "title", errors, max_len=MAX_TITLE_LEN)
    if raw_title is None:
        errors.append(("title", "is required"))
    raw_slug = raw.get("slug")
    slug: str | None = None
    if raw_slug is not None:
        slug = _as_string(raw_slug, "slug", errors, max_len=MAX_SLUG_LEN)
        if slug is not None:
            if not schemas.SLUG_PATTERN.fullmatch(slug):
                errors.append(("slug", "must match lowercase ASCII words separated by hyphens"))
                slug = None
            elif slug.isdigit() and slug.isascii():
                errors.append(("slug", "must contain at least one non-digit character"))
                slug = None
    elif title is not None:
        slug = derive_slug(title, prefix="page")

    status = raw.get("status")
    if status is not None and (not isinstance(status, str) or status.strip() not in {"draft", "published"}):
        errors.append(("status", "must be one of: draft, published"))

    language = default_content_language()
    if "language" in raw:
        raw_language = raw.get("language")
        if not isinstance(raw_language, str):
            errors.append(("language", "must be a string"))
        else:
            candidate_language = raw_language.strip()
            if candidate_language not in _SUPPORTED_LANGUAGES:
                errors.append(("language", "must be one of: en, zh"))
            else:
                language = candidate_language

    translation_group: str | None = None
    if "translation_group" in raw:
        raw_group = raw.get("translation_group")
        if not isinstance(raw_group, str):
            errors.append(("translation_group", "must be a string"))
        else:
            candidate_group = raw_group.strip()
            if not translations_service.is_valid_translation_group_key(candidate_group):
                errors.append(("translation_group", "must be a 32-character lowercase hex key"))
            else:
                translation_group = candidate_group

    if "\x00" in body:
        errors.append(("content", "must not contain NUL characters"))
    if errors or title is None or slug is None:
        raise ImportValidationError(errors or [("frontmatter", "title and slug are required")])
    return ParsedPageImport(
        title=title,
        slug=slug,
        content=body,
        language=language,
        translation_group=translation_group,
    )


async def resolve_page_import(db: AsyncSession, parsed: ParsedPageImport) -> ResolvedPageImport:
    """Reject slug and translation-group conflicts before any page write."""
    existing_page = (
        await db.execute(select(models.Page.id).where(models.Page.slug == parsed.slug))
    ).scalar_one_or_none()
    if existing_page is not None:
        raise ImportConflictError(parsed.slug)
    joins_existing_group = False
    if parsed.translation_group is not None:
        try:
            await page_translations.ensure_language_available(db, parsed.translation_group, parsed.language)
        except page_translations.TranslationError as exc:
            raise ImportGroupConflictError(
                f"Translation group '{parsed.translation_group}' already contains a page in "
                f"language '{parsed.language}'; change the frontmatter language or "
                "translation_group and try again"
            ) from exc
        peer = (
            await db.execute(
                select(models.Page.id).where(models.Page.translation_group_key == parsed.translation_group).limit(1)
            )
        ).scalar_one_or_none()
        joins_existing_group = peer is not None
    return ResolvedPageImport(
        translation_group_key=parsed.translation_group,
        joins_existing_translation_group=joins_existing_group,
    )


async def resolve_import(db: AsyncSession, parsed: ParsedImport) -> ResolvedImport:
    """Resolve natural keys and reject collisions before any write."""
    if await posts_repo.get_post_by_slug(db, parsed.slug):
        raise ImportConflictError(parsed.slug)

    joins_existing_group = False
    if parsed.translation_group is not None:
        try:
            joins_existing_group = await translations_service.resolve_group_for_new_member(
                db, parsed.translation_group, parsed.language
            )
        except translations_service.TranslationError as exc:
            raise ImportGroupConflictError(
                f"Translation group '{parsed.translation_group}' already contains a post in "
                f"language '{parsed.language}'; change the frontmatter language or "
                "translation_group and try again"
            ) from exc

    category_id: int | None = None
    errors: list[tuple[str, str]] = []
    if parsed.category is not None:
        category = (
            await db.execute(select(models.Category).where(models.Category.name == parsed.category))
        ).scalar_one_or_none()
        if category is None:
            errors.append(("category", f"unknown category '{parsed.category}'"))
        else:
            category_id = category.id

    series_id: int | None = None
    if parsed.series is not None:
        series = (
            await db.execute(select(models.Series).where(models.Series.slug == parsed.series))
        ).scalar_one_or_none()
        if series is None:
            errors.append(("series", f"unknown series '{parsed.series}'"))
        else:
            series_id = series.id

    if parsed.tags:
        found = {
            tag.name for tag in (await db.execute(select(models.Tag).where(models.Tag.name.in_(parsed.tags)))).scalars()
        }
        missing = [name for name in parsed.tags if name not in found]
        if missing:
            errors.append(("tags", f"unknown tag(s): {', '.join(missing)}"))
    if errors:
        raise ImportValidationError(errors)
    return ResolvedImport(
        category_id=category_id,
        series_id=series_id,
        tags=parsed.tags,
        translation_group_key=parsed.translation_group,
        joins_existing_translation_group=joins_existing_group,
    )
