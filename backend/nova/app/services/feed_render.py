"""Pure RSS/Atom/JSON feed and sitemap text renderers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from xml.sax.saxutils import escape as _sax_escape

from app import models
from app.services import rss as rss_service
from app.services.content_html import render_content_html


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
        rendered = render_content_html(c.content or "", site_url)
        items.append(f"""<item>
        <title>{_cdata(f"{who} · {post_title}")}</title>
        <link>{escape(link)}</link>
        <guid isPermaLink="true">{escape(link)}</guid>
        <pubDate>{pub_date}</pubDate>
        <description>{_cdata(rendered)}</description>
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
        rendered = render_content_html(c.content or "", site_url)
        items.append(f"""<entry>
        <title>{escape(f"{who} · {post_title}")}</title>
        <link href="{escape(link)}"/>
        <id>{escape(link)}</id>
        <updated>{updated}</updated>
        <published>{updated}</published>
        <summary>{_cdata(rendered)}</summary>
        <content type="html">{_cdata(rendered)}</content>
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
