from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape as _sax_escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.core.conditional import PUBLIC_CACHE_CONTROL, conditional_response
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.core.dates import inclusive_end_of_day, parse_bound
from app.infra import shared_cache
from app.media.audio_validation import audio_enclosure_metadata
from app.schemas import IdInt, NonNulStr
from app.services import reader as reader_service
from app.services import rss as rss_service
from app.services import search as search_service
from app.services import websub as websub_service
from app.services.content_html import render_content_html

# RSS router with /rss prefix
rss_router = APIRouter(prefix="", tags=["rss"])

# SEO router at root
seo_router = APIRouter(tags=["seo"])


# XML 1.0 forbids most C0 controls, lone surrogates and the two non-characters
# U+FFFE/U+FFFF. A post/comment containing one made the entire feed
# unparseable, so replace them before escaping or wrapping in CDATA.
_XML_INVALID = {
    **dict.fromkeys(range(0x00, 0x09), "\ufffd"),
    0x0B: "\ufffd",
    0x0C: "\ufffd",
    **dict.fromkeys(range(0x0E, 0x20), "\ufffd"),
    **dict.fromkeys(range(0xD800, 0xE000), "\ufffd"),
    0xFFFE: "\ufffd",
    0xFFFF: "\ufffd",
}


def _xml_text(value: str) -> str:
    """Replace characters XML 1.0 cannot carry with U+FFFD."""
    return value.translate(_XML_INVALID)


def escape(value: str, entities: dict[str, str] | None = None) -> str:
    """The saxutils escaper, after removing XML-invalid characters.

    All feed/sitemap text and attribute values route through this name, so a
    control character in a title, slug or URL cannot make the document
    unparseable.
    """
    return _sax_escape(_xml_text(value), entities or {})


def _cdata(value: str) -> str:
    """Wrap a value in a CDATA section, safely splitting any embedded ']]>'."""
    text = _xml_text(value)
    return f"<![CDATA[{text.replace(']]>', ']]]]><![CDATA[>')}]]>"


def _feed_response(body: str, media_type: str, request: Request) -> Response:
    """Build a Response with an ETag, honoring If-None-Match (304).

    Bloated feeds (RSS/Atom/sitemap) are re-polled by readers, crawlers and
    checkers; a strong ETag lets them cheaply fetch a 304 Not Modified and
    skip re-downloading a body that hasn't changed. Delegates to
    the shared conditional helper so feeds also carry Cache-Control
    and the 304 revalidates the stored copy's freshness window.
    """
    return conditional_response(body, media_type, request, PUBLIC_CACHE_CONTROL)


def _feed_site_meta() -> tuple[str, str, str]:
    """Return configured (site_url, site_title, site_description) with defaults."""
    return (
        getattr(settings, "site_url", "http://localhost:3000"),
        getattr(settings, "site_title", "X-Blog"),
        getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt"),
    )


async def _serve_cached_feed(
    cache_key: tuple[object, ...],
    media_type: str,
    request: Request,
    build: Callable[[], Awaitable[str]],
) -> Response:
    """Serve a rendered feed from the shared feeds cache, building on miss."""
    cached = await shared_cache.get("feeds", cache_key)
    if cached is not None:
        return _feed_response(cached, media_type, request)
    cache_version = await shared_cache.version("feeds")
    body = await build()
    await shared_cache.set_value("feeds", cache_key, body, expected_version=cache_version)
    return _feed_response(body, media_type, request)


async def _resolve_feed_scope(
    db: AsyncSession, category_id: int | None, tag_id: int | None
) -> tuple[models.Category | None, models.Tag | None]:
    """Resolve the optional category/tag scope of a feed request.

    A subscription is scoped to at most one dimension — a category or a tag —
    so the channel title stays unambiguous; passing both is rejected. An
    unknown scope id is a 404 rather than a silent fallback to the global
    feed: scoped feed links are emitted by the category/tag browse pages, so a
    bad id is a real error, not a reader preference.
    """
    if category_id is not None and tag_id is not None:
        raise HTTPException(status_code=400, detail="Provide at most one of category_id and tag_id")
    if category_id is not None:
        category = await rss_service.get_category(db, category_id)
        if category is None:
            raise HTTPException(status_code=404, detail="Category not found")
        return category, None
    if tag_id is not None:
        tag = await rss_service.get_tag(db, tag_id)
        if tag is None:
            raise HTTPException(status_code=404, detail="Tag not found")
        return None, tag
    return None, None


def _scoped_feed_meta(
    site_title: str,
    site_description: str,
    category: models.Category | None,
    tag: models.Tag | None,
) -> tuple[str, str]:
    """Feed title/description that identify the optional topic scope."""
    if category is not None:
        return f"{category.name} — {site_title}", f"{site_description} · category: {category.name}"
    if tag is not None:
        return f"#{tag.name} — {site_title}", f"{site_description} · tag: {tag.name}"
    return site_title, site_description


def _feed_self_url(
    site_url: str,
    kind: str,
    category_id: int | None,
    tag_id: int | None,
    language: str | None = None,
) -> str:
    """The rel=self URL of a (possibly scoped) feed, mirroring its query params."""
    path = {"rss": "/rss/feed.xml", "atom": "/rss/atom.xml", "json": "/rss/feed.json"}[kind]
    params = []
    if category_id is not None:
        params.append(f"category_id={category_id}")
    if tag_id is not None:
        params.append(f"tag_id={tag_id}")
    if language is not None:
        params.append(f"lang={language}")
    suffix = f"?{'&'.join(params)}" if params else ""
    return f"{site_url}{path}{suffix}"


def _language_query(url: str, language: str | None) -> str:
    """Append the language filter to a path-form scoped feed URL."""
    return f"{url}?lang={language}" if language is not None else url


def _scoped_feed_media_type(kind: str) -> str:
    return "application/rss+xml" if kind == "rss" else "application/feed+json"


def _render_post_feed(
    kind: str,
    posts: list,
    site_url: str,
    title: str,
    description: str,
    *,
    full_content: bool,
    self_url: str,
    language: str | None,
) -> str:
    """Render one scoped post feed in either RSS 2.0 or JSON Feed 1.1 form."""
    if kind == "json":
        return generate_json_feed(
            posts,
            site_url,
            title,
            description,
            full_content=full_content,
            self_url=self_url,
            language=language,
        )
    return generate_rss_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full_content,
        self_url=self_url,
        language=language,
    )


def _feed_content_html(content: str, site_url: str | None = None) -> str:
    """Render a post's Markdown to sanitized HTML for full-content feeds."""
    return render_content_html(content, site_url)


def _post_audio_enclosure(post: object, site_url: str) -> tuple[str, str, int] | None:
    """Resolve (absolute URL, MIME type, byte length) for a post audio attachment."""
    audio_url = getattr(post, "audio_url", None)
    if not audio_url:
        return None
    if audio_url.startswith(("http://", "https://")):
        absolute = audio_url
    else:
        absolute = f"{site_url}{audio_url if audio_url.startswith('/') else f'/{audio_url}'}"
    mime_type, size_bytes = audio_enclosure_metadata(audio_url)
    return absolute, mime_type, size_bytes


def generate_rss_feed(
    posts: list,
    site_url: str,
    title: str,
    description: str,
    full_content: bool = False,
    self_url: str | None = None,
    language: str | None = None,
) -> str:
    """Generate RSS 2.0 feed.

    Args:
        posts: List of posts to include
        site_url: Base URL of the site
        title: Feed title
        description: Feed description
        full_content: If True, include full post content. If False, use excerpt.
        self_url: The feed's own URL for atom:link rel=self; defaults to the
            global feed URL. Scoped feeds pass their scoped URL so feed readers
            validate the subscription.
        language: RSS <language> tag for a single-language feed; None (the
            default, used by mixed-language feeds) omits the declaration.
    """
    items = []
    for post in posts:
        # Feed dates must report when readers actually got the post: a
        # scheduled post's item keyed to its draft created_at would push the
        # entry down readers' "new" ordering and mis-date it.
        pub_date = rss_service.effective_publish_ts(post).strftime("%a, %d %b %Y %H:%M:%S GMT")
        link = f"{site_url}/posts/{post.slug}"
        audio = _post_audio_enclosure(post, site_url)
        audio_tag = (
            f'\n        <enclosure url="{escape(audio[0])}" length="{audio[2]}" type="{escape(audio[1])}"/>'
            if audio
            else ""
        )

        if full_content:
            # Full content RSS — render markdown to sanitized HTML so feed
            # readers show the article, not literal markdown syntax.
            content = f"<content:encoded>{_cdata(_feed_content_html(post.content, site_url))}</content:encoded>"
            items.append(f"""<item>
        <title>{_cdata(post.title)}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(post.excerpt or "")}</description>
        {content}{audio_tag}
    </item>""")
        else:
            # Excerpt RSS (default)
            items.append(f"""<item>
        <title>{_cdata(post.title)}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(post.excerpt or post.content[:200])}</description>{audio_tag}
    </item>""")

    rss_self = self_url or f"{site_url}/rss/feed.xml"
    language_tag = f"\n    <language>{escape(language)}</language>" if language else ""
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
    <title>{escape(title)}</title>
    <link>{escape(site_url)}</link>
    <description>{escape(description)}</description>{language_tag}
    <lastBuildDate>{datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")}</lastBuildDate>
    <atom:link href="{escape(rss_self)}" rel="self" type="application/rss+xml"/>
    {"".join(items)}
</channel>
</rss>"""
    return rss


def _json_feed_timestamp(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_json_feed(
    posts: list,
    site_url: str,
    title: str,
    description: str,
    full_content: bool = True,
    self_url: str | None = None,
    language: str | None = None,
) -> str:
    """Generate a JSON Feed 1.1 document for the published posts."""
    items = []
    for post in posts:
        link = f"{site_url}/posts/{post.slug}"
        excerpt = _xml_text(post.excerpt or post.content[:200])
        published = _json_feed_timestamp(rss_service.effective_publish_ts(post))
        modified = _json_feed_timestamp(post.updated_at or rss_service.utc_now_naive())
        item: dict[str, object] = {
            "id": link,
            "url": link,
            "title": _xml_text(post.title),
            "date_published": published,
            "date_modified": modified,
        }
        if full_content:
            item["summary"] = excerpt
            item["content_html"] = _xml_text(_feed_content_html(post.content, site_url))
        else:
            item["content_text"] = excerpt
        audio = _post_audio_enclosure(post, site_url)
        if audio:
            attachment: dict[str, object] = {
                "url": audio[0],
                "mime_type": audio[1],
                "size_in_bytes": audio[2],
            }
            duration = getattr(post, "audio_duration_seconds", None)
            if duration:
                attachment["duration_in_seconds"] = duration
            item["attachments"] = [attachment]
        items.append(item)
    feed: dict[str, object] = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": _xml_text(title),
        "home_page_url": site_url,
        "feed_url": self_url or f"{site_url}/rss/feed.json",
        "description": _xml_text(description),
        "items": items,
    }
    if language:
        feed["language"] = language
    return _xml_text(json.dumps(feed, ensure_ascii=False, indent=2))


def _format_itunes_duration(seconds: int | None) -> str:
    if not seconds or seconds <= 0:
        return ""
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def generate_podcast_rss_feed(
    posts: list,
    site_url: str,
    title: str,
    description: str,
    self_url: str,
    language: str | None = None,
) -> str:
    """Generate a Podcast RSS 2.0 feed for published posts with audio."""
    items = []
    for post in posts:
        if not getattr(post, "audio_url", None):
            continue
        pub_date = rss_service.effective_publish_ts(post).strftime("%a, %d %b %Y %H:%M:%S GMT")
        link = f"{site_url}/posts/{post.slug}"
        audio = _post_audio_enclosure(post, site_url)
        if audio is None:
            continue
        enclosure_url, mime_type, size_bytes = audio
        duration = _format_itunes_duration(getattr(post, "audio_duration_seconds", None))
        duration_tag = f"\n        <itunes:duration>{escape(duration)}</itunes:duration>" if duration else ""
        items.append(f"""<item>
        <title>{_cdata(post.title)}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(post.excerpt or post.content[:200])}</description>
        <enclosure url="{escape(enclosure_url)}" length="{size_bytes}" type="{escape(mime_type)}"/>{duration_tag}
    </item>""")
    language_tag = f"\n    <language>{escape(language)}</language>" if language else ""
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel>
    <title>{escape(title)}</title>
    <link>{escape(site_url)}</link>
    <description>{escape(description)}</description>{language_tag}
    <lastBuildDate>{datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")}</lastBuildDate>
    <atom:link href="{escape(self_url)}" rel="self" type="application/rss+xml"/>
    <itunes:author>{escape(title)}</itunes:author>
    <itunes:explicit>false</itunes:explicit>
    {"".join(items)}
</channel>
</rss>"""
    return rss


def _comment_permalink(site_url: str, comment: models.Comment) -> str:
    """Deep link for a comment feed item — ON the comment (#comment-{id}),
    matching the /discussion page and not just the post headline."""
    slug = comment.post.slug if comment.post else ""
    return f"{site_url}/posts/{slug}#comment-{comment.id}"


def _comment_display_name(comment: models.Comment) -> str:
    """The commenter label for a feed item: the verified display name when the
    comment is reader-attributed, else the stored nickname (same fallback as
    the discussion page).

    A verified reader without a display_name gets a generic non-PII label so
    RSS can never publish an email stored in the nickname column.
    """
    if comment.reader is not None:
        return comment.reader.display_name or "reader"
    return comment.nickname or "commenter"


def generate_comments_rss_feed(
    comments: list,
    site_url: str,
    title: str,
    description: str,
    self_url: str,
    language: str = "zh-CN",
    home_url: str | None = None,
) -> str:
    """Generate an RSS 2.0 feed of the latest approved comments. One item per
    comment: the post title as the entry title, the
    comment content as the description, and a perma link ON the comment."""
    items = []
    for c in comments:
        pub_date = c.created_at.strftime("%a, %d %b %Y %H:%M:%S GMT") if c.created_at else ""
        link = _comment_permalink(site_url, c)
        post_title = c.post.title if c.post else "Comment"
        who = _comment_display_name(c)
        items.append(f"""<item>
        <title>{_cdata(f"{who} · {post_title}")}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(c.content or "")}</description>
    </item>""")
    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
    <title>{escape(title)}</title>
    <link>{escape(home_url or site_url)}</link>
    <description>{escape(description)}</description>
    <language>{escape(language)}</language>
    <lastBuildDate>{datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")}</lastBuildDate>
    <atom:link href="{escape(self_url)}" rel="self" type="application/rss+xml"/>
    {"".join(items)}
</channel>
</rss>"""
    return rss


def generate_comments_atom_feed(
    comments: list,
    site_url: str,
    title: str,
    description: str,
    self_url: str,
    language: str = "zh-CN",
    home_url: str | None = None,
) -> str:
    """Atom feed variant of the discussion feed."""
    items = []
    for c in comments:
        updated = (c.created_at or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
        link = _comment_permalink(site_url, c)
        post_title = c.post.title if c.post else "Comment"
        who = _comment_display_name(c)
        items.append(f"""<entry>
        <title>{escape(f"{who} · {post_title}")}</title>
        <link href="{escape(link)}"/>
        <id>{escape(link)}</id>
        <updated>{updated}</updated>
        <published>{updated}</published>
        <summary>{_cdata(c.content or "")}</summary>
        <content type="html">{_cdata(c.content or "")}</content>
    </entry>""")
    atom = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="{escape(language)}">
    <title>{escape(title)}</title>
    <link href="{escape(home_url or site_url)}"/>
    <link href="{escape(self_url)}" rel="self"/>
    <id>{escape(self_url)}</id>
    <subtitle>{escape(description)}</subtitle>
    <updated>{datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}</updated>
    {"".join(items)}
</feed>"""
    return atom


def generate_comments_json_feed(
    comments: list,
    site_url: str,
    title: str,
    description: str,
    self_url: str,
    language: str = "zh-CN",
    home_url: str | None = None,
) -> str:
    """Generate a JSON Feed 1.1 document of the latest approved comments."""
    items = []
    for c in comments:
        link = _comment_permalink(site_url, c)
        post_title = c.post.title if c.post else "Comment"
        who = _comment_display_name(c)
        created = _json_feed_timestamp(c.created_at or datetime.now(UTC))
        items.append(
            {
                "id": link,
                "url": link,
                "title": _xml_text(f"{who} · {post_title}"),
                "content_text": _xml_text(c.content or ""),
                "date_published": created,
                "date_modified": created,
            }
        )
    feed: dict[str, object] = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": _xml_text(title),
        "home_page_url": _xml_text(home_url or site_url),
        "feed_url": self_url,
        "description": _xml_text(description),
        "language": language,
        "items": items,
    }
    return _xml_text(json.dumps(feed, ensure_ascii=False, indent=2))


@rss_router.get("/comments.json")
async def get_comments_json_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """JSON Feed 1.1 variant of the site-wide approved discussion stream."""
    key = ("json-comments",)

    async def build() -> str:
        comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
        site_url, site_title, site_description = _feed_site_meta()
        self_url = f"{site_url}/rss/comments.json"
        return generate_comments_json_feed(
            comments,
            site_url,
            f"{site_title} · Discussion",
            f"{site_description} · latest approved comments",
            self_url,
            language=settings.site_language,
        )

    return await _serve_cached_feed(key, "application/feed+json", request, build)


@rss_router.get("/comments.xml")
async def get_comments_rss_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """RSS 2.0 feed of the latest approved comments site-wide.

    The conversation is findable (comment search), browsable
    (/discussion) — this makes it SUBSCRIBABLE: a reader who wants the
    discussion as a stream in their feed reader gets the newest approved
    comments with the same public-visibility gate (pending/rejected and
    draft/scheduled-post comments never appear; content never carries email/ip).
    Cached under a scoped key like the post feeds.
    """
    key = ("rss-comments",)

    async def build() -> str:
        comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
        site_url, site_title, site_description = _feed_site_meta()
        self_url = f"{site_url}/rss/comments.xml"
        return generate_comments_rss_feed(
            comments,
            site_url,
            f"{site_title} · Discussion",
            f"{site_description} · latest approved comments",
            self_url,
            language=settings.site_language,
        )

    return await _serve_cached_feed(key, "application/rss+xml", request, build)


@rss_router.get("/comments.atom.xml")
async def get_comments_atom_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Atom feed variant of the discussion feed."""
    key = ("atom-comments",)

    async def build() -> str:
        comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
        site_url, site_title, site_description = _feed_site_meta()
        self_url = f"{site_url}/rss/comments.atom.xml"
        return generate_comments_atom_feed(
            comments,
            site_url,
            f"{site_title} · Discussion",
            f"{site_description} · latest approved comments",
            self_url,
            language=settings.site_language,
        )

    return await _serve_cached_feed(key, "application/atom+xml", request, build)


async def _serve_post_comment_feed(
    kind: str,
    slug: str,
    request: Request,
    db: AsyncSession,
) -> Response:
    """RSS/Atom/JSON feed scoped to one public post's approved discussion."""
    post, redirect_target = await rss_service.resolve_public_post_slug(db, slug)
    suffix = {"rss": "comments.xml", "atom": "comments.atom.xml", "json": "comments.json"}[kind]
    if post is None:
        if redirect_target:
            return RedirectResponse(
                url=f"/rss/posts/{quote(redirect_target)}/{suffix}",
                status_code=301,
            )
        raise HTTPException(status_code=404, detail="Post not found")
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = (f"rss-post-comments-{kind}", post.id)

    async def build() -> str:
        comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20, post_id=post.id)
        site_url, site_title, site_description = _feed_site_meta()
        post_url = f"{site_url}/posts/{post.slug}"
        self_url = f"{site_url}/rss/posts/{quote(post.slug)}/{suffix}"
        title = f"{post.title} — {site_title}"
        description = f"{site_description} · latest approved comments on {post.title}"
        generator = {
            "rss": generate_comments_rss_feed,
            "atom": generate_comments_atom_feed,
            "json": generate_comments_json_feed,
        }[kind]
        return generator(
            comments,
            site_url,
            title,
            description,
            self_url,
            language=settings.site_language,
            home_url=post_url,
        )

    return await _serve_cached_feed(
        key,
        {
            "rss": "application/rss+xml",
            "atom": "application/atom+xml",
            "json": "application/feed+json",
        }[kind],
        request,
        build,
    )


@rss_router.get("/posts/{slug}/comments.xml")
async def get_post_comments_rss_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """RSS 2.0 feed of the approved comments on one public post."""
    return await _serve_post_comment_feed("rss", slug, request, db)


@rss_router.get("/posts/{slug}/comments.json")
async def get_post_comments_json_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """JSON Feed 1.1 feed of the approved comments on one public post."""
    return await _serve_post_comment_feed("json", slug, request, db)


@rss_router.get("/posts/{slug}/comments.atom.xml")
async def get_post_comments_atom_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Atom feed of the approved comments on one public post."""
    return await _serve_post_comment_feed("atom", slug, request, db)


SEARCH_FEED_MAX_QUERY_LENGTH = 200
SEARCH_FEED_MAX_TERMS = 10
SEARCH_FEED_SORTS = ("relevance", "newest", "oldest", "views")


async def _search_feed_params(
    q: Annotated[
        NonNulStr,
        Query(min_length=1, max_length=SEARCH_FEED_MAX_QUERY_LENGTH, description="search query"),
    ],
    category: Annotated[NonNulStr | None, Query(max_length=50, description="narrow to a category by name")] = None,
    tag: Annotated[NonNulStr | None, Query(max_length=50, description="narrow to a tag by name")] = None,
    series: Annotated[NonNulStr | None, Query(max_length=200, description="narrow to a series by slug")] = None,
    author_id: Annotated[IdInt | None, Query(description="narrow to an author id")] = None,
    date_from: Annotated[
        str | None,
        Query(
            max_length=40,
            description="effective publish time >= (ISO date or datetime)",
        ),
    ] = None,
    date_to: Annotated[
        str | None,
        Query(
            max_length=40,
            description="effective publish time <= (ISO date or datetime; bare date includes the whole day)",
        ),
    ] = None,
    sort: Annotated[str, Query(description="relevance | newest | oldest | views")] = "relevance",
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
    full: bool = True,
) -> dict[str, Any]:
    """Validate and normalize the shared query params for search feeds."""
    q_clean = q.strip()
    if not q_clean:
        raise HTTPException(status_code=422, detail="q must be a non-blank search term")
    if len(q_clean.split()) > SEARCH_FEED_MAX_TERMS:
        raise HTTPException(
            status_code=422,
            detail=f"q must contain at most {SEARCH_FEED_MAX_TERMS} terms",
        )
    if len(q_clean) == 1 and search_service._has_cjk(q_clean):
        raise HTTPException(status_code=422, detail="CJK search needs at least two characters")
    if sort not in SEARCH_FEED_SORTS:
        raise HTTPException(status_code=422, detail=f"sort must be one of {list(SEARCH_FEED_SORTS)}")
    return {
        "q": q_clean,
        "category": category,
        "tag": tag,
        "series": series,
        "author_id": author_id,
        "date_from": parse_bound(date_from),
        "date_to": parse_bound(inclusive_end_of_day(date_to) if date_to else None),
        "date_from_raw": date_from,
        "date_to_raw": date_to,
        "sort": sort,
        "language": language,
        "full": full,
    }


def _search_feed_self_url(site_url: str, kind: str, params: dict[str, Any]) -> str:
    """Mirror every active search filter in the feed's rel=self URL."""
    query: list[tuple[str, str]] = [("q", str(params["q"]))]
    for key in ("category", "tag", "series", "language"):
        value = params.get(key)
        if value:
            query.append((key, str(value)))
    if params.get("author_id") is not None:
        query.append(("author_id", str(params["author_id"])))
    for raw_key, query_key in (("date_from_raw", "date_from"), ("date_to_raw", "date_to")):
        value = params.get(raw_key)
        if value:
            query.append((query_key, str(value)))
    if params.get("sort") and params["sort"] != "relevance":
        query.append(("sort", str(params["sort"])))
    if not params.get("full", True):
        query.append(("full", "false"))
    extension = "xml" if kind == "rss" else "json"
    return f"{site_url}/rss/search.{extension}?{urlencode(query, quote_via=quote)}"


async def _serve_search_feed(
    kind: str,
    request: Request,
    db: AsyncSession,
    params: dict[str, Any],
) -> Response:
    await search_service.maybe_notify_due_scheduled_posts(db)
    key = (
        "rss-search",
        kind,
        params["q"],
        params["category"],
        params["tag"],
        params["series"],
        params["author_id"],
        params["date_from"],
        params["date_to"],
        params["sort"],
        params["language"],
        params["full"],
    )
    media_type = "application/rss+xml" if kind == "rss" else "application/feed+json"

    async def build() -> str:
        posts, _ = await search_service.search_posts(
            db,
            params["q"],
            page=1,
            limit=20,
            category=params["category"],
            tag=params["tag"],
            series=params["series"],
            date_from=params["date_from"],
            date_to=params["date_to"],
            sort=params["sort"],
            language=params["language"],
            author_id=params["author_id"],
        )
        site_url, site_title, site_description = _feed_site_meta()
        scope_parts = []
        for key_name in ("category", "tag", "series", "language"):
            value = params.get(key_name)
            if value:
                scope_parts.append(f"{key_name}: {value}")
        if params.get("author_id") is not None:
            scope_parts.append(f"author_id: {params['author_id']}")
        if params.get("date_from_raw"):
            scope_parts.append(f"from: {params['date_from_raw']}")
        if params.get("date_to_raw"):
            scope_parts.append(f"to: {params['date_to_raw']}")
        scope = f" · {' · '.join(scope_parts)}" if scope_parts else ""
        title = f'Search "{params["q"]}" — {site_title}'
        description = f"{site_description} · search: {params['q']}{scope}"
        self_url = _search_feed_self_url(site_url, kind, params)
        if kind == "rss":
            return generate_rss_feed(
                posts,
                site_url,
                title,
                description,
                full_content=params["full"],
                self_url=self_url,
                language=params["language"],
            )
        return generate_json_feed(
            posts,
            site_url,
            title,
            description,
            full_content=params["full"],
            self_url=self_url,
            language=params["language"],
        )

    return await _serve_cached_feed(key, media_type, request, build)


async def _serve_reading_list_feed(
    kind: str,
    folder_id: int,
    request: Request,
    db: AsyncSession,
    full: bool = True,
) -> Response:
    folder = await reader_service.get_bookmark_folder_by_id(db, folder_id)
    if folder is None or not folder.is_public:
        raise HTTPException(status_code=404, detail="Not found")
    owner = await reader_service.get_reader_public_profile(db, folder.reader_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Not found")
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-reading-list", kind, folder.id, full)
    media_type = "application/rss+xml" if kind == "rss" else "application/feed+json"

    async def build() -> str:
        posts, _ = await reader_service.list_reader_public_bookmarks(
            db, owner.id, page=1, limit=20, folder_id=folder.id
        )
        site_url, site_title, site_description = _feed_site_meta()
        owner_name = owner.display_name or "reader"
        title = f"{folder.name} — {site_title}"
        description = f"{site_description} · reading list by {owner_name}"
        extension = "xml" if kind == "rss" else "json"
        self_url = f"{site_url}/rss/lists/{folder.id}/feed.{extension}"
        if not full:
            self_url += "?full=false"
        if kind == "rss":
            return generate_rss_feed(
                posts,
                site_url,
                title,
                description,
                full_content=full,
                self_url=self_url,
            )
        return generate_json_feed(
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
        )

    return await _serve_cached_feed(key, media_type, request, build)


@rss_router.get("/lists/{folder_id}/feed.xml")
async def get_reading_list_rss_feed(
    folder_id: IdInt,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
) -> Response:
    """RSS 2.0 feed for an explicitly public reading list."""
    return await _serve_reading_list_feed("rss", folder_id, request, db, full)


@rss_router.get("/lists/{folder_id}/feed.json")
async def get_reading_list_json_feed(
    folder_id: IdInt,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
) -> Response:
    """JSON Feed 1.1 feed for an explicitly public reading list."""
    return await _serve_reading_list_feed("json", folder_id, request, db, full)


@rss_router.get("/search.xml")
async def get_search_rss_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    params: Annotated[dict[str, Any], Depends(_search_feed_params)],
) -> Response:
    """RSS 2.0 subscription feed for the current search query and filters."""
    return await _serve_search_feed("rss", request, db, params)


@rss_router.get("/search.json")
async def get_search_json_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    params: Annotated[dict[str, Any], Depends(_search_feed_params)],
) -> Response:
    """JSON Feed 1.1 subscription feed for the current search query and filters."""
    return await _serve_search_feed("json", request, db, params)


@rss_router.get("/podcast.xml")
async def get_podcast_rss_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    lang: Annotated[ContentLanguage | None, Query(description="Filter episodes by content language")] = None,
) -> Response:
    """Podcast RSS 2.0 feed for published posts with uploaded audio."""
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-podcast", lang)

    async def build() -> str:
        posts, _ = await rss_service.get_podcast_posts(db, language=lang)
        site_url, site_title, site_description = _feed_site_meta()
        self_url = _language_query(f"{site_url}/rss/podcast.xml", lang)
        return generate_podcast_rss_feed(
            posts,
            site_url,
            f"{site_title} Podcast",
            f"{site_description} · podcast episodes with audio",
            self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, "application/rss+xml", request, build)


@rss_router.get("/podcast.json")
async def get_podcast_json_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    lang: Annotated[ContentLanguage | None, Query(description="Filter episodes by content language")] = None,
) -> Response:
    """JSON Feed 1.1 variant of the podcast episode feed."""
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("json-podcast", lang)

    async def build() -> str:
        posts, _ = await rss_service.get_podcast_posts(db, language=lang)
        site_url, site_title, site_description = _feed_site_meta()
        self_url = _language_query(f"{site_url}/rss/podcast.json", lang)
        return generate_json_feed(
            posts,
            site_url,
            f"{site_title} Podcast",
            f"{site_description} · podcast episodes with audio",
            full_content=False,
            self_url=self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, "application/feed+json", request, build)


@rss_router.get("/feed.xml")
async def get_rss_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    category_id: int | None = None,
    tag_id: int | None = None,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """Get RSS 2.0 feed of published posts.

    Args:
        full: If True, include full post content instead of excerpt (default: True).
        category_id: If given, restrict the feed to posts in this category
            . Unknown id -> 404.
        tag_id: If given, restrict the feed to posts with this tag
            . Unknown id -> 404.
        lang: If given, restrict the feed to posts in this content language.
            Invalid values -> 422.

    Rendered feed is cached (feed_cache, TTL 300s) with the scope in the key,
    and invalidated on post writes via clear_posts_list_cache, so repeated
    poller hits don't re-query the DB or re-render markdown per request
    .
    """
    category, tag = await _resolve_feed_scope(db, category_id, tag_id)
    # Fire the scheduled-post publish-time fan-out: an RSS
    # poller is the most reliable read surface for a crossing scheduled post
    # (external cron hits the feed continuously), and the crossing has no
    # write-time trigger to announce it. Cheap indexed no-op when nothing
    # crossed; exactly-once per post by the durable stamp.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("feed", full, category_id, tag_id, lang)

    async def build() -> str:
        posts, _ = await rss_service.get_posts(
            db,
            skip=0,
            limit=20,
            published=True,
            category_id=category_id,
            tag_id=tag_id,
            language=lang,
            pinned_first=False,
        )
        site_url, site_title, site_description = _feed_site_meta()
        title, description = _scoped_feed_meta(site_title, site_description, category, tag)
        self_url = _feed_self_url(site_url, "rss", category_id, tag_id, lang)
        return generate_rss_feed(
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
            language=lang,
        )

    response = await _serve_cached_feed(key, "application/rss+xml", request, build)
    link = websub_service.feed_link_header()
    if link:
        response.headers["Link"] = link
    return response


@rss_router.get("/feed.json")
async def get_json_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    category_id: int | None = None,
    tag_id: int | None = None,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """Get JSON Feed 1.1 of published posts, with the same scoping as RSS."""
    category, tag = await _resolve_feed_scope(db, category_id, tag_id)
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("json", full, category_id, tag_id, lang)

    async def build() -> str:
        posts, _ = await rss_service.get_posts(
            db,
            skip=0,
            limit=20,
            published=True,
            category_id=category_id,
            tag_id=tag_id,
            language=lang,
            pinned_first=False,
        )
        site_url, site_title, site_description = _feed_site_meta()
        title, description = _scoped_feed_meta(site_title, site_description, category, tag)
        self_url = _feed_self_url(site_url, "json", category_id, tag_id, lang)
        return generate_json_feed(
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, "application/feed+json", request, build)


@rss_router.get("/atom.xml")
async def get_atom_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    category_id: int | None = None,
    tag_id: int | None = None,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """Get Atom feed of published posts, optionally scoped to a category/tag
    (same semantics as the RSS feed)."""
    category, tag = await _resolve_feed_scope(db, category_id, tag_id)
    # Same scheduled-post publish-time fan-out as the RSS feed: the crossing has
    # no write-time trigger, so the Atom read path
    # is one of the surfaces that notice it. Exactly-once by durable stamp.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("atom", category_id, tag_id, lang)

    async def build() -> str:
        posts, _ = await rss_service.get_posts(
            db,
            skip=0,
            limit=20,
            published=True,
            category_id=category_id,
            tag_id=tag_id,
            language=lang,
            pinned_first=False,
        )
        site_url, site_title, site_description = _feed_site_meta()
        title, description = _scoped_feed_meta(site_title, site_description, category, tag)
        self_url = _feed_self_url(site_url, "atom", category_id, tag_id, lang)
        items = []
        for post in posts:
            updated = (post.updated_at or rss_service.utc_now_naive()).strftime("%Y-%m-%dT%H:%M:%SZ")
            # Same policy as the RSS pubDate: a scheduled post's <published> is its
            # publish_at, never the draft's created_at.
            published = rss_service.effective_publish_ts(post).strftime("%Y-%m-%dT%H:%M:%SZ")
            content = _feed_content_html(post.content, site_url)
            link = f"{site_url}/posts/{post.slug}"
            audio = _post_audio_enclosure(post, site_url)
            audio_link = ""
            if audio:
                audio_link = (
                    f'\n        <link rel="enclosure" href="{escape(audio[0])}" '
                    f'type="{escape(audio[1])}" length="{audio[2]}"/>'
                )
            items.append(f"""<entry>
        <title>{escape(post.title)}</title>
        <link href="{escape(link)}"/>
        <id>{escape(link)}</id>
        <updated>{updated}</updated>
        <published>{published}</published>
        <summary>{escape(post.excerpt or post.content[:200])}</summary>
        <content type="html">{_cdata(content)}</content>{audio_link}
    </entry>""")
        lang_attr = f' xml:lang="{escape(lang)}"' if lang else ""
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"{lang_attr}>
    <title>{escape(title)}</title>
    <link href="{escape(site_url)}"/>
    <link href="{escape(self_url)}" rel="self"/>
    <id>{escape(self_url)}</id>
    <subtitle>{escape(description)}</subtitle>
    <updated>{datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}</updated>
    {"".join(items)}
</feed>"""

    return await _serve_cached_feed(key, "application/atom+xml", request, build)


async def _serve_category_post_feed(
    kind: str,
    name: str,
    request: Request,
    db: AsyncSession,
    full: bool,
    lang: ContentLanguage | None,
) -> Response:
    """RSS/JSON feed scoped to a category (by its unique name).

    Category has no slug column — its unique ``name`` is the stable, URL-encoded
    path segment. Unknown name -> 404. Cached under a scoped key.
    """
    category = await rss_service.get_category_by_name(db, name)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    # Scheduled-post publish-time fan-out: a scoped feed is
    # a polled surface that surfaces crossed posts — fire the exactly-once
    # sweep like the sitewide feeds. Cheap indexed no-op when nothing crossed.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-category" if kind == "rss" else "rss-category-json", name, full, lang)

    async def build() -> str:
        posts, _ = await rss_service.get_posts(
            db,
            skip=0,
            limit=20,
            published=True,
            category_id=category.id,
            language=lang,
            pinned_first=False,
        )
        site_url, site_title, site_description = _feed_site_meta()
        title = f"{category.name} — {site_title}"
        description = f"{site_description} · category: {category.name}"
        extension = "xml" if kind == "rss" else "json"
        self_url = _language_query(f"{site_url}/rss/category/{quote(name)}.{extension}", lang)
        return _render_post_feed(
            kind,
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, _scoped_feed_media_type(kind), request, build)


@rss_router.get("/category/{name}.xml")
async def get_category_rss_feed(
    name: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to a category (by its unique name)."""
    return await _serve_category_post_feed("rss", name, request, db, full, lang)


@rss_router.get("/category/{name}.json")
async def get_category_json_feed(
    name: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """JSON Feed 1.1 feed scoped to a category (by its unique name)."""
    return await _serve_category_post_feed("json", name, request, db, full, lang)


async def _serve_series_post_feed(
    kind: str,
    slug: str,
    request: Request,
    db: AsyncSession,
    full: bool,
    lang: ContentLanguage | None,
) -> Response:
    """RSS/JSON feed scoped to a series (by its slug). Unknown slug -> 404."""
    series = await rss_service.get_series_by_slug(db, slug)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    # Scheduled-post publish-time fan-out: same sweep as the
    # other polled feed surfaces; a series feed poller is a reliable crossing
    # trigger. Exactly-once by the durable stamp.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-series" if kind == "rss" else "rss-series-json", slug, full, lang)

    async def build() -> str:
        posts = (await rss_service.get_series_visible_posts(db, series, language=lang))[:20]
        site_url, site_title, site_description = _feed_site_meta()
        title = f"{series.title} — {site_title}"
        description = f"{site_description} · series: {series.title}"
        extension = "xml" if kind == "rss" else "json"
        self_url = _language_query(f"{site_url}/rss/series/{quote(slug)}.{extension}", lang)
        return _render_post_feed(
            kind,
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, _scoped_feed_media_type(kind), request, build)


@rss_router.get("/series/{slug}.xml")
async def get_series_rss_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to a series (by its slug)."""
    return await _serve_series_post_feed("rss", slug, request, db, full, lang)


@rss_router.get("/series/{slug}.json")
async def get_series_json_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """JSON Feed 1.1 feed scoped to a series (by its slug)."""
    return await _serve_series_post_feed("json", slug, request, db, full, lang)


async def _serve_author_post_feed(
    kind: str,
    author_id: int,
    request: Request,
    db: AsyncSession,
    full: bool,
    lang: ContentLanguage | None,
) -> Response:
    """RSS/JSON feed scoped to one public writer.

    Subscribing to /rss/authors/{id}.{xml,json} delivers exactly that writer's
    published posts. Same no-oracle boundary as the archive page: a pen-named
    admin is the author's public identity; an unknown id and a username-only
    admin answer the SAME 404, so the feed cannot enumerate admins or reveal
    which usernames exist. Cached under a scoped key.
    """
    author = (await db.execute(select(auth.User).where(auth.User.id == author_id))).scalar_one_or_none()
    if author is None or not author.display_name:
        raise HTTPException(status_code=404, detail="Author not found")
    # Scheduled-post publish-time fan-out: a scoped feed is
    # a polled surface — fire the exactly-once sweep like the other feeds.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-author" if kind == "rss" else "rss-author-json", author_id, full, lang)

    async def build() -> str:
        posts, _ = await rss_service.get_posts(
            db,
            skip=0,
            limit=20,
            published=True,
            author_id=author_id,
            language=lang,
            pinned_first=False,
        )
        site_url, site_title, site_description = _feed_site_meta()
        title = f"{author.display_name} — {site_title}"
        description = f"{site_description} · author: {author.display_name}"
        extension = "xml" if kind == "rss" else "json"
        self_url = _language_query(f"{site_url}/rss/authors/{author_id}.{extension}", lang)
        return _render_post_feed(
            kind,
            posts,
            site_url,
            title,
            description,
            full_content=full,
            self_url=self_url,
            language=lang,
        )

    return await _serve_cached_feed(key, _scoped_feed_media_type(kind), request, build)


@rss_router.get("/authors/{author_id}.xml")
async def get_author_rss_feed(
    author_id: IdInt,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to one public writer."""
    return await _serve_author_post_feed("rss", author_id, request, db, full, lang)


@rss_router.get("/authors/{author_id}.json")
async def get_author_json_feed(
    author_id: IdInt,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """JSON Feed 1.1 feed scoped to one public writer."""
    return await _serve_author_post_feed("json", author_id, request, db, full, lang)


# Sitemap endpoints (at root)

# Page size for the sitemap's post walk. One page per
# fetch bounds per-request memory while the loop covers the FULL post set —
# a single hard limit silently dropped every post past it from the sitemap
# (and thus from search engines).
SITEMAP_POST_PAGE = 1000


@seo_router.get("/sitemap.xml")
async def get_sitemap(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> Response:
    """Get XML sitemap of the site."""
    # Scheduled-post publish-time fan-out: the sitemap's
    # crawl hit surfaces a crossed post — fire the exactly-once sweep too.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    cached = await shared_cache.get("feeds", "sitemap")
    if cached is not None:
        return _feed_response(cached, "application/xml", request)

    cache_version = await shared_cache.version("feeds")
    # Page through ALL published posts until a short page — no silent cap.
    posts: list = []
    offset = 0
    while True:
        page, _ = await rss_service.get_posts(
            db, skip=offset, limit=SITEMAP_POST_PAGE, published=True, pinned_first=False
        )
        posts.extend(page)
        offset += len(page)
        if len(page) < SITEMAP_POST_PAGE:
            break
    categories = await rss_service.get_categories(db)
    tags = await rss_service.get_tags(db)
    series_list = await rss_service.list_series(db)

    site_url, _, _ = _feed_site_meta()

    urls = []

    # Home page
    urls.append(f"""<url>
    <loc>{site_url}/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
</url>""")

    # About page
    urls.append(f"""<url>
    <loc>{site_url}/about</loc>
    <changefreq>monthly</changefreq>
    <priority>0.5</priority>
</url>""")

    # Reader onboarding page: curated entry point for first-time readers
    urls.append(f"""<url>
    <loc>{site_url}/start</loc>
    <changefreq>monthly</changefreq>
    <priority>0.6</priority>
</url>""")

    # Categories browse page
    urls.append(f"""<url>
    <loc>{site_url}/categories</loc>
    <changefreq>weekly</changefreq>
    <priority>0.4</priority>
</url>""")

    # Tags browse page
    urls.append(f"""<url>
    <loc>{site_url}/tags</loc>
    <changefreq>weekly</changefreq>
    <priority>0.4</priority>
</url>""")

    # Archive and series browse pages: both list published content and are
    # real indexable pages, but the sitemap only carried their child URLs.
    urls.append(f"""<url>
    <loc>{site_url}/archive</loc>
    <changefreq>weekly</changefreq>
    <priority>0.5</priority>
</url>""")

    urls.append(f"""<url>
    <loc>{site_url}/series</loc>
    <changefreq>weekly</changefreq>
    <priority>0.4</priority>
</url>""")

    # Community feeds: public, canonical, and not noindex, so they belong in
    # the sitemap like the other browse indexes.
    urls.append(f"""<url>
    <loc>{site_url}/discussion</loc>
    <changefreq>daily</changefreq>
    <priority>0.4</priority>
</url>""")

    urls.append(f"""<url>
    <loc>{site_url}/comments</loc>
    <changefreq>daily</changefreq>
    <priority>0.3</priority>
</url>""")

    urls.append(f"""<url>
    <loc>{site_url}/podcast</loc>
    <changefreq>weekly</changefreq>
    <priority>0.4</priority>
</url>""")

    # Published translation groups: every published member gets the same
    # hreflang set (including itself) plus x-default to the configured default
    # language (or the only published member if the default is absent). Draft
    # and scheduled peers are not in `posts`, so they can never leak here.
    published_groups: dict[str, list[models.Post]] = {}
    for post in posts:
        if post.translation_group_key:
            published_groups.setdefault(post.translation_group_key, []).append(post)
    default_language = settings.default_post_language

    def _alternate_links(
        item: models.Post | models.Page,
        groups: dict[str, list[models.Post]] | dict[str, list[models.Page]],
        path_prefix: str,
    ) -> str:
        if not item.translation_group_key:
            return ""
        members = sorted(
            groups.get(item.translation_group_key, []),
            key=lambda member: (member.language, member.id),
        )
        links: list[str] = []
        for member in members:
            links.append(
                f'    <xhtml:link rel="alternate" hreflang="{escape(member.language)}" '
                f'href="{escape(site_url)}/{path_prefix}/{escape(member.slug)}"/>'
            )
        default_member = next(
            (member for member in members if member.language == default_language),
            members[0],
        )
        links.append(
            f'    <xhtml:link rel="alternate" hreflang="x-default" '
            f'href="{escape(site_url)}/{path_prefix}/{escape(default_member.slug)}"/>'
        )
        return "\n".join(links) + "\n"

    # Posts
    for post in posts:
        updated = (post.updated_at or rss_service.utc_now_naive()).strftime("%Y-%m-%d")
        entry = f"""<url>
    <loc>{escape(site_url)}/posts/{escape(post.slug)}</loc>
    <lastmod>{updated}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>
{_alternate_links(post, published_groups, "posts")}"""
        if post.cover_image:
            img_url = post.cover_image if post.cover_image.startswith("http") else f"{site_url}{post.cover_image}"
            entry += f"""    <image:image>
        <image:loc>{escape(img_url)}</image:loc>
    </image:image>
"""
        entry += "</url>"
        urls.append(entry)

    # Series (indexable /series/{slug} pages — the old sitemap omitted them
    # entirely, so serialized content was unreachable-by-sitemap).
    for series in series_list:
        updated = (series.updated_at or rss_service.utc_now_naive()).strftime("%Y-%m-%d")
        urls.append(f"""<url>
    <loc>{escape(site_url)}/series/{escape(series.slug)}</loc>
    <lastmod>{updated}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.6</priority>
</url>""")

    # Categories
    for cat in categories:
        urls.append(f"""<url>
    <loc>{site_url}/categories?category_id={cat["id"]}</loc>
    <changefreq>weekly</changefreq>
    <priority>0.6</priority>
</url>""")

    # Tags
    for tag in tags:
        urls.append(f"""<url>
    <loc>{site_url}/?tag_id={tag["id"]}</loc>
    <changefreq>weekly</changefreq>
    <priority>0.6</priority>
</url>""")

    # Authors: the /authors index and every pen-named writer's
    # archive are indexable /authors/{id} pages — before this they were
    # reachable-by-link but unknown to crawlers. The index is unconditional
    # (it renders an empty state, still a real page); each writer's lastmod is
    # their most recent published post's update, so the archive freshness
    # tracks the content it lists.
    urls.append(f"""<url>
    <loc>{site_url}/authors</loc>
    <changefreq>weekly</changefreq>
    <priority>0.4</priority>
</url>""")
    writers = (
        (
            await db.execute(
                select(auth.User).where(auth.User.display_name.isnot(None)).order_by(auth.User.display_name.asc())
            )
        )
        .scalars()
        .all()
    )
    if writers:
        author_lastmod_rows = (
            await db.execute(
                select(models.Post.author_id, func.max(models.Post.updated_at))
                .where(
                    models.Post.author_id.isnot(None),
                    models.Post.published.is_(True),
                    models.Post.author_id.in_([w.id for w in writers]),
                )
                .group_by(models.Post.author_id)
            )
        ).all()
        author_lastmod = {author_id: lastmod for author_id, lastmod in author_lastmod_rows if author_id is not None}
        for writer in writers:
            # The admin User has no updated_at column; a writer with no published
            # post yet falls back to "now" (their archive is still a real page).
            updated = author_lastmod.get(writer.id) or rss_service.utc_now_naive()
            urls.append(f"""<url>
    <loc>{escape(site_url)}/authors/{writer.id}</loc>
    <lastmod>{updated.strftime("%Y-%m-%d")}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.5</priority>
</url>""")

    # Static pages: a published /pages/{slug} is a real indexable
    # page (privacy policy / terms / contact), so it belongs in the sitemap;
    # drafts are unpublished and must stay out. Published translation groups
    # carry the same hreflang set as posts (draft peers never leak).
    published_pages = (await db.execute(select(models.Page).where(models.Page.published.is_(True)))).scalars().all()
    published_page_groups: dict[str, list[models.Page]] = {}
    for page in published_pages:
        if page.translation_group_key:
            published_page_groups.setdefault(page.translation_group_key, []).append(page)
    for page in published_pages:
        updated = page.updated_at or rss_service.utc_now_naive()
        urls.append(f"""<url>
    <loc>{escape(site_url)}/pages/{escape(page.slug)}</loc>
    <lastmod>{updated.strftime("%Y-%m-%d")}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.4</priority>
{_alternate_links(page, published_page_groups, "pages")}</url>""")

    sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"
        xmlns:xhtml="http://www.w3.org/1999/xhtml">
    {"".join(urls)}
</urlset>"""

    await shared_cache.set_value("feeds", "sitemap", sitemap, expected_version=cache_version)
    return _feed_response(sitemap, "application/xml", request)


@seo_router.get("/robots.txt")
def get_robots_txt():
    """Get robots.txt file."""
    site_url, _, _ = _feed_site_meta()

    # Private / auth surfaces must not just be un-indexed, they must not be
    # FETCHED: robots.txt Disallow rules mirror the page-level noindex meta
    # and save the crawl budget — noindex alone still makes a
    # crawler download /admin/*, /login, /api/*, email-token pages, etc.
    # Anything not listed stays crawlable by default. Comments are public
    # content-bearing pages, so /discussion and the RSS/sitemap endpoints are
    # deliberately left allowed.
    robots = f"""User-agent: *
Disallow: /api/
Disallow: /admin
Disallow: /login
Disallow: /forgot-password
Disallow: /reset-password
Disallow: /email-change
Disallow: /account
Disallow: /notifications
Disallow: /follows
Disallow: /liked
Disallow: /bookmarks
Disallow: /history
Disallow: /preview
Disallow: /comment-manage
Disallow: /comment-subscribe
Disallow: /comment-reply-unsubscribe
Disallow: /newsletter
Allow: /

Sitemap: {site_url}/sitemap.xml
"""

    return Response(content=robots, media_type="text/plain")
