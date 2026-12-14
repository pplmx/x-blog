"""Markdown import: parse the v1 frontmatter contract, resolve natural keys.

All validation happens before any write, so a malformed file or an unknown
taxonomy can never leave a partial post behind. The parser intentionally
accepts the exported contract (YAML frontmatter, JSON-compatible scalars) and
also normal hand-written YAML through ``yaml.safe_load``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.repositories import posts as posts_repo

MAX_IMPORT_BYTES = 2_000_000
MAX_TAGS = 50
MAX_TAG_LEN = 50
MAX_TITLE_LEN = 200
MAX_SLUG_LEN = 200
_ALLOWED_FRONTMATTER_KEYS = {
    "title",
    "slug",
    "status",
    "category",
    "tags",
    "series",
    "published_at",
}


class ImportValidationError(Exception):
    def __init__(self, errors: list[tuple[str, str]]):
        self.errors = errors
        super().__init__("; ".join(f"{field}: {message}" for field, message in errors))


class ImportConflictError(Exception):
    def __init__(self, slug: str):
        self.slug = slug
        super().__init__(f"Slug '{slug}' already exists")


@dataclass(frozen=True)
class ParsedImport:
    title: str
    slug: str
    content: str
    category: str | None
    tags: list[str]
    series: str | None


@dataclass(frozen=True)
class ResolvedImport:
    category_id: int | None
    series_id: int | None
    tags: list[str]


def _base36(value: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if value == 0:
        return "0"
    out: list[str] = []
    while value:
        value, rem = divmod(value, 36)
        out.append(digits[rem])
    return "".join(reversed(out))


def derive_slug(title: str) -> str:
    """Match the editor's ASCII slug rule, with a deterministic CJK fallback."""
    slug = re.sub(r"[^a-z0-9\s-]", "", title.lower())
    slug = re.sub(r"\s+", "-", slug)
    slug = re.sub(r"-+", "-", slug).strip("-")
    if slug:
        return slug
    # JS charCodeAt iterates UTF-16 code units; use the same unit sequence so
    # the fallback matches the admin editor's generateSlug().
    encoded = title.encode("utf-16-le", errors="surrogatepass")
    value = 0
    for index in range(0, len(encoded), 2):
        code_unit = encoded[index] | (encoded[index + 1] << 8)
        value = (value * 31 + code_unit) & 0x7FFFFFFF
    return f"post-{_base36(value)}"


def _split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---\n"):
        raise ImportValidationError([("frontmatter", "file must start with a YAML frontmatter block")])
    rest = text[4:]
    closing = rest.find("\n---\n")
    if closing >= 0:
        return rest[:closing], rest[closing + 5 :]
    if rest.endswith("\n---"):
        return rest[:-4], ""
    raise ImportValidationError([("frontmatter", "frontmatter is missing its closing --- delimiter")])


def _as_string(value: object, field: str, errors: list[tuple[str, str]], *, max_len: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        errors.append((field, "must be a string"))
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
    try:
        raw = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        raise ImportValidationError([("frontmatter", f"invalid YAML: {exc}")]) from exc
    if not isinstance(raw, dict):
        raise ImportValidationError([("frontmatter", "must be a YAML mapping")])
    if set(raw) - _ALLOWED_FRONTMATTER_KEYS:
        # Unknown keys are not silently imported; they are likely typos in a
        # hand-edited file. The exported contract never emits extra keys.
        unknown = ", ".join(sorted(set(raw) - _ALLOWED_FRONTMATTER_KEYS))
        raise ImportValidationError([("frontmatter", f"unknown field(s): {unknown}")])

    errors: list[tuple[str, str]] = []
    title = _as_string(raw.get("title"), "title", errors, max_len=MAX_TITLE_LEN)
    if title is None and "title" not in raw:
        errors.append(("title", "is required"))
    elif title is None and raw.get("title") is not None:
        pass  # _as_string already recorded the field error

    raw_slug = raw.get("slug")
    slug: str | None = None
    if raw_slug is not None:
        slug = _as_string(raw_slug, "slug", errors, max_len=MAX_SLUG_LEN)
    if slug is not None and not schemas.SLUG_PATTERN.fullmatch(slug):
        errors.append(("slug", "must match lowercase ASCII words separated by hyphens"))
        slug = None
    if slug is None and title is not None:
        slug = derive_slug(title)
    elif slug is None and "slug" not in raw and title is None:
        pass

    category = _as_string(raw.get("category"), "category", errors, max_len=50)
    series = _as_string(raw.get("series"), "series", errors, max_len=MAX_SLUG_LEN)

    raw_tags = raw.get("tags")
    tags: list[str] = []
    if raw_tags is not None:
        if not isinstance(raw_tags, list):
            errors.append(("tags", "must be a list"))
        else:
            for item in raw_tags:
                tag = _as_string(item, "tags", errors, max_len=MAX_TAG_LEN)
                if tag is not None and tag not in tags:
                    tags.append(tag)
            if len(tags) > MAX_TAGS:
                errors.append(("tags", f"must contain at most {MAX_TAGS} entries"))

    if not body.strip():
        errors.append(("content", "body must not be empty"))
    if errors or title is None or slug is None:
        raise ImportValidationError(errors or [("frontmatter", "title and slug are required")])
    return ParsedImport(
        title=title,
        slug=slug,
        content=body,
        category=category,
        tags=tags,
        series=series,
    )


async def resolve_import(db: AsyncSession, parsed: ParsedImport) -> ResolvedImport:
    """Resolve natural keys and reject collisions before any write."""
    if await posts_repo.get_post_by_slug(db, parsed.slug):
        raise ImportConflictError(parsed.slug)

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
    return ResolvedImport(category_id=category_id, series_id=series_id, tags=parsed.tags)
