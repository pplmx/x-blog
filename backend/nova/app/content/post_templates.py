"""Shared bounds and validation helpers for reusable post templates.

Templates are editorial scaffolding only: they hold a Markdown body plus
optional title/slug/taxonomy defaults and never carry a published state.
Keeping the bounds here lets the ORM/schema, backup restore, and admin API
agree on the exact limits.
"""

from __future__ import annotations

from typing import Literal

MAX_TEMPLATE_NAME_LEN = 100
MAX_TEMPLATE_DESCRIPTION_LEN = 500
MAX_TEMPLATE_TITLE_LEN = 200
MAX_TEMPLATE_SLUG_LEN = 200
MAX_TEMPLATE_BODY_LEN = 100_000
MAX_TEMPLATE_TAGS = 50
MAX_TEMPLATE_TAG_LEN = 50

# Fields a template can apply to a post. ``body`` maps to Post.content and the
# taxonomy names resolve to the post's category_id/tag_ids/series_id.
TemplateApplyField = Literal["title", "slug", "body", "category", "tags", "series"]

TEMPLATE_APPLY_FIELDS: tuple[TemplateApplyField, ...] = (
    "title",
    "slug",
    "body",
    "category",
    "tags",
    "series",
)


def validate_markdown_body(value: str) -> str:
    """Validate the template's Markdown body within the shared bounds.

    The body must carry real content (not only whitespace), stay inside the
    size bound, and contain no NUL or other C0 control characters besides the
    usual Markdown whitespace (tab/newline/carriage return).
    """
    if not value.strip():
        raise ValueError("body must not be empty")
    if len(value) > MAX_TEMPLATE_BODY_LEN:
        raise ValueError(f"body must be at most {MAX_TEMPLATE_BODY_LEN} characters")
    for ch in value:
        code = ord(ch)
        if (code < 32 and ch not in "\n\r\t") or code == 127:
            raise ValueError("body contains invalid control characters")
    return value
