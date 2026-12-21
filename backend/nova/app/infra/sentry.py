"""Sentry error tracking and performance monitoring for backend."""

from __future__ import annotations

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration


def setup_sentry() -> None:
    """Initialize Sentry with FastAPI and SQLAlchemy integrations.

    Only activates in production when SENTRY_DSN is configured.
    """
    dsn = getattr(__import__("app.core.config", fromlist=["settings"]).settings, "sentry_dsn", None)

    if not dsn:
        return

    sentry_sdk.init(
        dsn=dsn,
        environment="production",
        traces_sample_rate=0.1,
        integrations=[
            # sentry-sdk 3.x removed transaction_style: server spans are always
            # named after the route pattern (e.g. /api/posts/{post_id}).
            FastApiIntegration(),
            SqlalchemyIntegration(),
        ],
        # sentry-sdk 3.x removed send_default_pii; its defaults collect MORE
        # than 2.x's send_default_pii=False did (user identity, HTTP bodies,
        # file paths, more headers/cookies). This is the migration guide's
        # drop-in recipe that restores the old no-PII behavior. Reader emails
        # and comment bodies must never leave the deployment via Sentry.
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "graphql": {"document": False, "variables": False},
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "database_query_data": False,
            "queues": False,
            "http_headers": {
                "request": {
                    "mode": "denylist",
                    "terms": ["forwarded", "-ip", "remote-", "via", "-user"],
                },
            },
            "cookies": {
                "mode": "denylist",
                "terms": ["forwarded", "-ip", "remote-", "via", "-user"],
            },
            "url_query_params": {
                "mode": "denylist",
                "terms": ["forwarded", "-ip", "remote-", "via", "-user"],
            },
        },
    )
