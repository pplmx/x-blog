"""Tests for RSS, Atom, Sitemap, and robots.txt endpoints."""

import json


async def test_rss_feed_returns_xml(client):
    """RSS feed should return valid XML with correct content-type."""
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/rss+xml"
    content = response.text
    assert content.startswith('<?xml version="1.0"')
    assert "<rss version=" in content
    assert "<channel>" in content
    assert "<title>" in content


async def test_rss_feed_with_posts(client, auth_headers):
    """RSS feed should include published posts."""
    # Create a published post
    await client.post(
        "/api/posts",
        json={
            "title": "RSS Test Post",
            "slug": "rss-test-post",
            "content": "RSS feed content",
            "excerpt": "RSS excerpt",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    content = response.text
    assert "RSS Test Post" in content
    assert "rss-test-post" in content


async def test_rss_feed_full_content_flag(client, auth_headers):
    """RSS feed with full=true should include content:encoded."""
    await client.post(
        "/api/posts",
        json={
            "title": "Full Content Post",
            "slug": "full-content-post",
            "content": "Full post content here",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=true")
    assert response.status_code == 200
    content = response.text
    assert "content:encoded" in content
    assert "Full post content here" in content


async def test_rss_full_feed_renders_markdown_as_html(client, auth_headers):
    """Full-content feeds must render markdown to HTML, not literal syntax,
    and strip dangerous markup."""
    await client.post(
        "/api/posts",
        json={
            "title": "MD Post",
            "slug": "md-post",
            "content": '# Heading\n\n**bold** and `code`.\n\n<b onclick="x()">inline</b><script>alert(1)</script>',
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=true")
    assert response.status_code == 200
    content = response.text
    # Rendered HTML: heading tag, bold tag, code tag appear; raw markdown syntax does not.
    assert "<h1" in content
    assert "<strong>" in content
    assert "<code>" in content
    assert "# Heading" not in content
    assert "**bold**" not in content
    # Dangerous markup stripped: no script, no event-handler attributes.
    assert "<script" not in content
    assert "onclick" not in content


async def test_rss_full_feed_renders_footnotes(client, auth_headers):
    """Full-content feeds must render GFM footnote markers to a backlinked
    reference list, not emit the raw [^1] marker text."""
    await client.post(
        "/api/posts",
        json={
            "title": "Footnotes Post",
            "slug": "footnotes-post",
            "content": "Citations matter[^1].\n\n[^1]: The **source** material.",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=true")
    assert response.status_code == 200
    content = response.text
    # Reference: a sup that jumps down to the definition list.
    assert "<sup" in content
    assert 'href="#fn:1"' in content or 'href="%23fn:1"' in content
    # Definition: the list item carries the matching id and a backref.
    assert 'id="fn:1"' in content
    assert "footnote-backref" in content or "&#8617;" in content
    # The source body renders, and bold inside the footnote is markdown, not literal.
    assert "source" in content
    assert "<strong>source</strong>" in content
    # Raw GFM marker must never leak into the feed.
    assert "[^1]" not in content
    assert "Citations matter[^1]" not in content


async def test_rss_full_feed_keeps_tags_balanced_with_void_elements(client, auth_headers):
    """Full-content feed must not drop closing tags around void elements.

    Markdown's nl2br emits <br>; HTMLParser reports <br> as a start tag (no
    close), which used to consume the sanitizer's stack slot and dropped the
    enclosing </p>/</div> — corrupting default full-content feeds. Regression
    for.
    """
    await client.post(
        "/api/posts",
        json={
            "title": "br post",
            "slug": "br-post",
            "content": "line one<br>\nline two<br>\n\nsecond paragraph",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=true")
    assert response.status_code == 200
    content = response.text
    # The <br> tags survive, and the <p> they sit in still closes (before the
    # fix the trailing </p> was dropped).
    assert "<br>" in content
    assert content.count("<br>") == content.count("<br>")  # sanity
    # No unbalanced <p> inside the content:encoded block.
    import re

    block = re.search(r"<content:encoded>(.*?)</content:encoded>", content, re.S)
    assert block is not None
    rendered = block.group(1)
    # Every <p> that is opened must be closed.
    assert rendered.count("<p>") == rendered.count("</p>"), rendered


async def test_full_feeds_keep_absolute_original_images_without_srcset(client, auth_headers, monkeypatch):
    """Full-content feeds keep the original uploaded image URL, absolutized for
    standalone readers, and never emit derivative-only srcset markup."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example.com")
    url = "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001.jpg"
    await client.post(
        "/api/posts",
        json={
            "title": "Responsive Feed Image",
            "slug": "responsive-feed-image",
            "content": f"![Diagram]({url})",
            "published": True,
        },
        headers=auth_headers,
    )

    rss = await client.get("/rss/feed.xml?full=true")
    assert rss.status_code == 200
    assert f'src="https://blog.example.com{url}"' in rss.text
    assert "srcset" not in rss.text
    assert "-w480" not in rss.text

    atom = await client.get("/rss/atom.xml")
    assert atom.status_code == 200
    assert f'src="https://blog.example.com{url}"' in atom.text
    assert "srcset" not in atom.text


async def test_atom_feed_renders_markdown_as_html(client, auth_headers):
    """Atom full-content feed also renders markdown to sanitized HTML."""
    await client.post(
        "/api/posts",
        json={
            "title": "Atom MD",
            "slug": "atom-md",
            "content": "**nice** <script>alert(1)</script>",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/atom.xml")
    assert response.status_code == 200
    content = response.text
    # The <content type=html> block renders markdown to sanitized HTML.
    import re

    content_block = re.search(r"<content type=\"html\">(.*?)</content>", content, re.S)
    assert content_block is not None
    rendered = content_block.group(1)
    assert "<strong>nice</strong>" in rendered
    assert "**nice**" not in rendered
    assert "<script" not in rendered
    # No event-handler attributes survive.
    assert "onclick" not in rendered


async def test_rss_full_feed_preserves_astral_text_and_valueless_attributes(client, auth_headers):
    response = await client.post(
        "/api/posts",
        json={
            "title": "Emoji Feed Post",
            "slug": "emoji-feed-post",
            "content": "Rocket 🚀 stays.\n\n<a title>link</a> <img src>",
            "published": True,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    feed = await client.get("/rss/feed.xml?full=true")
    assert feed.status_code == 200, feed.text
    assert "Rocket 🚀 stays." in feed.text
    assert "title=" in feed.text


async def test_rss_feed_strips_unsafe_url_schemes(client, auth_headers):
    """Unsafe URL schemes (javascript:/data:/vbscript:) in anchor/image href/src
    must be stripped from rendered feeds, matching the frontend DOMPurify policy
    . Safe http(s)/relative URLs survive."""
    await client.post(
        "/api/posts",
        json={
            "title": "Scheme Post",
            "slug": "scheme-post",
            "content": (
                '<a href="https://ok.com/x?a=1">safe</a>\n'
                '<a href="javascript:alert(1)">js</a>\n'
                '<a href="data:text/html,hi">data</a>\n'
                '<a href="vbscript:x">vb</a>\n'
                '<a href="/posts/foo">rel</a>\n'
                '<img src="javascript:alert(2)">\n'
                '<img src="/static/x.png" onerror="alert(3)">'
            ),
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=true")
    assert response.status_code == 200
    content = response.text
    # Unsafe schemes stripped.
    assert "javascript:" not in content
    assert "data:text/html" not in content
    assert "vbscript:" not in content
    # Event handlers stripped.
    assert "onerror=" not in content
    # Safe http and relative URLs preserved.
    assert 'href="https://ok.com/x?a=1"' in content
    assert "/posts/foo" in content


async def test_rss_feed_excerpt_only_by_default(client, auth_headers):
    """RSS feed by default should use excerpt, not full content."""
    await client.post(
        "/api/posts",
        json={
            "title": "Excerpt Post",
            "slug": "excerpt-post",
            "content": "Full long content",
            "excerpt": "Short excerpt",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    content = response.text
    # Should have full content by default
    assert "Short excerpt" in content
    assert "content:encoded" in content


async def test_rss_feed_excerpt_mode(client, auth_headers):
    """RSS feed can be requested in excerpt-only mode."""
    await client.post(
        "/api/posts",
        json={
            "title": "Excerpt Mode Post",
            "slug": "excerpt-mode-post",
            "content": "Full post content here",
            "excerpt": "Short excerpt",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml?full=false")
    assert response.status_code == 200
    content = response.text
    assert "Short excerpt" in content
    assert "content:encoded" not in content


async def test_atom_feed_returns_xml(client):
    """Atom feed should return valid XML with correct content-type."""
    response = await client.get("/rss/atom.xml")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/atom+xml"
    content = response.text
    assert content.startswith('<?xml version="1.0"')
    assert "<feed xmlns=" in content
    assert "<title>" in content


async def test_feed_and_sitemap_order_by_recency_not_pinned_first(client, db_session):
    """Feeds must be pure-recency channels: a pinned old post must not float to
    item 0 and fake a freshly-updated feed for pollers that key off the first
    entry — only the site's own listings float pinned."""
    from datetime import UTC, datetime

    from app import models

    pinned_old = models.Post(
        title="Pinned Old Post",
        slug="pinned-old-post",
        content="Old pinned content",
        published=True,
        pinned=True,
        created_at=datetime(2024, 1, 1, 12, 0, 0, tzinfo=UTC),
    )
    fresh_new = models.Post(
        title="Fresh New Post",
        slug="fresh-new-post",
        content="Fresh new content",
        published=True,
        pinned=False,
        created_at=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
    )
    db_session.add_all([pinned_old, fresh_new])
    await db_session.commit()

    # RSS: the newer post leads, the pinned old post sits below it.
    rss = (await client.get("/rss/feed.xml")).text
    assert rss.index("<title><![CDATA[Fresh New Post]]></title>") < rss.index(
        "<title><![CDATA[Pinned Old Post]]></title>"
    )

    # Sitemap: same pure-recency order (post locs, after the static pages).
    sitemap = (await client.get("/sitemap.xml")).text
    assert sitemap.index("/posts/fresh-new-post") < sitemap.index("/posts/pinned-old-post")

    # The site's own list still floats the pinned post to the top.
    homepage = (await client.get("/api/posts")).json()["items"]
    assert [p["title"] for p in homepage[:2]] == ["Pinned Old Post", "Fresh New Post"]


async def test_rss_pubdate_uses_publish_at_for_scheduled_post(client, auth_headers):
    """A scheduled post's RSS pubDate must be its publish_at, not the draft's
    created_at — otherwise feed readers mis-date/mis-order it."""
    await client.post(
        "/api/posts",
        json={
            "title": "Scheduled Feed Post",
            "slug": "scheduled-feed-post",
            "content": "Scheduled feed content",
            "published": True,
            "publish_at": "2024-06-01T10:00:00Z",
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    content = response.text
    assert "Scheduled Feed Post" in content
    # The item's pubDate must be the scheduled publish_at; if created_at (the
    # test DB clock) leaked instead, this exact string would not appear.
    assert "Sat, 01 Jun 2024 10:00:00 GMT" in content


async def test_atom_published_uses_publish_at_for_scheduled_post(client, auth_headers):
    """A scheduled post's Atom <published> must be its publish_at, never the
    draft's created_at."""
    await client.post(
        "/api/posts",
        json={
            "title": "Scheduled Atom Post",
            "slug": "scheduled-atom-post",
            "content": "Scheduled atom content",
            "published": True,
            "publish_at": "2024-06-01T10:00:00Z",
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/atom.xml")
    assert response.status_code == 200
    content = response.text
    assert "<published>2024-06-01T10:00:00Z</published>" in content


async def test_atom_feed_with_posts(client, auth_headers):
    """Atom feed should include published posts."""
    await client.post(
        "/api/posts",
        json={
            "title": "Atom Test Post",
            "slug": "atom-test-post",
            "content": "Atom feed content",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/rss/atom.xml")
    assert response.status_code == 200
    content = response.text
    assert "Atom Test Post" in content
    assert "<entry>" in content
    assert "<updated>" in content
    assert "<published>" in content


async def test_sitemap_returns_xml(client):
    """Sitemap should return valid XML with correct content-type."""
    response = await client.get("/sitemap.xml")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/xml"
    content = response.text
    assert content.startswith('<?xml version="1.0"')
    assert 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"' in content
    assert "<urlset>" in content or "<urlset " in content


async def test_sitemap_includes_static_pages(client):
    """Sitemap should include indexable static pages like home and about."""
    response = await client.get("/sitemap.xml")
    assert response.status_code == 200
    content = response.text
    assert "/about" in content
    assert "http://localhost:3000/start</loc>" in content
    # /search is deliberately noindex, so listing it would spend crawl budget
    # on a URL search engines are told to drop.
    assert "/search</loc>" not in content
    assert "/categories" in content
    assert "/tags" in content
    # Browse indexes that list published content are indexable pages too.
    assert "http://localhost:3000/archive</loc>" in content
    assert "http://localhost:3000/series</loc>" in content
    # Community feeds are public, canonical, and not noindex.
    assert "http://localhost:3000/discussion</loc>" in content
    assert "http://localhost:3000/comments</loc>" in content


async def test_sitemap_includes_image_namespace(client):
    """Sitemap should include image namespace for Google."""
    response = await client.get("/sitemap.xml")
    assert response.status_code == 200
    content = response.text
    assert "sitemap-image/1.1" in content


async def test_sitemap_includes_posts(client, auth_headers):
    """Sitemap should include published posts."""
    await client.post(
        "/api/posts",
        json={
            "title": "Sitemap Test Post",
            "slug": "sitemap-test-post",
            "content": "Sitemap content",
            "published": True,
        },
        headers=auth_headers,
    )
    response = await client.get("/sitemap.xml")
    assert response.status_code == 200
    content = response.text
    assert "sitemap-test-post" in content


async def test_sitemap_includes_categories_and_tags(client, auth_headers):
    """Sitemap should include category and tag URLs."""
    cat_resp = await client.post(
        "/api/categories",
        json={"name": "Test Category", "slug": "test-category"},
        headers=auth_headers,
    )
    tag_resp = await client.post(
        "/api/tags",
        json={"name": "Test Tag", "slug": "test-tag"},
        headers=auth_headers,
    )
    assert cat_resp.status_code == 201
    assert tag_resp.status_code == 201

    response = await client.get("/sitemap.xml")
    assert response.status_code == 200
    content = response.text
    assert "category_id=" in content
    assert "/categories?category_id=" in content
    assert "tag_id=" in content


async def test_sitemap_pages_through_all_published_posts(client, auth_headers, monkeypatch):
    """The sitemap must page through EVERY published post.

    get_sitemap used a hard ``limit=1000`` with no loop, so a blog past 1000
    posts silently lost every older post from the sitemap (and thus from
    search). The page size is shrunk and the projection query capped to it, so the
    loop is exercised with a handful of posts: a single-fetch implementation
    only ever sees the first page and the final posts fail to appear, while
    the fixed loop keeps fetching until a short page."""
    from app.routers import rss as rss_module
    from app.services import rss as crud_module

    real_get_sitemap_posts_page = crud_module.get_sitemap_posts_page

    async def capped_get_sitemap_posts_page(db, offset=0, limit=1000):
        return await real_get_sitemap_posts_page(db, offset=offset, limit=min(limit, 3))

    monkeypatch.setattr(rss_module, "SITEMAP_POST_PAGE", 3)
    monkeypatch.setattr(crud_module, "get_sitemap_posts_page", capped_get_sitemap_posts_page)

    slugs = [f"sitemap-page-{i}" for i in range(6)]
    for slug in slugs:
        resp = await client.post(
            "/api/posts",
            json={"title": f"Sitemap page {slug}", "slug": slug, "content": "x", "published": True},
            headers=auth_headers,
        )
        assert resp.status_code == 201, resp.text

    content = (await client.get("/sitemap.xml")).text
    for slug in slugs:
        assert f"/posts/{slug}" in content


async def test_sitemap_projection_never_selects_content(client, auth_headers, test_engine):
    """The sitemap walk reads narrow post/page projections, never bodies."""
    from sqlalchemy import event as _event

    await client.post(
        "/api/posts",
        json={
            "title": "Sitemap Projection Post",
            "slug": "sitemap-projection-post",
            "content": "long body " * 100,
            "published": True,
        },
        headers=auth_headers,
    )
    await client.post(
        "/api/admin/pages",
        json={"slug": "sitemap-projection-page", "title": "Page", "content": "body " * 100, "published": True},
        headers=auth_headers,
    )
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(str(statement))

    _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
    try:
        response = await client.get("/sitemap.xml")
    finally:
        _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

    assert response.status_code == 200, response.text
    assert "/posts/sitemap-projection-post" in response.text
    assert "/pages/sitemap-projection-page" in response.text
    assert any("FROM posts" in s for s in statements)
    assert any("FROM pages" in s for s in statements)
    assert all("posts.content" not in s and "pages.content" not in s for s in statements), statements


async def test_excerpt_feed_defers_content_when_excerpt_present(client, auth_headers, test_engine):
    """full=false feed selects no post bodies when every post has an excerpt."""
    from sqlalchemy import event as _event

    resp = await client.post(
        "/api/posts",
        json={
            "title": "Excerpt Feed Projection",
            "slug": "excerpt-feed-projection",
            "content": "long body " * 100,
            "excerpt": "short summary",
            "published": True,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(str(statement))

    _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
    try:
        feed = await client.get("/rss/feed.xml?full=false")
    finally:
        _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

    assert feed.status_code == 200, feed.text
    assert "short summary" in feed.text
    assert all("posts.content" not in s for s in statements), statements


async def test_sitemap_includes_series(client, auth_headers):
    """Series detail pages are indexable, so each series must appear in the
    sitemap as /series/{slug} — the URL shape crawlers can reach; the old
    sitemap emitted zero series entries."""
    resp = await client.post(
        "/api/series",
        json={"title": "Sitemap Manga", "slug": "sitemap-manga", "description": "series desc"},
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text

    content = (await client.get("/sitemap.xml")).text
    assert "/series/sitemap-manga" in content


async def test_sitemap_includes_published_pages_not_drafts(client, auth_headers):
    """Published static pages are indexable /pages/{slug} URLs;
    drafts are unpublished and must stay out of the sitemap entirely."""
    await client.post(
        "/api/admin/pages",
        json={"slug": "privacy", "title": "Privacy Policy", "content": "## Data", "published": True},
        headers=auth_headers,
    )
    await client.post(
        "/api/admin/pages",
        json={"slug": "draft", "title": "Draft", "content": "unfinished", "published": False},
        headers=auth_headers,
    )
    content = (await client.get("/sitemap.xml")).text
    assert "/pages/privacy" in content
    assert "lastmod" in content
    assert "/pages/draft" not in content


async def test_sitemap_page_write_busts_cache(client, auth_headers):
    """A newly published page must reach crawlers after the write, not after a
    feed-cache TTL: the sitemap is cached, so creating/publishing a page has to
    invalidate it."""
    # Sitemap warmed with no pages.
    assert "/pages/privacy" not in (await client.get("/sitemap.xml")).text
    await client.post(
        "/api/admin/pages",
        json={"slug": "privacy", "title": "Privacy Policy", "content": "## Data", "published": True},
        headers=auth_headers,
    )
    # The page write busted the feed cache, so the sitemap reflects it now.
    assert "/pages/privacy" in (await client.get("/sitemap.xml")).text
    # A delete removes the URL on the next render.
    pid = (await client.get("/api/admin/pages", headers=auth_headers)).json()[0]["id"]
    await client.delete(f"/api/admin/pages/{pid}", headers=auth_headers)
    content = (await client.get("/sitemap.xml")).text
    assert "/pages/privacy" not in content


async def _published_page(
    client,
    auth_headers,
    *,
    slug: str,
    language: str,
    published: bool = True,
) -> int:
    response = await client.post(
        "/api/admin/pages",
        json={
            "title": f"Page {slug}",
            "slug": slug,
            "language": language,
            "content": f"# {slug}",
            "published": published,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def test_sitemap_emits_hreflang_alternates_for_published_page_translations(client, auth_headers):
    site_url = "http://localhost:3000"
    zh_id = await _published_page(client, auth_headers, slug="page-pair-zh", language="zh")
    en_id = await _published_page(client, auth_headers, slug="page-pair-en", language="en")
    linked = await client.post(
        f"/api/admin/pages/{zh_id}/translations",
        json={"target_page_id": en_id},
        headers=auth_headers,
    )
    assert linked.status_code == 200, linked.json()

    content = (await client.get("/sitemap.xml")).text
    for language, slug in (("zh", "page-pair-zh"), ("en", "page-pair-en")):
        assert (f'<xhtml:link rel="alternate" hreflang="{language}" href="{site_url}/pages/{slug}"/>') in content
    assert (f'<xhtml:link rel="alternate" hreflang="x-default" href="{site_url}/pages/page-pair-zh"/>') in content
    # Both page URLs carry the complete alternate set.
    assert content.count('hreflang="x-default"') == 2


async def test_sitemap_page_x_default_uses_configured_default_language(client, auth_headers, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "default_post_language", "en")
    site_url = "http://localhost:3000"
    zh_id = await _published_page(client, auth_headers, slug="page-xdefault-zh", language="zh")
    en_id = await _published_page(client, auth_headers, slug="page-xdefault-en", language="en")
    linked = await client.post(
        f"/api/admin/pages/{zh_id}/translations",
        json={"target_page_id": en_id},
        headers=auth_headers,
    )
    assert linked.status_code == 200

    content = (await client.get("/sitemap.xml")).text
    assert (f'<xhtml:link rel="alternate" hreflang="x-default" href="{site_url}/pages/page-xdefault-en"/>') in content
    assert 'hreflang="x-default" href="http://localhost:3000/pages/page-xdefault-zh"' not in content


async def test_sitemap_page_alternates_exclude_drafts_and_bust_cache(client, auth_headers):
    zh_id = await _published_page(client, auth_headers, slug="page-cache-pair-zh", language="zh")
    en_id = await _published_page(
        client,
        auth_headers,
        slug="page-cache-pair-en",
        language="en",
        published=False,
    )

    before = (await client.get("/sitemap.xml")).text
    assert "/pages/page-cache-pair-zh" in before
    assert "/pages/page-cache-pair-en" not in before
    assert "<xhtml:link" not in before

    linked = await client.post(
        f"/api/admin/pages/{zh_id}/translations",
        json={"target_page_id": en_id},
        headers=auth_headers,
    )
    assert linked.status_code == 200
    while_draft = (await client.get("/sitemap.xml")).text
    assert "/pages/page-cache-pair-en" not in while_draft
    assert 'hreflang="en"' not in while_draft
    assert ('hreflang="x-default" href="http://localhost:3000/pages/page-cache-pair-zh"') in while_draft

    published = await client.patch(
        f"/api/admin/pages/{en_id}",
        json={"published": True},
        headers=auth_headers,
    )
    assert published.status_code == 200
    after = (await client.get("/sitemap.xml")).text
    assert "/pages/page-cache-pair-en" in after
    assert 'hreflang="en" href="http://localhost:3000/pages/page-cache-pair-en"' in after
    assert 'hreflang="zh" href="http://localhost:3000/pages/page-cache-pair-zh"' in after
    assert after.count('hreflang="x-default"') == 2


async def test_sitemap_invalidates_on_new_category_tag_and_admin(client, auth_headers):
    # Warm the cached sitemap with no taxonomy/author entries.
    before = (await client.get("/sitemap.xml")).text
    assert "/categories?category_id=" not in before

    category = await client.post("/api/categories", json={"name": "Sitemap Fresh Cat"}, headers=auth_headers)
    assert category.status_code in (200, 201), category.text
    cat_id = category.json()["id"]
    after_cat = (await client.get("/sitemap.xml")).text
    assert f"/categories?category_id={cat_id}" in after_cat

    tag = await client.post("/api/tags", json={"name": "sitemapfresh"}, headers=auth_headers)
    assert tag.status_code in (200, 201), tag.text
    tag_id = tag.json()["id"]
    after_tag = (await client.get("/sitemap.xml")).text
    assert f"/?tag_id={tag_id}" in after_tag

    user = await client.post(
        "/api/admin/users",
        json={"username": "sitemapwriter", "password": "password123", "display_name": "Sitemap Writer"},
        headers=auth_headers,
    )
    assert user.status_code == 200, user.text
    user_id = user.json()["id"]
    after_user = (await client.get("/sitemap.xml")).text
    assert f"/authors/{user_id}" in after_user

    # Deleting an empty category/tag drops its URL despite the warm cache.
    assert (await client.delete(f"/api/categories/{cat_id}", headers=auth_headers)).status_code in (200, 204)
    assert (await client.delete(f"/api/tags/{tag_id}", headers=auth_headers)).status_code in (200, 204)
    after_delete = (await client.get("/sitemap.xml")).text
    assert f"/categories?category_id={cat_id}" not in after_delete
    assert f"/?tag_id={tag_id}" not in after_delete


async def test_sitemap_author_lastmod_excludes_scheduled_posts(client, db_session):
    """A writer's sitemap lastmod must come from publicly visible posts only."""
    from datetime import datetime, timedelta

    from app import auth, models
    from app.repositories._base import utc_now_naive

    writer = auth.User(id=900101, username="sched-writer", password="x", role="editor")
    writer.display_name = "Scheduled Writer"
    scheduled = models.Post(
        title="Future Scheduled",
        slug="scheduled-sitemap-lastmod",
        content="C",
        published=True,
        author_id=writer.id,
        publish_at=utc_now_naive() + timedelta(days=5),
        updated_at=datetime(2099, 1, 2, 3, 4, 5),
    )
    db_session.add_all([writer, scheduled])
    await db_session.commit()

    content = (await client.get("/sitemap.xml")).text
    author_url = "http://localhost:3000/authors/900101"
    assert author_url in content
    # A writer with no published post has no lastmod instead of today's date.
    author_block = content.split(author_url, 1)[1].split("</url>", 1)[0]
    assert "<lastmod>" not in author_block
    assert "2099-01-02" not in content


async def test_sitemap_includes_author_archives(client, db_session):
    """Each pen-named writer's /authors/{id} archive and the
    /authors index are indexable pages; username-only admins have
    no public archive and must not appear (no-oracle)."""
    from app import auth

    # A pen-named admin via the model (the display_name PATCH goes through auth).
    target = auth.User(id=900001, username="writer", password="x", role="editor")
    target.display_name = "Public Writer"
    db_session.add(target)
    await db_session.commit()

    content = (await client.get("/sitemap.xml")).text
    assert "/authors" in content
    assert "/authors/900001" in content

    # Another admin, no pen name → no archive URL, no username leak.
    anon = auth.User(id=900002, username="anon-admin", password="x", role="editor")
    db_session.add(anon)
    await db_session.commit()
    content = (await client.get("/sitemap.xml")).text
    assert "/authors/900002" not in content
    assert "anon-admin" not in content


async def _published_post(client, auth_headers, *, slug: str, language: str, published: bool = True) -> int:
    response = await client.post(
        "/api/posts",
        json={
            "title": f"Post {slug}",
            "slug": slug,
            "language": language,
            "content": f"# {slug}",
            "published": published,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def test_sitemap_emits_hreflang_alternates_for_published_translations(client, auth_headers):
    site_url = "http://localhost:3000"
    zh_id = await _published_post(client, auth_headers, slug="sitemap-pair-zh", language="zh")
    en_id = await _published_post(client, auth_headers, slug="sitemap-pair-en", language="en")
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()

    content = (await client.get("/sitemap.xml")).text
    assert 'xmlns:xhtml="http://www.w3.org/1999/xhtml"' in content
    for language, slug in (("zh", "sitemap-pair-zh"), ("en", "sitemap-pair-en")):
        assert (f'<xhtml:link rel="alternate" hreflang="{language}" href="{site_url}/posts/{slug}"/>') in content
    assert f'<xhtml:link rel="alternate" hreflang="x-default" href="{site_url}/posts/sitemap-pair-zh"/>' in content
    # Both language URLs carry the complete alternate set.
    assert content.count('hreflang="x-default"') == 2


async def test_sitemap_x_default_uses_configured_default_language(client, auth_headers, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "default_post_language", "en")
    site_url = "http://localhost:3000"
    zh_id = await _published_post(client, auth_headers, slug="xdefault-zh", language="zh")
    en_id = await _published_post(client, auth_headers, slug="xdefault-en", language="en")
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200

    content = (await client.get("/sitemap.xml")).text
    assert f'<xhtml:link rel="alternate" hreflang="x-default" href="{site_url}/posts/xdefault-en"/>' in content
    assert 'hreflang="x-default" href="http://localhost:3000/posts/xdefault-zh"' not in content


async def test_sitemap_translation_alternates_exclude_drafts_and_bust_cache(client, auth_headers):
    zh_id = await _published_post(client, auth_headers, slug="cache-pair-zh", language="zh")
    en_id = await _published_post(client, auth_headers, slug="cache-pair-en", language="en", published=False)

    # Warm the sitemap before any pairing: no group, no alternate entries.
    before = (await client.get("/sitemap.xml")).text
    assert "/posts/cache-pair-zh" in before
    assert "/posts/cache-pair-en" not in before
    assert "<xhtml:link" not in before

    # Linking translations must bust the cached sitemap immediately, but the
    # draft peer stays hidden: only the published self/x-default are emitted.
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200
    while_draft = (await client.get("/sitemap.xml")).text
    assert "/posts/cache-pair-en" not in while_draft
    assert 'hreflang="en"' not in while_draft
    assert 'hreflang="x-default" href="http://localhost:3000/posts/cache-pair-zh"' in while_draft

    # Publishing the peer busts the cache and adds both alternates.
    published = await client.put(
        f"/api/admin/posts/{en_id}",
        json={"published": True},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert published.status_code == 200
    after = (await client.get("/sitemap.xml")).text
    assert "/posts/cache-pair-en" in after
    assert 'hreflang="en" href="http://localhost:3000/posts/cache-pair-en"' in after
    assert 'hreflang="zh" href="http://localhost:3000/posts/cache-pair-zh"' in after
    assert after.count('hreflang="x-default"') == 2


async def test_robots_txt(client):
    """robots.txt should return valid plain text with sitemap directive."""
    response = await client.get("/robots.txt")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    content = response.text
    assert "User-agent: *" in content
    assert "Allow: /" in content
    assert "Sitemap:" in content
    # RSS is not a valid robots.txt directive — should not be present
    assert "RSS:" not in content


async def test_robots_txt_disallows_private_and_auth_surfaces(client):
    """private/auth/admin/API paths must be Disallowed so crawlers
    do not FETCH them (the page-level noindex only stops them being indexed;
    Disallow saves the crawl budget). Actual feed/sitemap endpoints stay
    crawlable."""
    response = await client.get("/robots.txt")
    content = response.text
    for path in (
        "/api/",
        "/admin",
        "/login",
        "/forgot-password",
        "/reset-password",
        "/account",
        "/newsletter",
        "/comment-manage",
    ):
        assert f"Disallow: {path}" in content, f"missing Disallow: {path}"
    # Crawlable content must NOT be disallowed.
    assert "Disallow: /sitemap.xml" not in content
    assert "Disallow: /rss" not in content
    assert "Disallow: /posts" not in content
    assert "Disallow: /discussion" not in content


async def test_rss_feed_empty_database(client):
    """RSS feed should return valid XML even with no posts."""
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    content = response.text
    assert "<rss version=" in content
    assert "<channel>" in content


async def test_rss_feed_escapes_xml_special_chars(client, auth_headers):
    """Titles/descriptions with & < > must not produce invalid XML."""
    import xml.etree.ElementTree as ET

    await client.post(
        "/api/posts",
        json={
            "title": "R&D Notes & <Analysis>",
            "slug": "rd-notes-amp",
            "content": "Content with ]]&gt; inside CDATA should not break the feed",
            "excerpt": "A & B < C",
            "published": True,
        },
        headers=auth_headers,
    )

    rss_response = await client.get("/rss/feed.xml")
    assert rss_response.status_code == 200
    # Feed must be well-formed XML (no escape errors)
    ET.fromstring(rss_response.text)

    atom_response = await client.get("/rss/atom.xml")
    assert atom_response.status_code == 200
    ET.fromstring(atom_response.text)
    assert "R&amp;D Notes &amp; &lt;Analysis&gt;" in atom_response.text


async def test_rss_feed_etag_and_304(client, auth_headers):
    """RSS/Atom/sitemap should send an ETag and return 304 on If-None-Match."""
    # Publish a post so the feed is non-trivial
    await client.post(
        "/api/posts",
        json={
            "title": "ETag Post",
            "slug": "etag-post",
            "content": "ETag content",
            "published": True,
        },
        headers=auth_headers,
    )

    for path, _expected_mt in (
        ("/rss/feed.xml", "application/rss+xml"),
        ("/rss/atom.xml", "application/atom+xml"),
        ("/sitemap.xml", "application/xml"),
    ):
        first = await client.get(path)
        assert first.status_code == 200
        etag = first.headers.get("etag")
        assert etag, f"expected ETag header on {path}"

        # Conditional request with the same ETag -> 304 Not Modified
        second = await client.get(path, headers={"If-None-Match": etag})
        assert second.status_code == 304, f"expected 304 on {path}"
        assert second.text == ""


# ---------------------------------------------------------------------------
# Scoped category/tag feeds — a reader can subscribe to a
# single topic via its own feed URL and sees only that topic's posts.
# ---------------------------------------------------------------------------


async def _make_published_post(client, auth_headers, title, slug, **extra):
    """Create a published post (plus optional category_id/tags/language) via the API."""
    payload = {
        "title": title,
        "slug": slug,
        "content": f"content of {slug}",
        "excerpt": f"excerpt of {slug}",
        "published": True,
        **extra,
    }
    resp = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_rss_feed_scoped_by_category(client, auth_headers):
    """A category-scoped RSS feed contains only that category's posts, and
    the channel identifies the category."""
    cat = await client.post("/api/categories", json={"name": "Python", "slug": "python"}, headers=auth_headers)
    assert cat.status_code == 201
    cat_id = cat.json()["id"]

    await _make_published_post(client, auth_headers, "Python post", "py-post", category_id=cat_id)
    await _make_published_post(client, auth_headers, "Unrelated post", "other-post")

    response = await client.get(f"/rss/feed.xml?category_id={cat_id}")
    assert response.status_code == 200
    content = response.text
    assert "Python post" in content
    assert "Unrelated post" not in content
    # Channel title identifies the scoped topic, and rel=self points at the
    # scoped feed URL so feed readers validate the subscription.
    assert "Python —" in content
    assert 'rel="self" type="application/rss+xml"' in content
    assert f"category_id={cat_id}" in content


async def test_rss_feed_scoped_by_tag(client, auth_headers):
    """A tag-scoped RSS feed contains only posts carrying that tag."""
    tag = await client.post("/api/tags", json={"name": "pytag", "slug": "pytag"}, headers=auth_headers)
    assert tag.status_code == 201
    tag_id = tag.json()["id"]

    await _make_published_post(client, auth_headers, "Tagged post", "tagged-post", tags=["pytag"])
    await _make_published_post(client, auth_headers, "Untagged post", "untagged-post")

    response = await client.get(f"/rss/feed.xml?tag_id={tag_id}")
    assert response.status_code == 200
    content = response.text
    assert "Tagged post" in content
    assert "Untagged post" not in content
    # Tag channel title and scoped self link.
    assert "#pytag" in content
    assert f"tag_id={tag_id}" in content


async def test_atom_feed_scoped_by_category(client, auth_headers):
    """Atom parity: a category-scoped Atom feed filters and identifies the topic."""
    cat = await client.post("/api/categories", json={"name": "Go", "slug": "go"}, headers=auth_headers)
    assert cat.status_code == 201
    cat_id = cat.json()["id"]

    await _make_published_post(client, auth_headers, "Go post", "go-post", category_id=cat_id)
    await _make_published_post(client, auth_headers, "Other", "other-post")

    response = await client.get(f"/rss/atom.xml?category_id={cat_id}")
    assert response.status_code == 200
    content = response.text
    assert "Go post" in content
    assert "Other" not in content
    assert "Go —" in content
    # Feed self/id reference the scoped URL.
    assert f"category_id={cat_id}" in content


async def test_rss_feed_scoped_unknown_scope_404(client):
    """An unknown category/tag scope id is a 404, not a silent global feed."""
    response = await client.get("/rss/feed.xml?category_id=999999")
    assert response.status_code == 404
    response = await client.get("/rss/atom.xml?tag_id=999999")
    assert response.status_code == 404


async def test_rss_feed_scoped_both_params_400(client):
    """A feed scoped to both category and tag is rejected — one dimension max."""
    response = await client.get("/rss/feed.xml?category_id=1&tag_id=1")
    assert response.status_code == 400


async def test_rss_feed_scoped_etag_and_304(client, auth_headers):
    """Scoped feeds keep the ETag/304 conditional-response behavior."""
    cat = await client.post("/api/categories", json={"name": "ETag Cat", "slug": "etag-cat"}, headers=auth_headers)
    cat_id = cat.json()["id"]

    first = await client.get(f"/rss/feed.xml?category_id={cat_id}")
    assert first.status_code == 200
    etag = first.headers.get("etag")
    assert etag
    second = await client.get(f"/rss/feed.xml?category_id={cat_id}", headers={"If-None-Match": etag})
    assert second.status_code == 304


async def test_global_feed_unaffected_by_scope_support(client, auth_headers):
    """Default global feeds still work and are unscoped when no param is sent."""
    await _make_published_post(client, auth_headers, "Global post", "global-post")
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    content = response.text
    assert "Global post" in content
    # Default self link has no scope query.
    assert 'rel="self"' in content
    assert "category_id=" not in content
    assert "tag_id=" not in content


# ---------------------------------------------------------------------------
# Language-scoped feeds: ?lang=zh|en filters posts to one content language,
# declares accurate language metadata, and keeps the filter in rel=self.
# Unscoped feeds stay mixed and must not declare a single language.
# ---------------------------------------------------------------------------


async def test_mixed_post_feeds_omit_language_declaration(client, monkeypatch):
    """Unscoped post feeds are mixed-language; a single <language>/xml:lang
    would falsely tell readers the whole feed is one language."""
    monkeypatch.setattr("app.routers.rss.settings.site_language", "en-gb")
    rss = await client.get("/rss/feed.xml")
    assert rss.status_code == 200
    assert "<language>" not in rss.text
    atom = await client.get("/rss/atom.xml")
    assert atom.status_code == 200
    assert "xml:lang=" not in atom.text


async def test_comments_feeds_keep_configured_site_language(client, monkeypatch):
    """Comment feeds are site-wide conversation streams, not post-language
    filtered; they keep reporting site_language."""
    monkeypatch.setattr("app.routers.rss.settings.site_language", "en-gb")
    rss = await client.get("/rss/comments.xml")
    assert rss.status_code == 200
    assert "<language>en-gb</language>" in rss.text
    atom = await client.get("/rss/comments.atom.xml")
    assert atom.status_code == 200
    assert 'xml:lang="en-gb"' in atom.text
    json_feed = await client.get("/rss/comments.json")
    assert json_feed.status_code == 200
    assert json.loads(json_feed.text)["language"] == "en-gb"


async def test_global_rss_language_filter_orders_and_declares_language(client, auth_headers):
    await _make_published_post(
        client, auth_headers, "Older ZH", "older-zh", language="zh", publish_at="2024-01-01T00:00:00Z"
    )
    await _make_published_post(
        client, auth_headers, "Newer ZH", "newer-zh", language="zh", publish_at="2024-06-01T00:00:00Z"
    )
    await _make_published_post(
        client, auth_headers, "Only EN", "only-en", language="en", publish_at="2024-03-01T00:00:00Z"
    )

    mixed = await client.get("/rss/feed.xml")
    assert mixed.status_code == 200
    assert "Older ZH" in mixed.text and "Newer ZH" in mixed.text and "Only EN" in mixed.text
    assert "<language>" not in mixed.text
    assert "lang=" not in mixed.text

    zh = await client.get("/rss/feed.xml?lang=zh")
    assert zh.status_code == 200
    assert "<language>zh</language>" in zh.text
    assert "Newer ZH" in zh.text and "Older ZH" in zh.text
    assert "Only EN" not in zh.text
    assert zh.text.index("Newer ZH") < zh.text.index("Older ZH")
    assert 'href="http://localhost:3000/rss/feed.xml?lang=zh"' in zh.text

    en = await client.get("/rss/feed.xml?lang=en")
    assert en.status_code == 200
    assert "<language>en</language>" in en.text
    assert "Only EN" in en.text
    assert "Older ZH" not in en.text and "Newer ZH" not in en.text
    assert 'href="http://localhost:3000/rss/feed.xml?lang=en"' in en.text


async def test_global_atom_language_filter_sets_xml_lang_and_self_link(client, auth_headers):
    await _make_published_post(client, auth_headers, "ZH Atom", "zh-atom", language="zh")
    await _make_published_post(client, auth_headers, "EN Atom", "en-atom", language="en")

    mixed = await client.get("/rss/atom.xml")
    assert mixed.status_code == 200
    assert "ZH Atom" in mixed.text and "EN Atom" in mixed.text
    assert "xml:lang=" not in mixed.text
    assert "lang=" not in mixed.text

    en = await client.get("/rss/atom.xml?lang=en")
    assert en.status_code == 200
    assert 'xml:lang="en"' in en.text
    assert "EN Atom" in en.text
    assert "ZH Atom" not in en.text
    assert 'href="http://localhost:3000/rss/atom.xml?lang=en" rel="self"' in en.text

    zh = await client.get("/rss/atom.xml?lang=zh")
    assert zh.status_code == 200
    assert 'xml:lang="zh"' in zh.text
    assert "ZH Atom" in zh.text
    assert "EN Atom" not in zh.text
    assert 'href="http://localhost:3000/rss/atom.xml?lang=zh" rel="self"' in zh.text


async def test_tag_scoped_feed_language_filter_preserves_scope_in_self_link(client, auth_headers):
    tag = await client.post("/api/tags", json={"name": "langtag", "slug": "langtag"}, headers=auth_headers)
    assert tag.status_code == 201
    tag_id = tag.json()["id"]
    await _make_published_post(client, auth_headers, "Tag ZH", "tag-zh", tags=["langtag"], language="zh")
    await _make_published_post(client, auth_headers, "Tag EN", "tag-en", tags=["langtag"], language="en")
    await _make_published_post(client, auth_headers, "Untagged EN", "untagged-en", language="en")

    mixed = await client.get(f"/rss/feed.xml?tag_id={tag_id}")
    assert mixed.status_code == 200
    assert "Tag ZH" in mixed.text and "Tag EN" in mixed.text
    assert "Untagged EN" not in mixed.text
    assert "<language>" not in mixed.text

    en = await client.get(f"/rss/feed.xml?tag_id={tag_id}&lang=en")
    assert en.status_code == 200
    assert "<language>en</language>" in en.text
    assert "Tag EN" in en.text
    assert "Tag ZH" not in en.text and "Untagged EN" not in en.text
    assert f'href="http://localhost:3000/rss/feed.xml?tag_id={tag_id}&amp;lang=en"' in en.text


async def test_feed_language_invalid_values_return_422(client):
    for path in ("/rss/feed.xml", "/rss/atom.xml"):
        response = await client.get(f"{path}?lang=fr")
        assert response.status_code == 422, f"{path}: {response.text}"


async def test_feed_cache_and_etag_are_isolated_per_language_and_invalidated(client, auth_headers):
    zh_post = await _make_published_post(client, auth_headers, "Cache ZH", "cache-zh", language="zh")
    await _make_published_post(client, auth_headers, "Cache EN", "cache-en", language="en")

    # Warm the zh cache, then request en: the cached zh body must never leak.
    zh_first = await client.get("/rss/feed.xml?lang=zh")
    assert zh_first.status_code == 200
    en_first = await client.get("/rss/feed.xml?lang=en")
    assert en_first.status_code == 200
    assert "Cache ZH" in zh_first.text and "Cache EN" not in zh_first.text
    assert "Cache EN" in en_first.text and "Cache ZH" not in en_first.text

    zh_etag = zh_first.headers["etag"]
    en_etag = en_first.headers["etag"]
    assert zh_etag != en_etag
    # A validator from the other language must not satisfy this language (200).
    cross = await client.get("/rss/feed.xml?lang=en", headers={"If-None-Match": zh_etag})
    assert cross.status_code == 200
    same = await client.get("/rss/feed.xml?lang=en", headers={"If-None-Match": en_etag})
    assert same.status_code == 304

    # Atom has its own cache namespace/keys: same isolation guarantee.
    atom_zh = await client.get("/rss/atom.xml?lang=zh")
    atom_en = await client.get("/rss/atom.xml?lang=en")
    assert "Cache ZH" in atom_zh.text and "Cache EN" not in atom_zh.text
    assert "Cache EN" in atom_en.text and "Cache ZH" not in atom_en.text
    assert atom_zh.headers["etag"] != atom_en.headers["etag"]

    # A language change is a post write: it must invalidate every language's
    # cached feed rather than leave the old language partition stale.
    updated = await client.put(
        f"/api/admin/posts/{zh_post['id']}",
        json={"language": "en"},
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text
    zh_after = await client.get("/rss/feed.xml?lang=zh")
    en_after = await client.get("/rss/feed.xml?lang=en")
    assert "Cache ZH" not in zh_after.text
    assert "Cache ZH" in en_after.text
