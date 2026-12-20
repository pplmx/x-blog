"""Agent-facing public surfaces: llms.txt, post Markdown, and read-only MCP.

Everything here is public, read-only, and limited to the same published-post
visibility rules as the HTML site. The MCP endpoint speaks stateless JSON-RPC
over the Streamable HTTP transport (POST returns application/json; no SSE
stream or session is required), exposing only search/read tools.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, observability, shared_cache
from app.conditional import conditional_response
from app.config import SUPPORTED_CONTENT_LANGUAGES, ContentLanguage, settings
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, limiter
from app.repositories import series as series_repository
from app.services import authors as authors_service
from app.services import categories as categories_service
from app.services import posts as posts_service
from app.services import publication_manifest as manifest_service
from app.services import search as search_service
from app.services import series as series_service
from app.services import tags as tags_service
from app.services.search import _has_cjk

router = APIRouter(tags=["agent"])

LLMS_POST_PAGE = 500
LATEST_MCP_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_MCP_PROTOCOL_VERSIONS = (LATEST_MCP_PROTOCOL_VERSION, "2025-03-26", "2024-11-05")
MAX_MCP_QUERY_TERMS = 10


def _site_url() -> str:
    return settings.site_url.rstrip("/")


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split())


def _md_text(text: str) -> str:
    """Keep titles/excerpts from breaking a Markdown list item."""
    return _one_line(text).replace("[", "\\[").replace("]", "\\]")


def _public_post_url(post: models.Post) -> str:
    return f"{_site_url()}/posts/{post.slug}"


def _public_page_url(page: models.Page) -> str:
    return f"{_site_url()}/pages/{page.slug}"


def _post_excerpt(post: models.Post, fallback_limit: int = 180) -> str:
    excerpt = _one_line(post.excerpt)
    if excerpt:
        return excerpt[:fallback_limit]
    raw = _one_line(post.content)
    return raw[:fallback_limit]


def _post_metadata(post: models.Post) -> dict[str, Any]:
    published = post.publish_at or post.created_at
    author = post.author
    author_payload = (
        {
            "id": author.id,
            "display_name": author.display_name,
            "url": f"{_site_url()}/authors/{author.id}",
        }
        if author is not None and author.display_name
        else None
    )
    return {
        "title": post.title,
        "slug": post.slug,
        "language": post.language,
        "url": _public_post_url(post),
        "published_at": published.isoformat() if published else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
        "excerpt": post.excerpt,
        "category": post.category.name if post.category else None,
        "tags": sorted(tag.name for tag in post.tags),
        "series": post.series.title if post.series else None,
        "author": author_payload,
    }


def _page_metadata(page: models.Page) -> dict[str, Any]:
    return {
        "title": page.title,
        "slug": page.slug,
        "language": page.language,
        "url": _public_page_url(page),
        "updated_at": page.updated_at.isoformat() if page.updated_at else None,
    }


async def _get_public_page(db: AsyncSession, slug: str) -> models.Page | None:
    result = await db.execute(select(models.Page).where(models.Page.slug == slug, models.Page.published.is_(True)))
    return result.scalar_one_or_none()


async def _public_pages(
    db: AsyncSession,
    language: ContentLanguage | None = None,
) -> list[models.Page]:
    stmt = select(models.Page).where(models.Page.published.is_(True))
    if language:
        stmt = stmt.where(models.Page.language == language)
    result = await db.execute(stmt.order_by(models.Page.title.asc(), models.Page.id.asc()))
    return list(result.scalars().all())


async def _all_public_posts(db: AsyncSession) -> list[models.Post]:
    posts: list[models.Post] = []
    offset = 0
    while True:
        page, _ = await posts_service.get_posts(
            db,
            skip=offset,
            limit=LLMS_POST_PAGE,
            published=True,
            pinned_first=False,
        )
        posts.extend(page)
        offset += len(page)
        if len(page) < LLMS_POST_PAGE:
            return posts


def _render_llms_txt(
    posts: list[models.Post],
    pages: list[models.Page],
    series: list[models.Series],
    counts: dict[int, int],
) -> str:
    site_url = _site_url()
    site_title = settings.site_title or "X-Blog"
    description = _one_line(settings.site_description)
    lines = [f"# {site_title}", "", f"> {description}", ""]

    lines.append("## Posts")
    lines.append("")
    if posts:
        for post in posts:
            excerpt = _post_excerpt(post)
            suffix = f" — {_md_text(excerpt)}" if excerpt else ""
            lines.append(f"- [{_md_text(post.title)}]({_public_post_url(post)}) [{post.language}]{suffix}")
    else:
        lines.append("No published posts yet.")
    lines.append("")

    lines.append("## Pages")
    lines.append("")
    if pages:
        for page in pages:
            lines.append(f"- [{_md_text(page.title)}]({_public_page_url(page)}) [{page.language}]")
    else:
        lines.append("No published pages yet.")
    lines.append("")

    lines.append("## Series")
    lines.append("")
    if series:
        for item in series:
            count = counts.get(item.id, 0)
            desc = _one_line(item.description)
            suffix = f" — {_md_text(desc)}" if desc else ""
            lines.append(f"- [{_md_text(item.title)}]({site_url}/series/{item.slug}) ({count} posts){suffix}")
    else:
        lines.append("No published series yet.")
    lines.append("")

    lines.extend(
        [
            "## Agent resources",
            "",
            f"- [RSS feed]({site_url}/rss/feed.xml)",
            f"- [Atom feed]({site_url}/rss/atom.xml)",
            f"- [JSON Feed]({site_url}/rss/feed.json)",
            f"- [Discussion JSON Feed]({site_url}/rss/comments.json)",
            f"- [Sitemap]({site_url}/sitemap.xml)",
            f"- Per-post Markdown: {site_url}/posts/{{slug}}.md (raw API: {site_url}/api/posts/{{slug}}/markdown)",
            f"- Per-page Markdown: {site_url}/pages/{{slug}}.md (raw API: {site_url}/api/pages/{{slug}}/markdown)",
            f"- Read-only MCP server (Streamable HTTP): {site_url}/mcp",
            "",
            "MCP tools: `search_posts`, `get_post`, `get_post_manifest`, `list_posts`, "
            "`list_series`, `list_categories`, `list_tags`, `list_authors`, `list_archive`, "
            "`list_pages`, `get_page`, `get_site_info`. All content is public and read-only.",
            "",
        ]
    )
    return "\n".join(lines)


async def _llms_txt_response(request: Request, db: AsyncSession) -> Response:
    await posts_service.maybe_notify_due_scheduled_posts(db)
    cached = await shared_cache.get("feeds", "llms.txt")
    if cached is not None:
        return conditional_response(cached, "text/markdown; charset=utf-8", request)
    cache_version = await shared_cache.version("feeds")
    posts = await _all_public_posts(db)
    pages = await _public_pages(db)
    series = await series_repository.list_series(db)
    counts = await series_repository.visible_series_post_counts(db)
    body = _render_llms_txt(posts, pages, series, counts)
    await shared_cache.set_value("feeds", "llms.txt", body, expected_version=cache_version)
    return conditional_response(body, "text/markdown; charset=utf-8", request)


@router.get("/llms.txt")
async def get_llms_txt(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> Response:
    """Curated site index for LLM/agent consumption (llmstxt.org format)."""
    started = time.perf_counter()
    try:
        response = await _llms_txt_response(request, db)
    except Exception:
        observability.record_agent_request("llms_txt", "error", time.perf_counter() - started)
        raise
    outcome = "not_modified" if response.status_code == 304 else "ok"
    observability.record_agent_request("llms_txt", outcome, time.perf_counter() - started)
    return response


async def _post_markdown_response(request: Request, slug: str, db: AsyncSession) -> Response:
    post = await posts_service.get_post_by_slug(db, slug)
    if not post or not posts_service.is_publicly_visible(post):
        redirect_target = await posts_service.resolve_slug_redirect(db, "post", slug)
        if redirect_target:
            visible_target = await posts_service.get_post_by_slug(db, redirect_target)
            if visible_target and posts_service.is_publicly_visible(visible_target):
                raise HTTPException(
                    status_code=404,
                    detail="Post not found",
                    headers={"X-Redirect-To": f"/posts/{redirect_target}"},
                )
        raise HTTPException(status_code=404, detail="Post not found")
    response = conditional_response(post.content, "text/markdown; charset=utf-8", request)
    response.headers["Link"] = f'<{_public_post_url(post)}>; rel="canonical"'
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.get("/api/posts/{slug}/markdown")
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_post_markdown(
    request: Request,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Stored Markdown body of one publicly visible post (UTF-8, conditional GET)."""
    started = time.perf_counter()
    try:
        response = await _post_markdown_response(request, slug, db)
    except HTTPException:
        observability.record_agent_request("post_markdown", "not_found", time.perf_counter() - started)
        raise
    except Exception:
        observability.record_agent_request("post_markdown", "error", time.perf_counter() - started)
        raise
    outcome = "not_modified" if response.status_code == 304 else "ok"
    observability.record_agent_request("post_markdown", outcome, time.perf_counter() - started)
    return response


async def _page_markdown_response(request: Request, slug: str, db: AsyncSession) -> Response:
    page = await _get_public_page(db, slug)
    if not page:
        redirect_target = await series_service.resolve_slug_redirect(db, "page", slug)
        if redirect_target and await _get_public_page(db, redirect_target):
            raise HTTPException(
                status_code=404,
                detail="Page not found",
                headers={"X-Redirect-To": f"/pages/{redirect_target}"},
            )
        raise HTTPException(status_code=404, detail="Page not found")
    response = conditional_response(page.content, "text/markdown; charset=utf-8", request)
    response.headers["Link"] = f'<{_public_page_url(page)}>; rel="canonical"'
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@router.get("/api/pages/{slug}/markdown")
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_page_markdown(
    request: Request,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Stored Markdown body of one published static page (UTF-8, conditional GET)."""
    started = time.perf_counter()
    try:
        response = await _page_markdown_response(request, slug, db)
    except HTTPException:
        observability.record_agent_request("page_markdown", "not_found", time.perf_counter() - started)
        raise
    except Exception:
        observability.record_agent_request("page_markdown", "error", time.perf_counter() - started)
        raise
    outcome = "not_modified" if response.status_code == 304 else "ok"
    observability.record_agent_request("page_markdown", outcome, time.perf_counter() - started)
    return response


# ---------------------------------------------------------------------------
# Read-only MCP (JSON-RPC 2.0 over Streamable HTTP, stateless)
# ---------------------------------------------------------------------------


class SearchPostsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, Field(min_length=1, max_length=200)]
    language: ContentLanguage | None = None
    limit: Annotated[int, Field(ge=1, le=20)] = 10

    @field_validator("query", mode="before")
    @classmethod
    def strip_query(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class GetPostArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Annotated[str, Field(min_length=1, max_length=200)]

    @field_validator("slug", mode="before")
    @classmethod
    def strip_slug(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class GetPostManifestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Annotated[str, Field(min_length=1, max_length=200)]
    version: Annotated[int, Field(ge=1)] | None = None

    @field_validator("slug", mode="before")
    @classmethod
    def strip_slug(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ListPostsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: ContentLanguage | None = None
    category: Annotated[str, Field(min_length=1, max_length=50)] | None = None
    tag: Annotated[str, Field(min_length=1, max_length=50)] | None = None
    series: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    author_id: Annotated[int, Field(ge=1, le=2_147_483_647)] | None = None
    limit: Annotated[int, Field(ge=1, le=20)] = 10
    offset: Annotated[int, Field(ge=0, le=1000)] = 0

    @field_validator("category", "tag", "series", mode="before")
    @classmethod
    def strip_taxonomy_filters(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ListSeriesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListTaxonomyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: ContentLanguage | None = None


class ListAuthorsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListArchiveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: ContentLanguage | None = None


class GetPageArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Annotated[str, Field(min_length=1, max_length=200)]

    @field_validator("slug", mode="before")
    @classmethod
    def strip_slug(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ListPagesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: ContentLanguage | None = None


class GetSiteInfoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_posts",
        "description": "Search published X-Blog posts by title, excerpt, and Markdown content.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "language": {"type": "string", "enum": ["zh", "en"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
            },
        },
    },
    {
        "name": "get_post",
        "description": "Fetch one published post as Markdown with its public metadata.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["slug"],
            "properties": {
                "slug": {"type": "string", "minLength": 1, "maxLength": 200},
            },
        },
    },
    {
        "name": "get_post_manifest",
        "description": (
            "Fetch the signed publication manifest (latest by default, or a specific version) "
            "for a published post. Returns JSON with the manifest envelope; requires the "
            "publication manifest feature to be enabled."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["slug"],
            "properties": {
                "slug": {"type": "string", "minLength": 1, "maxLength": 200},
                "version": {"type": "integer", "minimum": 1},
            },
        },
    },
    {
        "name": "list_posts",
        "description": (
            "List published posts newest-first with metadata only (no Markdown body); "
            "use get_post with a returned slug to read the body. Optional filters narrow "
            "by exact category name, exact tag name, series slug, author_id from "
            "list_authors, and language."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "language": {"type": "string", "enum": ["zh", "en"]},
                "category": {"type": "string", "minLength": 1, "maxLength": 50},
                "tag": {"type": "string", "minLength": 1, "maxLength": 50},
                "series": {"type": "string", "minLength": 1, "maxLength": 200},
                "author_id": {"type": "integer", "minimum": 1, "maximum": 2147483647},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 10},
                "offset": {"type": "integer", "minimum": 0, "maximum": 1000, "default": 0},
            },
        },
    },
    {
        "name": "list_series",
        "description": "List public post series with titles, slugs, descriptions, and visible post counts.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
    {
        "name": "list_categories",
        "description": (
            "List public post categories with visible post counts; optional language filter scopes the counts."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "language": {"type": "string", "enum": ["zh", "en"]},
            },
        },
    },
    {
        "name": "list_tags",
        "description": ("List public tags with visible post counts; optional language filter scopes the counts."),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "language": {"type": "string", "enum": ["zh", "en"]},
            },
        },
    },
    {
        "name": "list_authors",
        "description": (
            "List public writers (pen-named admins) with IDs, visible post counts, bios, avatars, and archive URLs."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
    {
        "name": "list_archive",
        "description": (
            "List publicly visible post counts grouped by year/month of effective publish "
            "time, newest-first; optional language filter scopes the buckets."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "language": {"type": "string", "enum": ["zh", "en"]},
            },
        },
    },
    {
        "name": "list_pages",
        "description": (
            "List published static pages with titles, slugs, languages, URLs, and update "
            "timestamps; use get_page with a returned slug to read the Markdown body."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "language": {"type": "string", "enum": ["zh", "en"]},
            },
        },
    },
    {
        "name": "get_page",
        "description": "Fetch one published static page as Markdown with its public metadata.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["slug"],
            "properties": {
                "slug": {"type": "string", "minLength": 1, "maxLength": 200},
            },
        },
    },
    {
        "name": "get_site_info",
        "description": (
            "Get site title/description, public content counts, feed URLs, Markdown "
            "URL templates, and llms.txt/MCP endpoints."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {},
        },
    },
]


def _mcp_text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _jsonrpc_result(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _jsonrpc_error(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _pick_protocol_version(params: dict[str, Any]) -> str:
    requested = params.get("protocolVersion")
    if isinstance(requested, str) and requested in SUPPORTED_MCP_PROTOCOL_VERSIONS:
        return requested
    return LATEST_MCP_PROTOCOL_VERSION


async def _validate_tool_args(model: type[BaseModel], arguments: Any) -> BaseModel:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")
    return model.model_validate(arguments)


async def _tool_search_posts(db: AsyncSession, args: SearchPostsArgs) -> dict[str, Any]:
    if _has_cjk(args.query) and len(args.query) == 1:
        return _mcp_text_result("CJK search needs at least two characters.", is_error=True)
    if len(args.query.split()) > MAX_MCP_QUERY_TERMS:
        return _mcp_text_result(f"query must contain at most {MAX_MCP_QUERY_TERMS} terms", is_error=True)
    await search_service.maybe_notify_due_scheduled_posts(db)
    try:
        posts, total = await asyncio.wait_for(
            search_service.search_posts(
                db,
                args.query,
                page=1,
                limit=args.limit,
                language=args.language,
            ),
            timeout=settings.search_timeout_seconds,
        )
    except TimeoutError:
        return _mcp_text_result("Search timed out; retry.", is_error=True)
    payload = {
        "query": args.query,
        "total": total,
        "items": [_post_metadata(post) for post in posts],
    }
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_get_post(db: AsyncSession, args: GetPostArgs) -> dict[str, Any]:
    post = await posts_service.get_post_by_slug(db, args.slug)
    if not post or not posts_service.is_publicly_visible(post):
        return _mcp_text_result(f"Post not found: {args.slug}", is_error=True)
    metadata = _post_metadata(post)
    header = [
        f"# {post.title}",
        "",
        f"- URL: {metadata['url']}",
        f"- Language: {metadata['language']}",
    ]
    if metadata["published_at"]:
        header.append(f"- Published: {metadata['published_at']}")
    if metadata["author"]:
        header.append(f"- Author: {metadata['author']['display_name']}")
    if metadata["category"]:
        header.append(f"- Category: {metadata['category']}")
    if metadata["tags"]:
        header.append(f"- Tags: {', '.join(metadata['tags'])}")
    if metadata["series"]:
        header.append(f"- Series: {metadata['series']}")
    header.extend(["", "---", "", post.content])
    return _mcp_text_result("\n".join(header))


async def _tool_get_post_manifest(db: AsyncSession, args: GetPostManifestArgs) -> dict[str, Any]:
    try:
        envelope = await manifest_service.get_public_manifest(db, args.slug, args.version)
    except manifest_service.PublicationManifestError as exc:
        return _mcp_text_result(exc.detail, is_error=True)
    payload = {"slug": args.slug, "manifest": envelope}
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_list_posts(db: AsyncSession, args: ListPostsArgs) -> dict[str, Any]:
    await posts_service.maybe_notify_due_scheduled_posts(db)
    category_id: int | None = None
    if args.category is not None:
        category = await categories_service.get_category_by_name(db, args.category)
        if category is None:
            return _mcp_text_result(
                json.dumps(
                    {"offset": args.offset, "limit": args.limit, "total": 0, "items": []},
                    ensure_ascii=False,
                )
            )
        category_id = category.id
    tag_id: int | None = None
    if args.tag is not None:
        tag = await tags_service.get_tag_by_name(db, args.tag)
        if tag is None:
            return _mcp_text_result(
                json.dumps(
                    {"offset": args.offset, "limit": args.limit, "total": 0, "items": []},
                    ensure_ascii=False,
                )
            )
        tag_id = tag.id
    series_id: int | None = None
    if args.series is not None:
        series = await series_service.get_series_by_slug(db, args.series)
        if series is None:
            return _mcp_text_result(
                json.dumps(
                    {"offset": args.offset, "limit": args.limit, "total": 0, "items": []},
                    ensure_ascii=False,
                )
            )
        series_id = series.id
    if args.author_id is not None and await authors_service.get_public_author(db, args.author_id) is None:
        return _mcp_text_result(
            json.dumps(
                {"offset": args.offset, "limit": args.limit, "total": 0, "items": []},
                ensure_ascii=False,
            )
        )
    posts, total = await posts_service.get_posts(
        db,
        skip=args.offset,
        limit=args.limit,
        published=True,
        language=args.language,
        pinned_first=False,
        category_id=category_id,
        tag_id=tag_id,
        series_id=series_id,
        author_id=args.author_id,
    )
    payload = {
        "offset": args.offset,
        "limit": args.limit,
        "total": total,
        "items": [_post_metadata(post) for post in posts],
    }
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_list_series(db: AsyncSession, _args: ListSeriesArgs) -> dict[str, Any]:
    series = await series_repository.list_series(db)
    counts = await series_repository.visible_series_post_counts(db)
    site_url = _site_url()
    payload = {
        "items": [
            {
                "title": item.title,
                "slug": item.slug,
                "description": item.description or "",
                "url": f"{site_url}/series/{item.slug}",
                "post_count": counts.get(item.id, 0),
            }
            for item in series
        ]
    }
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


def _taxonomy_items(rows: list[dict]) -> list[dict[str, object]]:
    ordered = sorted(rows, key=lambda row: str(row["name"]).casefold())
    return [{"name": str(row["name"]), "post_count": int(row["post_count"])} for row in ordered]


async def _tool_list_categories(db: AsyncSession, args: ListTaxonomyArgs) -> dict[str, Any]:
    rows = await categories_service.get_categories(db, language=args.language)
    return _mcp_text_result(json.dumps({"items": _taxonomy_items(rows)}, ensure_ascii=False))


async def _tool_list_tags(db: AsyncSession, args: ListTaxonomyArgs) -> dict[str, Any]:
    rows = await tags_service.get_tags(db, language=args.language)
    return _mcp_text_result(json.dumps({"items": _taxonomy_items(rows)}, ensure_ascii=False))


async def _tool_list_authors(db: AsyncSession, _args: ListAuthorsArgs) -> dict[str, Any]:
    authors = await authors_service.list_public_authors(db)
    site_url = _site_url()
    payload = {
        "items": [
            {
                "id": author.id,
                "display_name": author.display_name,
                "post_count": author.post_count,
                "bio": author.bio,
                "avatar_url": author.avatar_url,
                "url": f"{site_url}/authors/{author.id}",
            }
            for author in authors
        ]
    }
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_list_archive(db: AsyncSession, args: ListArchiveArgs) -> dict[str, Any]:
    rows = await posts_service.get_archive(db, language=args.language)
    payload = {"items": [{"year": year, "month": month, "count": count} for year, month, count in rows]}
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_list_pages(db: AsyncSession, args: ListPagesArgs) -> dict[str, Any]:
    pages = await _public_pages(db, args.language)
    payload = {"items": [_page_metadata(page) for page in pages]}
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _tool_get_page(db: AsyncSession, args: GetPageArgs) -> dict[str, Any]:
    page = await _get_public_page(db, args.slug)
    if not page:
        return _mcp_text_result(f"Page not found: {args.slug}", is_error=True)
    metadata = _page_metadata(page)
    header = [
        f"# {page.title}",
        "",
        f"- URL: {metadata['url']}",
        f"- Language: {metadata['language']}",
    ]
    if metadata["updated_at"]:
        header.append(f"- Updated: {metadata['updated_at']}")
    header.extend(["", "---", "", page.content])
    return _mcp_text_result("\n".join(header))


async def _tool_get_site_info(db: AsyncSession, _args: GetSiteInfoArgs) -> dict[str, Any]:
    await posts_service.maybe_notify_due_scheduled_posts(db)
    _, total_posts = await posts_service.get_posts(
        db,
        skip=0,
        limit=1,
        published=True,
        pinned_first=False,
    )
    total_pages = int(
        (await db.execute(select(func.count(models.Page.id)).where(models.Page.published.is_(True)))).scalar() or 0
    )
    total_series = len(await series_repository.list_series(db))
    site_url = _site_url()
    payload = {
        "title": settings.site_title or "X-Blog",
        "description": _one_line(settings.site_description),
        "site_url": site_url,
        "languages": list(SUPPORTED_CONTENT_LANGUAGES),
        "counts": {
            "published_posts": int(total_posts),
            "published_pages": total_pages,
            "series": total_series,
        },
        "feeds": {
            "rss": f"{site_url}/rss/feed.xml",
            "atom": f"{site_url}/rss/atom.xml",
            "json": f"{site_url}/rss/feed.json",
            "discussion_json": f"{site_url}/rss/comments.json",
            "sitemap": f"{site_url}/sitemap.xml",
        },
        "endpoints": {
            "llms_txt": f"{site_url}/llms.txt",
            "mcp": f"{site_url}/mcp",
            "post_markdown": f"{site_url}/posts/{{slug}}.md",
            "page_markdown": f"{site_url}/pages/{{slug}}.md",
        },
    }
    return _mcp_text_result(json.dumps(payload, ensure_ascii=False))


async def _call_tool(db: AsyncSession, name: str, arguments: Any) -> tuple[dict[str, Any] | None, str | None]:
    try:
        if name == "search_posts":
            parsed = cast(SearchPostsArgs, await _validate_tool_args(SearchPostsArgs, arguments))
            return await _tool_search_posts(db, parsed), None
        if name == "get_post":
            parsed = cast(GetPostArgs, await _validate_tool_args(GetPostArgs, arguments))
            return await _tool_get_post(db, parsed), None
        if name == "get_post_manifest":
            parsed = cast(
                GetPostManifestArgs,
                await _validate_tool_args(GetPostManifestArgs, arguments),
            )
            return await _tool_get_post_manifest(db, parsed), None
        if name == "list_posts":
            parsed = cast(ListPostsArgs, await _validate_tool_args(ListPostsArgs, arguments))
            return await _tool_list_posts(db, parsed), None
        if name == "list_series":
            parsed = cast(ListSeriesArgs, await _validate_tool_args(ListSeriesArgs, arguments))
            return await _tool_list_series(db, parsed), None
        if name == "list_categories":
            parsed = cast(ListTaxonomyArgs, await _validate_tool_args(ListTaxonomyArgs, arguments))
            return await _tool_list_categories(db, parsed), None
        if name == "list_tags":
            parsed = cast(ListTaxonomyArgs, await _validate_tool_args(ListTaxonomyArgs, arguments))
            return await _tool_list_tags(db, parsed), None
        if name == "list_authors":
            parsed = cast(ListAuthorsArgs, await _validate_tool_args(ListAuthorsArgs, arguments))
            return await _tool_list_authors(db, parsed), None
        if name == "list_archive":
            parsed = cast(ListArchiveArgs, await _validate_tool_args(ListArchiveArgs, arguments))
            return await _tool_list_archive(db, parsed), None
        if name == "list_pages":
            parsed = cast(ListPagesArgs, await _validate_tool_args(ListPagesArgs, arguments))
            return await _tool_list_pages(db, parsed), None
        if name == "get_page":
            parsed = cast(GetPageArgs, await _validate_tool_args(GetPageArgs, arguments))
            return await _tool_get_page(db, parsed), None
        if name == "get_site_info":
            parsed = cast(GetSiteInfoArgs, await _validate_tool_args(GetSiteInfoArgs, arguments))
            return await _tool_get_site_info(db, parsed), None
    except (ValueError, ValidationError) as exc:
        return None, f"Invalid arguments for {name}: {exc}"
    return None, f"Unknown tool: {name}"


async def _handle_mcp_message(db: AsyncSession, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _jsonrpc_error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
    request_id = message.get("id")
    is_notification = "id" not in message
    method = message["method"]
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return None if is_notification else _jsonrpc_error(request_id, -32602, "Invalid params")

    if is_notification:
        # notifications/initialized and other notifications need no response.
        return None

    if method == "initialize":
        version = _pick_protocol_version(params)
        return _jsonrpc_result(
            request_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "x-blog", "version": "0.5.1"},
                "instructions": (
                    "Public read-only access to X-Blog. Use get_site_info for site "
                    "metadata and endpoints, list_posts or search_posts to discover posts, "
                    "list_series, list_categories, list_tags, list_authors, and list_archive "
                    "for taxonomy, writer, and archive discovery, get_post for the Markdown "
                    "body, list_pages and get_page for published "
                    "static pages, and get_post_manifest for signed publication manifests; "
                    "all content is published, public content."
                ),
            },
        )
    if method == "ping":
        return _jsonrpc_result(request_id, {})
    if method == "tools/list":
        return _jsonrpc_result(request_id, {"tools": MCP_TOOLS})
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str):
            observability.record_agent_tool_call("unknown", "invalid_arguments")
            return _jsonrpc_error(request_id, -32602, "Invalid params: missing tool name")
        if name not in {tool["name"] for tool in MCP_TOOLS}:
            observability.record_agent_tool_call("unknown", "unknown_tool")
            return _jsonrpc_error(request_id, -32602, f"Unknown tool: {name}")
        try:
            result, error = await _call_tool(db, name, params.get("arguments"))
        except Exception:
            observability.record_agent_tool_call(name, "error")
            raise
        if error is not None:
            outcome = "invalid_arguments" if error.startswith("Invalid arguments") else "unknown_tool"
            observability.record_agent_tool_call(name, outcome)
            return _jsonrpc_error(request_id, -32602, error)
        payload_result = result or _mcp_text_result("Tool returned no result", is_error=True)
        outcome = "tool_error" if payload_result.get("isError") else "ok"
        observability.record_agent_tool_call(name, outcome)
        return _jsonrpc_result(request_id, payload_result)
    return _jsonrpc_error(request_id, -32601, f"Method not found: {method}")


async def _process_mcp_request(request: Request, db: AsyncSession) -> tuple[Response, str]:
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except UnicodeDecodeError, json.JSONDecodeError:
        return JSONResponse(_jsonrpc_error(None, -32700, "Parse error"), status_code=400), "parse_error"
    protocol_version = LATEST_MCP_PROTOCOL_VERSION
    if isinstance(payload, dict):
        params = payload.get("params")
        if isinstance(params, dict):
            protocol_version = _pick_protocol_version(params)
    if isinstance(payload, list):
        if not payload:
            return JSONResponse(_jsonrpc_error(None, -32600, "Invalid Request"), status_code=400), "invalid_request"
        results: list[dict[str, Any]] = []
        for item in payload:
            result = await _handle_mcp_message(db, item)
            if result is not None:
                results.append(result)
        if not results:
            return Response(status_code=202, headers={"MCP-Protocol-Version": protocol_version}), "ok"
        outcome = "rpc_error" if any("error" in result for result in results) else "ok"
        return JSONResponse(results, headers={"MCP-Protocol-Version": protocol_version}), outcome
    result = await _handle_mcp_message(db, payload)
    if result is None:
        return Response(status_code=202, headers={"MCP-Protocol-Version": protocol_version}), "ok"
    outcome = "rpc_error" if "error" in result else "ok"
    return JSONResponse(result, headers={"MCP-Protocol-Version": protocol_version}), outcome


@router.post("/mcp")
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def mcp_endpoint(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Stateless Streamable HTTP MCP endpoint (JSON-RPC POST, tools only)."""
    started = time.perf_counter()
    try:
        response, outcome = await _process_mcp_request(request, db)
    except Exception:
        observability.record_agent_request("mcp", "error", time.perf_counter() - started)
        raise
    observability.record_agent_request("mcp", outcome, time.perf_counter() - started)
    return response


@router.get("/mcp")
async def mcp_get_not_allowed() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete_not_allowed() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
