"""Admin content-health audit.

A bounded, deterministic, offline scan over the already-stored content tables
and the local uploads directory. It never performs outbound network requests:
external links are ignored, and only configured same-origin links to posts,
pages, and series are checked. Every finding is an admin-only payload; the
public read routes are untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

import markdown
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app import models, schemas
from app.core.config import settings
from app.media.media_metadata import parse_media_original_path
from app.media.media_paths import STATIC_DIR, UPLOAD_URL_RE, upload_reference_key, upload_reference_key_from_url
from app.repositories._base import utc_now_naive

STALE_DRAFT_DAYS = 30
DEFAULT_FINDING_LIMIT = 50
MAX_FINDING_LIMIT = 100

_COLLECTIONS: dict[str, Literal["post", "page", "series"]] = {
    "posts": "post",
    "pages": "page",
    "series": "series",
}
_KIND_COLLECTION = {"post": "posts", "page": "pages", "series": "series"}
_MARKDOWN_EXTENSIONS = ["fenced_code", "tables"]


@dataclass(frozen=True, slots=True)
class _ContentSource:
    kind: Literal["post", "page"]
    id: int
    title: str
    slug: str
    content: str
    cover_image: str | None


class _RefHTMLParser(HTMLParser):
    """Collect rendered link hrefs and image src/alt pairs from markdown HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.images: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a":
            href = values.get("href")
            if href:
                self.links.append(href)
        elif tag == "img":
            src = values.get("src")
            if src:
                self.images.append((src, values.get("alt") or ""))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)


def _site_origin() -> str:
    parsed = urlsplit(settings.site_url)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def normalize_internal_path(href: str, site_origin: str) -> str | None:
    """Return a root-relative path for same-origin links, or None.

    Fragments (``#section``), protocol-relative URLs (``//host``), non-http(s)
    schemes (``mailto:``, ``javascript:``), external origins, and relative
    document URLs are ignored so they never become false positives.
    """
    raw = href.strip()
    if not raw or raw.startswith("#") or raw.startswith("//"):
        return None
    parsed = urlsplit(raw)
    if parsed.scheme:
        if parsed.scheme.lower() not in ("http", "https"):
            return None
        origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        if not site_origin or origin != site_origin:
            return None
    if not parsed.path.startswith("/"):
        return None
    path = unquote(parsed.path)
    if "\x00" in path or "\\" in path:
        return None
    if path != "/":
        path = path.rstrip("/")
    return path


def parse_internal_target(path: str) -> tuple[Literal["post", "page", "series"], str] | None:
    """Split a canonical ``/posts/{slug}``, ``/pages/{slug}``, ``/series/{slug}`` path."""
    parts = path.lstrip("/").split("/")
    if len(parts) != 2:
        return None
    collection, segment = parts
    kind = _COLLECTIONS.get(collection)
    if kind is None or not segment:
        return None
    return kind, segment


def parse_markdown_refs(
    content: str, parser: markdown.Markdown | None = None
) -> tuple[list[str], list[tuple[str, str]]]:
    """Extract link hrefs and (src, alt) images from markdown without network I/O.

    Markdown is rendered locally (the same library used by the backend export
    pipeline) and the resulting HTML is walked with HTMLParser: inline links,
    reference links, titles/angle-bracket destinations, fenced/inline code
    exclusion, and raw HTML anchors/images all behave consistently.
    """
    md = parser or markdown.Markdown(extensions=_MARKDOWN_EXTENSIONS)
    html = md.reset().convert(content)
    collector = _RefHTMLParser()
    collector.feed(html)
    collector.close()
    return collector.links, collector.images


def _visible_post(published: bool | None, publish_at: datetime | None, now: datetime) -> bool:
    if not published:
        return False
    if publish_at is None:
        return True
    if publish_at.tzinfo is not None:
        publish_at = publish_at.astimezone(UTC).replace(tzinfo=None)
    return publish_at <= now


def _missing_upload_urls(urls: set[str], uploads_root: Path) -> set[str]:
    missing: set[str] = set()
    for url in urls:
        year, month, filename = url.removeprefix("/static/uploads/").split("/")
        if not (uploads_root / year / month / filename).is_file():
            missing.add(url)
    return missing


def _scan_unreferenced_uploads(
    uploads_root: Path, referenced_urls: set[str]
) -> list[schemas.ContentHealthUnreferencedUpload]:
    """Filesystem walk for unreferenced uploads (runs in a worker thread)."""
    unreferenced: list[schemas.ContentHealthUnreferencedUpload] = []
    if not uploads_root.is_dir():
        return unreferenced
    for year_dir in sorted(uploads_root.iterdir(), key=lambda path: path.name):
        if not year_dir.is_dir():
            continue
        for month_dir in sorted(year_dir.iterdir(), key=lambda path: path.name):
            if not month_dir.is_dir():
                continue
            for path in sorted(month_dir.iterdir(), key=lambda item: item.name):
                if path.is_symlink() or not path.is_file():
                    continue
                # Only canonical originals are uploads: skip hidden/temp files
                # and generated responsive derivatives, which are managed with
                # their original and never listed in the media library.
                if parse_media_original_path(year_dir.name, month_dir.name, path.name) is None:
                    continue
                url = f"/static/uploads/{year_dir.name}/{month_dir.name}/{path.name}"
                if upload_reference_key(year_dir.name, month_dir.name, path.name) not in referenced_urls:
                    unreferenced.append(schemas.ContentHealthUnreferencedUpload(url=url, filename=path.name))
    unreferenced.sort(key=lambda item: item.url)
    return unreferenced


def _normalize_datetime(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _uploaded_urls(content: str | None, cover_image: str | None = None) -> set[str]:
    text = " ".join(part for part in (content, cover_image) if part)
    return {f"/static/uploads/{year}/{month}/{filename}" for year, month, filename in UPLOAD_URL_RE.findall(text)}


class _LinkResolver:
    """Resolve markdown internal targets against live rows + slug redirects."""

    def __init__(
        self,
        *,
        posts_by_slug: dict[str, tuple[int, bool]],
        posts_by_id: dict[int, bool],
        pages_by_slug: dict[str, tuple[int, bool]],
        series_by_slug: dict[str, int],
        redirect_map: dict[tuple[str, str], models.SlugRedirect],
    ) -> None:
        self.posts_by_slug = posts_by_slug
        self.posts_by_id = posts_by_id
        self.pages_by_slug = pages_by_slug
        self.series_by_slug = series_by_slug
        self.redirect_map = redirect_map

    def _lookup_entity(self, kind: str, segment: str) -> tuple[int, bool] | None:
        if kind == "post":
            if len(segment) <= 15 and segment.isdigit() and segment.isascii():
                post_id = int(segment)
                if post_id in self.posts_by_id:
                    return post_id, self.posts_by_id[post_id]
            return self.posts_by_slug.get(segment)
        if kind == "page":
            return self.pages_by_slug.get(segment)
        if kind == "series":
            series_id = self.series_by_slug.get(segment)
            return (series_id, True) if series_id is not None else None
        return None

    def resolve(self, kind: Literal["post", "page", "series"], segment: str) -> Literal["ok", "missing", "unpublished"]:
        # A numeric post segment is tried as an id first, then falls back to a
        # slug lookup — matching routers/posts.py's public resolution order.
        if kind == "post" and len(segment) <= 15 and segment.isdigit() and segment.isascii():
            post_id = int(segment)
            if post_id in self.posts_by_id:
                return "ok" if self.posts_by_id[post_id] else "unpublished"
        direct = self._lookup_entity(kind, segment)
        if direct is not None:
            _, visible = direct
            return "ok" if visible else "unpublished"
        redirect = self.redirect_map.get((kind, segment))
        if redirect is not None and redirect.new_slug and redirect.new_slug != segment:
            target = self._lookup_entity(kind, redirect.new_slug)
            if target is not None:
                _, visible = target
                return "ok" if visible else "unpublished"
            return "missing"
        return "missing"


async def scan_content_health(
    db: AsyncSession,
    *,
    limit: int = DEFAULT_FINDING_LIMIT,
    now: datetime | None = None,
    static_dir: Path | None = None,
) -> schemas.ContentHealthReport:
    """Build the bounded content-health report. Pure local DB/filesystem reads."""
    effective_limit = max(1, min(limit, MAX_FINDING_LIMIT))
    current = _normalize_datetime(now) if now is not None else utc_now_naive()
    site_origin = _site_origin()

    post_rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.Post.content,
                models.Post.cover_image,
                models.Post.published,
                models.Post.publish_at,
                models.Post.updated_at,
                models.Post.created_at,
            ).order_by(models.Post.id)
        )
    ).all()
    page_rows = (
        await db.execute(
            select(
                models.Page.id,
                models.Page.title,
                models.Page.slug,
                models.Page.content,
                models.Page.published,
                models.Page.updated_at,
                models.Page.created_at,
            ).order_by(models.Page.id)
        )
    ).all()
    series_rows = (await db.execute(select(models.Series.id, models.Series.slug).order_by(models.Series.id))).all()
    redirect_rows = list(
        (
            await db.execute(
                select(models.SlugRedirect).order_by(
                    models.SlugRedirect.kind, models.SlugRedirect.old_slug, models.SlugRedirect.id
                )
            )
        ).scalars()
    )

    posts_by_slug: dict[str, tuple[int, bool]] = {}
    posts_by_id: dict[int, bool] = {}
    for post_id, _title, slug, _content, _cover, published, publish_at, _updated, _created in post_rows:
        visible = _visible_post(published, publish_at, current)
        posts_by_slug[slug] = (post_id, visible)
        posts_by_id[post_id] = visible
    pages_by_slug: dict[str, tuple[int, bool]] = {
        slug: (page_id, bool(published)) for page_id, _title, slug, _content, published, _updated, _created in page_rows
    }
    series_by_slug = {slug: series_id for series_id, slug in series_rows}
    redirect_map = {(row.kind, row.old_slug): row for row in redirect_rows if row.enabled}

    sources: list[_ContentSource] = [
        _ContentSource(
            kind="post",
            id=post_id,
            title=title,
            slug=slug,
            content=content or "",
            cover_image=cover_image,
        )
        for post_id, title, slug, content, cover_image, _published, _publish_at, _updated, _created in post_rows
    ]
    sources.extend(
        _ContentSource(kind="page", id=page_id, title=title, slug=slug, content=content or "", cover_image=None)
        for page_id, title, slug, content, _published, _updated, _created in page_rows
    )

    resolver = _LinkResolver(
        posts_by_slug=posts_by_slug,
        posts_by_id=posts_by_id,
        pages_by_slug=pages_by_slug,
        series_by_slug=series_by_slug,
        redirect_map=redirect_map,
    )
    markdown_parser = markdown.Markdown(extensions=_MARKDOWN_EXTENSIONS)

    broken_links: list[schemas.ContentHealthBrokenLink] = []
    missing_media: list[schemas.ContentHealthMissingMedia] = []
    missing_alt_text: list[schemas.ContentHealthMissingAlt] = []
    referenced_urls: set[str] = set()
    source_media_urls: list[tuple[_ContentSource, list[str]]] = []
    uploads_root = (static_dir or STATIC_DIR) / "uploads"

    for source in sources:
        links, images = parse_markdown_refs(source.content, markdown_parser)
        broken_targets: set[tuple[str, Literal["missing", "unpublished"]]] = set()
        for href in links:
            path = normalize_internal_path(href, site_origin)
            if path is None:
                continue
            parsed = parse_internal_target(path)
            if parsed is None:
                continue
            kind, segment = parsed
            outcome = resolver.resolve(kind, segment)
            if outcome == "ok":
                continue
            target = f"/{_KIND_COLLECTION[kind]}/{segment}"
            broken_targets.add((target, outcome))
        for target, reason in sorted(broken_targets):
            broken_links.append(
                schemas.ContentHealthBrokenLink(
                    source_kind=source.kind,
                    source_id=source.id,
                    source_title=source.title,
                    source_slug=source.slug,
                    target=target,
                    reason=reason,
                )
            )

        missing_srcs: set[str] = set()
        for src, alt in images:
            cleaned = src.strip()
            if cleaned and not alt.strip():
                missing_srcs.add(cleaned)
        for src in sorted(missing_srcs):
            missing_alt_text.append(
                schemas.ContentHealthMissingAlt(
                    source_kind=source.kind,
                    source_id=source.id,
                    source_title=source.title,
                    source_slug=source.slug,
                    src=src,
                )
            )

        source_urls = _uploaded_urls(source.content, source.cover_image)
        referenced_urls.update(source_urls)
        source_media_urls.append((source, sorted(source_urls)))

    # Comments render markdown and appear in feeds just like posts, so an upload
    # embedded there is referenced too (the media delete/cleanup guards treat it
    # as used); don't report it as an unreferenced original.
    comment_rows = (await db.execute(select(models.Comment.content))).all()
    for (content,) in comment_rows:
        if content:
            referenced_urls.update(_uploaded_urls(content))

    # Post templates embed Markdown uploads just like posts/pages; the media
    # guards already protect them, so content health must agree.
    template_rows = (await db.execute(select(models.PostTemplate.body))).all()
    for (body,) in template_rows:
        if body:
            referenced_urls.update(_uploaded_urls(body))

    missing_urls = await run_in_threadpool(_missing_upload_urls, referenced_urls, uploads_root)
    for source, urls in source_media_urls:
        for url in urls:
            if url not in missing_urls:
                continue
            missing_media.append(
                schemas.ContentHealthMissingMedia(
                    source_kind=source.kind,
                    source_id=source.id,
                    source_title=source.title,
                    source_slug=source.slug,
                    url=url,
                )
            )

    referenced_keys = {upload_reference_key_from_url(url) for url in referenced_urls}
    unreferenced_uploads = await run_in_threadpool(_scan_unreferenced_uploads, uploads_root, referenced_keys)

    cutoff = current - timedelta(days=STALE_DRAFT_DAYS)
    stale_drafts: list[schemas.ContentHealthStaleDraft] = []
    for post_id, title, slug, _content, _cover, published, _publish_at, updated_at, created_at in post_rows:
        if published:
            continue
        last_activity = updated_at or created_at
        if last_activity is None:
            continue
        last_activity = _normalize_datetime(last_activity)
        if last_activity < cutoff:
            stale_drafts.append(
                schemas.ContentHealthStaleDraft(
                    post_id=post_id,
                    title=title,
                    slug=slug,
                    last_updated_at=last_activity,
                    age_days=max(0, (current - last_activity).days),
                )
            )
    stale_drafts.sort(key=lambda item: (item.last_updated_at, item.post_id))

    stale_page_drafts: list[schemas.ContentHealthStalePageDraft] = []
    for page_id, title, slug, _content, published, updated_at, created_at in page_rows:
        if published:
            continue
        last_activity = updated_at or created_at
        if last_activity is None:
            continue
        last_activity = _normalize_datetime(last_activity)
        if last_activity < cutoff:
            stale_page_drafts.append(
                schemas.ContentHealthStalePageDraft(
                    page_id=page_id,
                    title=title,
                    slug=slug,
                    last_updated_at=last_activity,
                    age_days=max(0, (current - last_activity).days),
                )
            )
    stale_page_drafts.sort(key=lambda item: (item.last_updated_at, item.page_id))

    live_entities: dict[str, dict[str, tuple[int, bool]]] = {
        "post": posts_by_slug,
        "page": pages_by_slug,
        "series": {slug: (series_id, True) for slug, series_id in series_by_slug.items()},
    }
    invalid_redirects: list[schemas.ContentHealthInvalidRedirect] = []
    for row in redirect_rows:
        if not row.enabled:
            continue
        kind_entities = live_entities.get(row.kind)
        target_entity = kind_entities.get(row.new_slug) if kind_entities is not None else None
        target_id = target_entity[0] if target_entity is not None else None
        reason: Literal["self_loop", "shadowed", "chain", "target_missing", "target_unpublished"] | None = None
        if row.old_slug == row.new_slug or not row.new_slug:
            reason = "self_loop"
        elif kind_entities is not None and row.old_slug in kind_entities:
            reason = "shadowed"
            target_id = kind_entities[row.old_slug][0]
        elif (row.kind, row.new_slug) in redirect_map:
            reason = "chain"
        elif kind_entities is None or target_entity is None:
            reason = "target_missing"
        elif not target_entity[1]:
            reason = "target_unpublished"
        if reason is None:
            continue
        plural = _KIND_COLLECTION.get(row.kind, row.kind)
        invalid_redirects.append(
            schemas.ContentHealthInvalidRedirect(
                id=row.id,
                kind=row.kind,
                old_slug=row.old_slug,
                new_slug=row.new_slug,
                target=f"/{plural}/{row.new_slug}",
                reason=reason,
                target_id=target_id,
            )
        )

    broken_links.sort(key=lambda item: (item.source_kind, item.source_id, item.target))
    missing_media.sort(key=lambda item: (item.source_kind, item.source_id, item.url))
    missing_alt_text.sort(key=lambda item: (item.source_kind, item.source_id, item.src))
    invalid_redirects.sort(key=lambda item: (item.kind, item.old_slug, item.id))

    summary = schemas.ContentHealthSummary(
        broken_links=len(broken_links),
        missing_media=len(missing_media),
        missing_alt_text=len(missing_alt_text),
        unreferenced_uploads=len(unreferenced_uploads),
        stale_drafts=len(stale_drafts),
        stale_page_drafts=len(stale_page_drafts),
        invalid_redirects=len(invalid_redirects),
        total=(
            len(broken_links)
            + len(missing_media)
            + len(missing_alt_text)
            + len(unreferenced_uploads)
            + len(stale_drafts)
            + len(stale_page_drafts)
            + len(invalid_redirects)
        ),
    )
    return schemas.ContentHealthReport(
        summary=summary,
        limits=schemas.ContentHealthLimits(
            finding_limit=effective_limit,
            stale_draft_days=STALE_DRAFT_DAYS,
        ),
        broken_links=broken_links[:effective_limit],
        missing_media=missing_media[:effective_limit],
        missing_alt_text=missing_alt_text[:effective_limit],
        unreferenced_uploads=unreferenced_uploads[:effective_limit],
        stale_drafts=stale_drafts[:effective_limit],
        stale_page_drafts=stale_page_drafts[:effective_limit],
        invalid_redirects=invalid_redirects[:effective_limit],
    )
