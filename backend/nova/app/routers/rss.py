from __future__ import annotations

import json
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Annotated
from urllib.parse import quote, urlparse
from xml.sax.saxutils import escape as _sax_escape

import markdown as md
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.core.conditional import PUBLIC_CACHE_CONTROL, conditional_response
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.infra import shared_cache
from app.schemas import IdInt
from app.services import rss as rss_service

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


# Elements stripped from feed content (can never appear) — the allow-list of
# tags/attrs that survive mirrors the frontend's markdown+DOMPurify pipeline so
# feed readers get the rendered article, not raw markdown, and never script.
_ALLOWED_TAGS = {
    "p",
    "br",
    "hr",
    "a",
    "img",
    "em",
    "strong",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "del",
    "sup",
    "sub",
    "span",
    "div",
}
# ``id``/``class`` are needed by the footnotes extension — the
# python-markdown footnotes renderer emits <sup id="fnref:1"> / <li id="fn:1">
# anchors plus ``class="footnote-ref|footnote-backref"`` styling hooks, and
# stripping them would break the in-article backlinks a feed reader opens.
# Both are inert (no URL, no event handler); the frontend DOMPurify pipeline
# already permits them, so this mirrors the browser render path.
_ALLOWED_ATTRS = {"href", "src", "alt", "title", "target", "rel", "id", "class"}

# URL-bearing attributes that would let an author ship a scriptable link into
# an untrusted reader (web-based RSS/Atom consumers may render these). The Nuxt
# frontend strips javascript:/data:/vbscript: via DOMPurify; mirror that here so
# the feed path gets the same defence-in-depth.
_URL_ATTRS = {"href", "src"}
_UNSAFE_SCHEMES = ("javascript", "data", "vbscript")


def _safe_attrs(attrs: list) -> list:
    """Keep only allowed attrs, dropping on* handlers and scriptable URLs."""
    allowed = []
    for k, v in attrs:
        if k not in _ALLOWED_ATTRS or k.lower().startswith("on"):
            continue
        if k in _URL_ATTRS:
            scheme = urlparse(v).scheme.lower()
            if scheme in _UNSAFE_SCHEMES:
                continue
        allowed.append((k, v))
    return allowed


class _FeedSanitizer(HTMLParser):
    """Strip disallowed tags and unsafe attributes from rendered markdown.

    `convert_charrefs=False` keeps entity references intact so character
    refs in the source content aren't double-escaped.

    ``site_url`` rewrites root-relative image ``src`` values to absolute URLs
    for feed readers (which have no page origin to resolve them against). The
    original upload URL is kept intact; responsive ``srcset`` attributes are
    not allowed through.
    """

    def __init__(self, site_url: str | None = None) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self._stack: list[str] = []
        self._site_url = site_url.rstrip("/") if site_url else None

    def _attrs(self, attrs: list) -> list:
        allowed = _safe_attrs(attrs)
        if not self._site_url:
            return allowed
        absolute = []
        for key, value in allowed:
            if key == "src" and value.startswith("/") and not value.startswith("//"):
                value = f"{self._site_url}{value}"
            absolute.append((key, value))
        return absolute

    # Void (empty) elements have no closing tag per HTML5. HTMLParser reports
    # `<br>`/`<hr>`/`<img>` as handle_starttag (not handle_startendtag), so
    # pushing them onto the stack consumes a slot that a later real close tag
    # pops — dropping the enclosing `</p>`/`</div>`. Markdown's nl2br emits
    # `<br>`, so this corrupted full-content RSS/Atom feeds.
    _VOID_TAGS = frozenset({"br", "hr", "img"})

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _ALLOWED_TAGS:
            if tag not in self._VOID_TAGS:
                self._stack.append(tag)
            allowed = self._attrs(attrs)
            attr_str = "".join(f' {k}="{escape(v, {"&": "&amp;", '"': "&quot;"})}"' for k, v in allowed)
            self.out.append(f"<{tag}{attr_str}>")
        else:
            self._stack.append("")  # placeholder so a matching close tag is dropped

    def handle_endtag(self, tag: str) -> None:
        if self._stack:
            opened = self._stack.pop()
            if opened == tag:
                self.out.append(f"</{tag}>")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _ALLOWED_TAGS:
            allowed = self._attrs(attrs)
            attr_str = "".join(f' {k}="{escape(v, {"&": "&amp;", '"': "&quot;"})}"' for k, v in allowed)
            self.out.append(f"<{tag}{attr_str}/>")

    def handle_data(self, data: str) -> None:
        self.out.append(data)

    def handle_entityref(self, name: str) -> None:
        self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.out.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        pass

    def handle_pi(self, data: str) -> None:
        pass

    def handle_decl(self, decl: str) -> None:
        pass


def _feed_content_html(content: str, site_url: str | None = None) -> str:
    """Render a post's Markdown to sanitized HTML for full-content feeds.

    Feeds keep the original image URL (never derivative-only ``srcset``
    output); when ``site_url`` is supplied, root-relative image sources are
    made absolute so standalone feed readers can load them.
    """
    # "footnotes": an author's [^1]/[^1]: citation markers render as
    # a backlinked reference list instead of leaking literal [^1] text into the
    # feed (mirrors the frontend marked footnote extension in useMarkdown.ts).
    html = md.markdown(content, extensions=["fenced_code", "tables", "nl2br", "footnotes"])
    sanitizer = _FeedSanitizer(site_url)
    sanitizer.feed(html)
    sanitizer.close()
    return "".join(sanitizer.out)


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
        {content}
    </item>""")
        else:
            # Excerpt RSS (default)
            items.append(f"""<item>
        <title>{_cdata(post.title)}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(post.excerpt or post.content[:200])}</description>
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
    <link>{escape(site_url)}</link>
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
    <link href="{escape(site_url)}"/>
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
        "home_page_url": site_url,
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
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/feed+json", request)

    cache_version = await shared_cache.version("feeds")
    comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    self_url = f"{site_url}/rss/comments.json"
    body = generate_comments_json_feed(
        comments,
        site_url,
        f"{site_title} · Discussion",
        f"{site_description} · latest approved comments",
        self_url,
        language=settings.site_language,
    )
    await shared_cache.set_value("feeds", key, body, expected_version=cache_version)
    return _feed_response(body, "application/feed+json", request)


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
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/rss+xml", request)

    cache_version = await shared_cache.version("feeds")
    comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    self_url = f"{site_url}/rss/comments.xml"
    rss = generate_comments_rss_feed(
        comments,
        site_url,
        f"{site_title} · Discussion",
        f"{site_description} · latest approved comments",
        self_url,
        language=settings.site_language,
    )
    await shared_cache.set_value("feeds", key, rss, expected_version=cache_version)
    return _feed_response(rss, "application/rss+xml", request)


@rss_router.get("/comments.atom.xml")
async def get_comments_atom_feed(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Atom feed variant of the discussion feed."""
    key = ("atom-comments",)
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/atom+xml", request)

    cache_version = await shared_cache.version("feeds")
    comments, _ = await rss_service.list_public_comment_feed(db, page=1, limit=20)
    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    self_url = f"{site_url}/rss/comments.atom.xml"
    atom = generate_comments_atom_feed(
        comments,
        site_url,
        f"{site_title} · Discussion",
        f"{site_description} · latest approved comments",
        self_url,
        language=settings.site_language,
    )
    await shared_cache.set_value("feeds", key, atom, expected_version=cache_version)
    return _feed_response(atom, "application/atom+xml", request)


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
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/rss+xml", request)

    cache_version = await shared_cache.version("feeds")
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

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    title, description = _scoped_feed_meta(site_title, site_description, category, tag)
    self_url = _feed_self_url(site_url, "rss", category_id, tag_id, lang)

    rss_content = generate_rss_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full,
        self_url=self_url,
        language=lang,
    )
    await shared_cache.set_value("feeds", key, rss_content, expected_version=cache_version)

    return _feed_response(rss_content, "application/rss+xml", request)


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
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/feed+json", request)

    cache_version = await shared_cache.version("feeds")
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

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    title, description = _scoped_feed_meta(site_title, site_description, category, tag)
    self_url = _feed_self_url(site_url, "json", category_id, tag_id, lang)

    body = generate_json_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full,
        self_url=self_url,
        language=lang,
    )
    await shared_cache.set_value("feeds", key, body, expected_version=cache_version)
    return _feed_response(body, "application/feed+json", request)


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
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/atom+xml", request)

    cache_version = await shared_cache.version("feeds")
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

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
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
        items.append(f"""<entry>
        <title>{escape(post.title)}</title>
        <link href="{escape(link)}"/>
        <id>{escape(link)}</id>
        <updated>{updated}</updated>
        <published>{published}</published>
        <summary>{escape(post.excerpt or post.content[:200])}</summary>
        <content type="html">{_cdata(content)}</content>
    </entry>""")

    lang_attr = f' xml:lang="{escape(lang)}"' if lang else ""
    atom = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"{lang_attr}>
    <title>{escape(title)}</title>
    <link href="{escape(site_url)}"/>
    <link href="{escape(self_url)}" rel="self"/>
    <id>{escape(self_url)}</id>
    <subtitle>{escape(description)}</subtitle>
    <updated>{datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}</updated>
    {"".join(items)}
</feed>"""

    await shared_cache.set_value("feeds", key, atom, expected_version=cache_version)
    return _feed_response(atom, "application/atom+xml", request)


@rss_router.get("/category/{name}.xml")
async def get_category_rss_feed(
    name: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to a category (by its unique name).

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
    key = ("rss-category", name, full, lang)
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/rss+xml", request)

    cache_version = await shared_cache.version("feeds")
    posts, _ = await rss_service.get_posts(
        db,
        skip=0,
        limit=20,
        published=True,
        category_id=category.id,
        language=lang,
        pinned_first=False,
    )

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    title = f"{category.name} — {site_title}"
    description = f"{site_description} · category: {category.name}"
    self_url = _language_query(f"{site_url}/rss/category/{quote(name)}.xml", lang)

    rss = generate_rss_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full,
        self_url=self_url,
        language=lang,
    )
    await shared_cache.set_value("feeds", key, rss, expected_version=cache_version)
    return _feed_response(rss, "application/rss+xml", request)


@rss_router.get("/series/{slug}.xml")
async def get_series_rss_feed(
    slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to a series (by its slug).

    Unknown slug -> 404. Cached under a scoped key.
    """
    series = await rss_service.get_series_by_slug(db, slug)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    # Scheduled-post publish-time fan-out: same sweep as the
    # other polled feed surfaces; a series feed poller is a reliable crossing
    # trigger. Exactly-once by the durable stamp.
    await rss_service.maybe_notify_due_scheduled_posts(db)
    key = ("rss-series", slug, full, lang)
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/rss+xml", request)

    cache_version = await shared_cache.version("feeds")
    posts = (await rss_service.get_series_visible_posts(db, series, language=lang))[:20]

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    title = f"{series.title} — {site_title}"
    description = f"{site_description} · series: {series.title}"
    self_url = _language_query(f"{site_url}/rss/series/{quote(slug)}.xml", lang)

    rss = generate_rss_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full,
        self_url=self_url,
        language=lang,
    )
    await shared_cache.set_value("feeds", key, rss, expected_version=cache_version)
    return _feed_response(rss, "application/rss+xml", request)


@rss_router.get("/authors/{author_id}.xml")
async def get_author_rss_feed(
    author_id: IdInt,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    full: bool = True,
    lang: Annotated[ContentLanguage | None, Query(description="Filter posts by content language")] = None,
) -> Response:
    """RSS 2.0 feed scoped to one public writer.

    Subscribing to /rss/authors/{id}.xml delivers exactly that writer's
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
    key = ("rss-author", author_id, full, lang)
    cached = await shared_cache.get("feeds", key)
    if cached is not None:
        return _feed_response(cached, "application/rss+xml", request)

    cache_version = await shared_cache.version("feeds")
    posts, _ = await rss_service.get_posts(
        db,
        skip=0,
        limit=20,
        published=True,
        author_id=author_id,
        language=lang,
        pinned_first=False,
    )

    site_url = getattr(settings, "site_url", "http://localhost:3000")
    site_title = getattr(settings, "site_title", "X-Blog")
    site_description = getattr(settings, "site_description", "A modern blog built with FastAPI and Nuxt")
    title = f"{author.display_name} — {site_title}"
    description = f"{site_description} · author: {author.display_name}"
    self_url = _language_query(f"{site_url}/rss/authors/{author_id}.xml", lang)

    rss = generate_rss_feed(
        posts,
        site_url,
        title,
        description,
        full_content=full,
        self_url=self_url,
        language=lang,
    )
    await shared_cache.set_value("feeds", key, rss, expected_version=cache_version)
    return _feed_response(rss, "application/rss+xml", request)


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

    site_url = getattr(settings, "site_url", "http://localhost:3000")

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
    site_url = getattr(settings, "site_url", "http://localhost:3000")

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
