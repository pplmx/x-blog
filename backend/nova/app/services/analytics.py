"""
Analytics/stats service: daily views, trends, following/search/comment stats, and blog + reader export timing helpers.
"""

from __future__ import annotations

from app.repositories._base import (
    utc_now_naive,
)
from app.repositories.analytics import (
    get_admin_blog_stats,
    get_blog_stats,
    get_comment_activity_stats,
    get_content_decay_report,
    get_daily_views_stats,
    get_feedback_stats,
    get_post_views_trend,
)
from app.repositories.follows import (
    get_follow_stats,
)
from app.repositories.search import (
    get_search_stats,
)

__all__ = [
    "get_admin_blog_stats",
    "get_blog_stats",
    "get_comment_activity_stats",
    "get_content_decay_report",
    "get_daily_views_stats",
    "get_feedback_stats",
    "get_follow_stats",
    "get_post_views_trend",
    "get_search_stats",
    "utc_now_naive",
]
