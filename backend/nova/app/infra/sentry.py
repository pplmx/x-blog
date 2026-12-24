"""Sentry error tracking and performance monitoring for backend."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.types import Event, Hint, SpanJSON

from app.middleware.logging import redact_sensitive_path

_URL_KEYS = frozenset({"url", "url.full", "url.path"})
_QUERY_KEYS = frozenset({"http.query", "url.query", "query_string"})


def _scrub_sentry_url(value: str) -> str:
    """Redact preview bearer tokens from a path and drop any query string."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return redact_sensitive_path(value.split("?", 1)[0].split("#", 1)[0])
    path = redact_sensitive_path(parts.path)
    if parts.scheme or parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    return path


def _scrub_node(node: Any) -> None:
    if isinstance(node, dict):
        for key in list(node):
            item = node[key]
            if isinstance(key, str) and key in _QUERY_KEYS:
                del node[key]
                continue
            if isinstance(key, str) and key in _URL_KEYS and isinstance(item, str):
                node[key] = _scrub_sentry_url(item)
                continue
            if isinstance(item, str):
                redacted = redact_sensitive_path(item)
                if redacted != item:
                    node[key] = redacted
                continue
            _scrub_node(item)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            if isinstance(item, str):
                redacted = redact_sensitive_path(item)
                if redacted != item:
                    node[index] = redacted
            else:
                _scrub_node(item)


def scrub_sentry_event(event: Event, _hint: Hint) -> Event | None:
    """Defense-in-depth scrubber for error/transaction events."""
    _scrub_node(event)
    return event


def scrub_sentry_span(span: SpanJSON, _hint: Hint) -> SpanJSON | None:
    """Defense-in-depth scrubber for span attributes (url.path/url.full/http.query)."""
    _scrub_node(span)
    return span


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
        # Preview routes carry a bearer-like token as a path segment and public
        # search/admin queries can contain reader emails or comment text. The
        # SDK's data collection has no path redactor, so scrub both event and
        # streamed-span payloads (including URL attributes) before dispatch.
        before_send=scrub_sentry_event,
        before_send_span=scrub_sentry_span,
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
            # Never forward query parameter values (search/admin filters can
            # carry PII); the before_send/span scrubbers additionally strip any
            # query string and redact preview tokens from URL paths.
            "url_query_params": {"mode": "off"},
        },
    )
