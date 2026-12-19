"""Portable one-post Markdown export (the v2 frontmatter contract).

The contract is intentionally small: stable natural keys and the exact stored
Markdown body. Importing the file will resolve the category by name, tags by
name, and series by slug; no database IDs or private admin fields belong in the
file. JSON-encoded strings are valid YAML scalars, so we can emit safe YAML
without adding a YAML serializer dependency.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from app import models
from app.repositories._base import post_status


def _yaml_scalar(value: str) -> str:
    """A JSON string is a valid YAML double-quoted scalar (and escapes newlines).

    JSON leaves C1 controls (U+007F to U+009F) raw and YAML either rejects them
    (U+007F) or normalizes them (U+0085 NEL); U+2028/U+2029 are YAML line
    breaks. ASCII-escaping everything would split astral characters into
    surrogate escapes that PyYAML does not recombine, so escape only the
    characters YAML cannot carry literally.
    """
    encoded = json.dumps(value, ensure_ascii=False)
    out: list[str] = []
    for ch in encoded:
        code = ord(ch)
        if 0x7F <= code <= 0x9F or code in (0x2028, 0x2029) or 0xD800 <= code <= 0xDFFF:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def _iso_utc(value: datetime) -> str:
    """IANA-safe ISO 8601; SQLite stores UTC-naive datetimes."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def post_markdown_filename(post: models.Post) -> str:
    """Stable download name; never trust a stored slug for header/path safety."""
    safe = re.sub(r"[^a-z0-9._-]+", "-", post.slug.lower()).strip("-.")
    return f"{safe or f'post-{post.id}'}.md"


def page_markdown_filename(page: models.Page) -> str:
    """Stable download name for a static page; never trust the stored slug."""
    safe = re.sub(r"[^a-z0-9._-]+", "-", page.slug.lower()).strip("-.")
    return f"{safe or f'page-{page.id}'}.md"


def render_page_markdown(page: models.Page, *, include_translation_group: bool | None = None) -> str:
    """Frontmatter + the page's Markdown body, byte-for-byte after the delimiter.

    The explicit ``kind: "page"`` field keeps page exports distinct from the
    post import contract (post import rejects unknown frontmatter keys).
    """
    if include_translation_group is None:
        include_translation_group = bool(page.translation_group_key)
    lines = [
        "---",
        f"kind: {_yaml_scalar('page')}",
        f"title: {_yaml_scalar(page.title)}",
        f"slug: {_yaml_scalar(page.slug)}",
        f"status: {_yaml_scalar('published' if page.published else 'draft')}",
        f"language: {_yaml_scalar(page.language)}",
    ]
    if include_translation_group and page.translation_group_key:
        lines.append(f"translation_group: {_yaml_scalar(page.translation_group_key)}")
    lines.append("---")
    return "\n".join(lines) + "\n" + (page.content or "")


def render_post_markdown(post: models.Post, *, include_translation_group: bool | None = None) -> str:
    """Frontmatter + the post's Markdown body, byte-for-byte after the delimiter.

    Field rules:
    - title/slug/status/language always present
    - translation_group only when the post is paired with a translation
    - category by name when assigned
    - tags by name, always present (empty list when none)
    - series by slug when assigned
    - published_at is the stored ``publish_at`` when present (ISO 8601 UTC)
    """
    if include_translation_group is None:
        include_translation_group = bool(post.translation_group_key)
    lines = [
        "---",
        f"title: {_yaml_scalar(post.title)}",
        f"slug: {_yaml_scalar(post.slug)}",
        f"status: {_yaml_scalar(post_status(post))}",
        f"language: {_yaml_scalar(post.language)}",
    ]
    if include_translation_group and post.translation_group_key:
        lines.append(f"translation_group: {_yaml_scalar(post.translation_group_key)}")
    if post.category:
        lines.append(f"category: {_yaml_scalar(post.category.name)}")
    tags = sorted(tag.name for tag in post.tags)
    lines.append(f"tags: [{', '.join(_yaml_scalar(tag) for tag in tags)}]")
    if post.series:
        lines.append(f"series: {_yaml_scalar(post.series.slug)}")
    if post.publish_at:
        lines.append(f"published_at: {_yaml_scalar(_iso_utc(post.publish_at))}")
    lines.append("---")
    return "\n".join(lines) + "\n" + post.content
