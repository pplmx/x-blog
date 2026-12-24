from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ContentLanguage = Literal["zh", "en"]
SUPPORTED_CONTENT_LANGUAGES: tuple[ContentLanguage, ...] = ("zh", "en")

# Export .env values into os.environ too so direct os.getenv readers agree
# with pydantic-settings (override=False keeps real process env/tests intact).
load_dotenv(Path.cwd() / ".env")


def is_development() -> bool:
    """True when APP_ENV is explicitly set to a development value.

    Defaults to production semantics: unset APP_ENV is treated as production so
    that missing secrets fail closed instead of running with insecure defaults.
    """
    return os.getenv("APP_ENV", "production").lower() in ("development", "dev")


def is_dev_default_site_url(url: str) -> bool:
    """True when ``url`` is still the anonymous localhost development default.

    Feed items, sitemap <loc>s and email links are all built from
    settings.site_url (routers/rss.py, emailer.py) — a production deployment
    that forgets SITE_URL silently publishes ``http://localhost:3000`` as every
    absolute link, the same root-cause class as the frontend og:url build-time
    bake. main.py warns loudly at startup when a non-development run
    has a loopback origin.
    """
    host = url.split("://", 1)[-1] if "://" in url else url
    host = host.partition(":")[0]
    return host in ("localhost", "127.0.0.1")


class Settings(BaseSettings):
    database_url: str = "sqlite:///./aurora.db"
    pool_size: int = 10
    pool_overflow: int = 20
    site_url: str = "http://localhost:3000"
    site_title: str = "X-Blog"
    site_description: str = "A modern blog built with FastAPI and Nuxt"
    # WebAuthn relying-party settings. Unset values derive from SITE_URL and
    # SITE_TITLE; set WEBAUTHN_ORIGIN explicitly when the browser origin differs
    # from SITE_URL (for example the local :34567 dev frontend).
    webauthn_rp_id: str | None = None
    webauthn_rp_name: str | None = None
    webauthn_origin: str | None = None
    # Language tag for site-wide discussion comment feeds (RSS <language> +
    # Atom xml:lang). zh-CN preserves the long-standing default; an
    # English-configured site can set SITE_LANGUAGE. Post feeds instead declare
    # the post content language when scoped with ?lang=zh|en.
    site_language: str = "zh-CN"
    # Content language assigned to new/imported posts that do not specify one
    # (and backfilled onto pre-language posts by the migration).
    default_post_language: ContentLanguage = "zh"
    # Env fallback for the verified-reader comment auto-approval tier; a
    # persisted site setting wins at runtime (admin settings endpoint).
    auto_approve_reader_comments: bool = False
    # Nickname shown on comments posted through the admin author-reply action.
    author_reply_nickname: str = "X-Blog"
    # Server-generated notification/inbox/push copy; operators can localize
    # through env. Templates use {post_title}, {commenter}, {nickname}, {excerpt}.
    post_notification_title: str = "新文章发布"
    post_notification_body: str = "《{post_title}》"
    moderation_notification_title: str = "新评论待审核"
    moderation_notification_body: str = "《{post_title}》有新的待审评论：{nickname}：{excerpt}"
    reply_notification_title: str = "有人回复了你的评论"
    reply_notification_body: str = "《{post_title}》有新回复"
    thread_notification_title: str = "你订阅的讨论有新评论"
    thread_notification_body: str = "《{post_title}》有新评论"
    mention_notification_title: str = "有人在评论中提到了你"
    mention_notification_body: str = "{commenter} 在《{post_title}》中提到了你"
    sentry_dsn: str | None = None
    # When set, /metrics serves Procrastinate queue gauges to a scraper that
    # presents "Authorization: Bearer <token>". Unset keeps the endpoint off.
    metrics_token: str | None = None
    # Conservative CJK search routing: only single, pure-CJK terms with at
    # most this many candidate posts use the bigram sidecar. Unindexed posts
    # are always candidates, and the exact ILIKE verifier remains in place.
    search_router_enabled: bool = True
    search_router_candidate_limit: int = 40_000
    # Default-off experimental Webmention receiver (POST /api/webmentions).
    # Keep disabled until the operator opts in and exposes the endpoint.
    webmention_enabled: bool = False
    # Default-off outbound Webmention sender (explicit admin trigger only).
    webmention_outbox_enabled: bool = False
    # Default-off AI translation draft generation through a remote
    # OpenAI-compatible chat-completions API. No self-hosted model runtime.
    ai_translation_enabled: bool = False
    # Default-off AI excerpt suggestion; shares the provider connection
    # settings above.
    ai_summary_enabled: bool = False
    # Default-off AI editorial review suggestions; shares the provider
    # connection settings above.
    ai_review_enabled: bool = False
    # Optional global UTC-day cap shared across all AI endpoints; 0 disables.
    ai_daily_request_limit: int = 0
    # Default-off public post update summaries (GET /api/posts/{slug}/updates).
    # Disabled leaves every existing public response unchanged.
    post_updates_enabled: bool = False
    # Default-off experiment: walletless Ed25519-signed publication manifests.
    publication_manifest_enabled: bool = False
    # Base64url (no padding) raw 32-byte Ed25519 private key. Server-side only.
    publication_manifest_private_key: str | None = None
    ai_translation_api_url: str = "https://api.openai.com/v1"
    # Provider request/response shape: OpenAI-compatible chat completions,
    # OpenAI Responses API, or Anthropic Messages API.
    ai_translation_api_format: Literal["chat-completions", "responses", "anthropic-messages"] = "chat-completions"
    ai_translation_api_key: str | None = None
    # Explicit opt-in for a trusted LAN/loopback HTTP model endpoint; off by
    # default so API keys are not sent over cleartext without operator intent.
    ai_translation_allow_insecure_http: bool = False
    ai_translation_model: str = ""
    ai_translation_timeout_seconds: float = 60.0
    ai_translation_max_input_chars: int = 30_000
    ai_translation_max_output_tokens: int = 8192
    # Bound a public search request; broad 2-char terms can otherwise occupy a
    # worker for seconds while the client has already disconnected.
    search_timeout_seconds: float = 8.0
    # Fire-on-read fallback for deployments without a worker. A public read
    # must never fan out an unbounded backlog; the Procrastinate periodic
    # sweep uses limit=None and drains the full set every minute.
    scheduled_post_read_fanout_limit: int = 5
    # extra="ignore": BaseSettings otherwise defaults to
    # extra="forbid", so ANY undeclared key in .env (SMTP_HOST, APP_ENV,
    # JWT_SECRET_KEY, SITE_URL, ...) made Settings() itself raise at import —
    # a developer copying .env.example would find the backend refusing to
    # start. With ignore, undeclared keys pass through untouched; they are
    # still visible to the direct readers via load_dotenv() above (emailer
    # SMTP/SITE_LANGUAGE, auth JWT, is_development APP_ENV).
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("default_post_language", mode="before")
    @classmethod
    def normalize_default_post_language(cls, value: object) -> str:
        normalized = str(value).strip().lower()
        if normalized not in SUPPORTED_CONTENT_LANGUAGES:
            raise ValueError("DEFAULT_POST_LANGUAGE must be one of: zh, en")
        return normalized


settings = Settings()

DEFAULT_DIGEST_TIMEZONE = "Asia/Shanghai"


def digest_timezone_name() -> str:
    """Configured digest/archive timezone (env override, trimmed, validated)."""
    raw = (os.getenv("WEEKLY_DIGEST_TIMEZONE") or "").strip()
    candidate = raw or DEFAULT_DIGEST_TIMEZONE
    try:
        ZoneInfo(candidate)
    except ZoneInfoNotFoundError, ValueError:
        return DEFAULT_DIGEST_TIMEZONE
    return candidate


def digest_timezone() -> ZoneInfo:
    """ZoneInfo for periodic jobs; invalid env values fall back to the default."""
    return ZoneInfo(digest_timezone_name())


def configured_site_language() -> str:
    """Effective SITE_LANGUAGE (env override else Settings, default zh-CN)."""
    env = os.getenv("SITE_LANGUAGE", "").strip()
    return (env or settings.site_language or "zh-CN").strip() or "zh-CN"


def site_is_english() -> bool:
    """True when site-wide generated copy should be English."""
    return configured_site_language().lower().startswith("en")


def libpq_url(url: str | None = None) -> str:
    """Normalize SQLAlchemy PostgreSQL URLs to the plain libpq form."""
    raw = settings.database_url if url is None else url
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg2://", "postgresql+psycopg://"):
        if raw.startswith(prefix):
            return "postgresql://" + raw.split("://", 1)[1]
    return raw


def async_database_url(url: str | None = None) -> str:
    """Map a configured URL to the SQLAlchemy async driver URL."""
    raw = settings.database_url if url is None else url
    if raw.startswith("sqlite://"):
        return raw.replace("sqlite://", "sqlite+aiosqlite://", 1)
    for prefix in ("postgresql+psycopg2://", "postgresql://"):
        if raw.startswith(prefix):
            return "postgresql+asyncpg://" + raw.split("://", 1)[1]
    return raw


def default_content_language() -> ContentLanguage:
    """The configured default content language for new/imported posts."""
    return settings.default_post_language
