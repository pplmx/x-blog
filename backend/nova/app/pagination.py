"""Shared pagination math and response-meta construction.

Every paginated endpoint exposes the same ``total/page/limit/total_pages``
envelope, with empty result sets reporting ``total_pages == 0`` (API contract).
Keeping the math here stops per-route copies from drifting, especially around
zero-total and defensive zero-limit cases.
"""

from __future__ import annotations


def page_count(total: int, limit: int) -> int:
    """Number of pages for ``total`` rows at ``limit`` per page (0 when empty)."""
    if total <= 0 or limit <= 0:
        return 0
    return (total + limit - 1) // limit


def pagination_dict(total: int, page: int, limit: int) -> dict[str, int]:
    """Canonical pagination envelope fields."""
    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": page_count(total, limit),
    }
