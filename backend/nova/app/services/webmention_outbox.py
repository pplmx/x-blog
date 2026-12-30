"""Explicit admin-triggered Webmention sender with recorded attempts.

The sender validates the target and discovered endpoint with the same SSRF
guard as the receiver (public-only DNS/IP validation, pinned-IP connections,
re-validated redirects, bounded time/bytes), then POSTs the source/target pair
as ``application/x-www-form-urlencoded``. Each attempt is recorded in
``webmention_outbox``; there is no automatic sending or background crawling.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin

from sqlalchemy import and_, func, insert, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import auth, models
from app.core.config import settings
from app.middleware.logging import get_logger
from app.repositories._base import is_publicly_visible, utc_now_naive
from app.services import audit as audit_service
from app.services.content_health import parse_markdown_refs
from app.services.webmentions import (
    ALLOWED_SOURCE_CONTENT_TYPES,
    MAX_REDIRECTS,
    REDIRECT_STATUSES,
    ParsedHttpUrl,
    WebmentionError,
    _parse_http_url,
    _request_once,
    _resolve_public_ip,
    parse_source_url,
)

logger = get_logger(__name__)

MAX_ERROR_LENGTH = 300
MAX_CANDIDATE_TARGETS = 100
_LINK_ENTRY = re.compile(r"<([^>]+)>\s*((?:;\s*[^,]+)*)")
_LINK_PARAM = re.compile(r';\s*([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^;,\s]+))')


class WebmentionOutboxError(Exception):
    """A bounded, log-safe delivery failure (no raw URLs/IPs in detail)."""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class FetchedTargetPage:
    final_url: str
    content_type: str
    link_header: str | None
    html: str


@dataclass(frozen=True)
class DeliveryResult:
    endpoint_url: str
    response_status: int


def parse_external_url(value: str) -> ParsedHttpUrl:
    """Validate an external target/endpoint URL (default port, public hostname)."""
    try:
        parsed = parse_source_url(value)
    except WebmentionError as exc:
        if exc.status_code == 422:
            raise WebmentionOutboxError("target_unverifiable", 422) from exc
        raise WebmentionOutboxError("invalid_target", 400) from exc
    site = _parse_http_url(settings.site_url, field="target")
    if parsed.origin == site.origin:
        raise WebmentionOutboxError("target_must_be_external", 422)
    return parsed


def extract_external_link_targets(content: str | None) -> list[str]:
    """Return deduplicated external http(s) link targets from stored Markdown.

    Uses the same offline Markdown rendering as content health, so code spans,
    fenced blocks, and raw HTML links are handled consistently; no network I/O.
    """
    if not content:
        return []
    site = _parse_http_url(settings.site_url, field="target")
    links, _ = parse_markdown_refs(content)
    seen: set[str] = set()
    targets: list[str] = []
    for href in links:
        try:
            parsed = _parse_http_url(href, field="target")
        except WebmentionError:
            continue
        if parsed.origin == site.origin or parsed.canonical in seen:
            continue
        seen.add(parsed.canonical)
        targets.append(parsed.canonical)
        if len(targets) >= MAX_CANDIDATE_TARGETS:
            break
    return targets


def _rel_has_webmention(rel_value: str | None) -> bool:
    if not rel_value:
        return False
    return "webmention" in {token.lower() for token in rel_value.split()}


def discover_endpoint_from_link_header(link_header: str | None, base_url: str) -> str | None:
    """Return the first rel=webmention endpoint from a Link header."""
    if not link_header:
        return None
    for entry in link_header.split(","):
        match = _LINK_ENTRY.fullmatch(entry.strip())
        if not match:
            continue
        href, params = match.groups()
        rel_value: str | None = None
        for param in _LINK_PARAM.finditer(params):
            if param.group(1).lower() == "rel":
                rel_value = param.group(2) if param.group(2) is not None else param.group(3)
                break
        if _rel_has_webmention(rel_value):
            return urljoin(base_url, href.strip())
    return None


class _WebmentionDiscoveryParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() not in {"link", "a"}:
            return
        values = {name.lower(): value for name, value in attrs}
        href = values.get("href")
        if _rel_has_webmention(values.get("rel")) and href:
            self.hrefs.append(href.strip())


def discover_endpoint_from_html(html: str, base_url: str) -> str | None:
    """Find the first HTML <link>/<a rel=webmention href=...> endpoint."""
    if not html:
        return None
    parser = _WebmentionDiscoveryParser()
    try:
        parser.feed(html)
        parser.close()
    except ValueError, TypeError:
        return None
    for href in parser.hrefs:
        if href:
            return urljoin(base_url, href)
    return None


def fetch_target_page(url: str) -> FetchedTargetPage:
    """Fetch a public target page with pinned-IP SSRF protections."""
    current = parse_external_url(url)
    for hop in range(MAX_REDIRECTS + 1):
        try:
            ip = _resolve_public_ip(current)
            response = _request_once(current, ip)
        except WebmentionError as exc:
            raise WebmentionOutboxError("target_unverifiable", 422) from exc
        if response.status in REDIRECT_STATUSES:
            if hop >= MAX_REDIRECTS or not response.location:
                raise WebmentionOutboxError("target_unverifiable", 422)
            next_url = urljoin(current.canonical, response.location)
            try:
                current = parse_external_url(next_url)
            except WebmentionOutboxError as exc:
                raise WebmentionOutboxError("target_unverifiable", 422) from exc
            continue
        if response.status < 200 or response.status >= 300:
            raise WebmentionOutboxError("target_unverifiable", 422)
        html = ""
        if response.content_type in ALLOWED_SOURCE_CONTENT_TYPES:
            html = response.body.decode("utf-8", errors="replace")
        return FetchedTargetPage(
            final_url=current.canonical,
            content_type=response.content_type,
            link_header=response.link_header,
            html=html,
        )
    raise WebmentionOutboxError("target_unverifiable", 422)


def discover_webmention_endpoint(page: FetchedTargetPage) -> ParsedHttpUrl:
    """Resolve and validate the target's Webmention endpoint."""
    candidate = discover_endpoint_from_link_header(page.link_header, page.final_url)
    if candidate is None:
        candidate = discover_endpoint_from_html(page.html, page.final_url)
    if candidate is None:
        raise WebmentionOutboxError("no_webmention_endpoint", 422)
    return parse_external_url(candidate)


def post_webmention(endpoint: ParsedHttpUrl, source_url: str, target_url: str) -> int:
    """POST source/target to the endpoint and return its 2xx status.

    Endpoint redirects are followed up to ``MAX_REDIRECTS`` with every hop
    re-validated through the same public-IP/URL guard (a redirect must not
    turn the outbox into an SSRF probe). Per Webmention practice the POST body
    is replayed to the redirected endpoint.
    """
    body = urlencode({"source": source_url, "target": target_url}).encode("utf-8")
    current = endpoint
    for hop in range(MAX_REDIRECTS + 1):
        try:
            ip = _resolve_public_ip(current)
            response = _request_once(
                current,
                ip,
                method="POST",
                body=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except WebmentionError as exc:
            raise WebmentionOutboxError("endpoint_unverified", 422) from exc
        if response.status in REDIRECT_STATUSES:
            if hop >= MAX_REDIRECTS or not response.location:
                raise WebmentionOutboxError("endpoint_unverified", 422)
            next_url = urljoin(current.canonical, response.location)
            try:
                current = parse_external_url(next_url)
            except WebmentionOutboxError as exc:
                raise WebmentionOutboxError("endpoint_unverified", 422) from exc
            continue
        if response.status < 200 or response.status >= 300:
            raise WebmentionOutboxError(f"endpoint_rejected_{response.status}", 422)
        return response.status
    raise WebmentionOutboxError("endpoint_unverified", 422)


def deliver_webmention(source_url: str, target_url: str) -> DeliveryResult:
    """Discover the target endpoint and submit the Webmention (blocking)."""
    target = parse_external_url(target_url)
    page = fetch_target_page(target.canonical)
    endpoint = discover_webmention_endpoint(page)
    status = post_webmention(endpoint, source_url, target.canonical)
    return DeliveryResult(endpoint_url=endpoint.canonical, response_status=status)


@dataclass(frozen=True)
class WebmentionCandidate:
    target_url: str
    outbox_row: models.WebmentionOutbox | None


async def get_visible_outbox_post(db: AsyncSession, post_id: int) -> models.Post:
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise WebmentionOutboxError("Post not found", status_code=404)
    return post


async def get_unpublished_outbox_post(db: AsyncSession, post_id: int) -> models.Post:
    post = await db.get(models.Post, post_id)
    if post is None:
        raise WebmentionOutboxError("Post not found", status_code=404)
    if is_publicly_visible(post):
        raise WebmentionOutboxError(
            "Unpublish the post before sending deletion notices",
            status_code=422,
        )
    return post


async def list_outbox_entries(
    db: AsyncSession,
    *,
    status: str | None,
    post_id: int | None,
    page: int,
    limit: int,
) -> tuple[list[models.WebmentionOutbox], int]:
    """Attempt history, newest-first with exact pagination."""
    stmt = select(models.WebmentionOutbox)
    if status is not None:
        stmt = stmt.where(models.WebmentionOutbox.status == status)
    if post_id is not None:
        stmt = stmt.where(models.WebmentionOutbox.post_id == post_id)
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.options(joinedload(models.WebmentionOutbox.post))
                .order_by(
                    models.WebmentionOutbox.updated_at.desc(),
                    models.WebmentionOutbox.id.desc(),
                )
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def list_post_webmention_candidates(
    db: AsyncSession,
    post_id: int,
) -> tuple[models.Post, list[WebmentionCandidate]]:
    post = await get_visible_outbox_post(db, post_id)
    rows = (
        (await db.execute(select(models.WebmentionOutbox).where(models.WebmentionOutbox.post_id == post.id)))
        .scalars()
        .all()
    )
    rows_by_target = {row.target_url: row for row in rows}
    candidates = [
        WebmentionCandidate(target_url=target_url, outbox_row=rows_by_target.get(target_url))
        for target_url in extract_external_link_targets(post.content)
    ]
    return post, candidates


async def list_outbox_target_urls(
    db: AsyncSession,
    post_id: int,
    outbox_status: str,
) -> list[str]:
    return list(
        (
            await db.execute(
                select(models.WebmentionOutbox.target_url)
                .where(
                    models.WebmentionOutbox.post_id == post_id,
                    models.WebmentionOutbox.status == outbox_status,
                )
                .order_by(models.WebmentionOutbox.id.asc())
            )
        )
        .scalars()
        .all()
    )


async def list_delete_notice_target_urls(db: AsyncSession, post_id: int) -> list[str]:
    """Targets that previously received a Webmention and should be told about deletion.

    A failed delete-notice attempt flips the row to ``failed`` while preserving
    the endpoint_url recorded by the earlier successful delivery; selecting only
    ``status == "sent"`` would make that failure unretryable (retry-failed only
    works while the post is public). Failed rows with no endpoint_url were never
    delivered and are excluded.
    """
    return list(
        (
            await db.execute(
                select(models.WebmentionOutbox.target_url)
                .where(
                    models.WebmentionOutbox.post_id == post_id,
                    or_(
                        models.WebmentionOutbox.status == "sent",
                        and_(
                            models.WebmentionOutbox.status == "failed",
                            models.WebmentionOutbox.endpoint_url.is_not(None),
                        ),
                    ),
                )
                .order_by(models.WebmentionOutbox.id.asc())
            )
        )
        .scalars()
        .all()
    )


async def delete_outbox_entry(
    db: AsyncSession,
    outbox_id: int,
    current_user: auth.User,
) -> bool:
    """Delete one attempt row and record the audit event in the same transaction."""
    row = await db.get(models.WebmentionOutbox, outbox_id)
    if row is None:
        return False
    details = {
        "outbox_id": row.id,
        "post_id": row.post_id,
        "target_url": row.target_url,
        "status": row.status,
        "attempts": row.attempts,
    }
    summary = f"webmention outbox #{row.id} post {row.post_id} -> {row.target_url}"
    await db.delete(row)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_WEBMENTION_DELETE,
        summary,
        details,
    )
    return True


async def send_webmention(
    db: AsyncSession,
    *,
    post: models.Post,
    target_url: str,
) -> models.WebmentionOutbox:
    """Explicitly send/retry a Webmention and record the attempt."""
    target = parse_external_url(target_url)
    site = _parse_http_url(settings.site_url, field="target")
    source_url = f"{site.origin}/posts/{post.slug}"
    now = utc_now_naive()
    row = (
        await db.execute(
            select(models.WebmentionOutbox)
            .where(
                models.WebmentionOutbox.post_id == post.id,
                models.WebmentionOutbox.target_url == target.canonical,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        try:
            # Use a savepoint rather than rolling back the whole session: on a
            # concurrent insert collision the caller's loaded `post` and
            # `current_user` instances must stay usable (a full rollback
            # expires them, and touching them in async code raises
            # MissingGreenlet -> 500).
            async with db.begin_nested():
                await db.execute(
                    insert(models.WebmentionOutbox).values(
                        post_id=post.id,
                        source_url=source_url,
                        target_url=target.canonical,
                        status="pending",
                        attempts=1,
                        last_attempt_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
        except IntegrityError:
            # A concurrent request inserted the same (post, target) row first;
            # continue against the winner instead of 500ing.
            row = (
                await db.execute(
                    select(models.WebmentionOutbox)
                    .where(
                        models.WebmentionOutbox.post_id == post.id,
                        models.WebmentionOutbox.target_url == target.canonical,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            row.source_url = source_url
            row.attempts += 1
            row.status = "pending"
            row.last_attempt_at = now
            row.updated_at = now
            row.last_error = None
            row.response_status = None
        else:
            row = (
                await db.execute(
                    select(models.WebmentionOutbox).where(
                        models.WebmentionOutbox.post_id == post.id,
                        models.WebmentionOutbox.target_url == target.canonical,
                    )
                )
            ).scalar_one()
    else:
        row.source_url = source_url
        row.attempts += 1
        row.status = "pending"
        row.last_attempt_at = now
        row.updated_at = now
        row.last_error = None
        row.response_status = None
    await db.commit()
    # Persist the pending attempt and release the transaction before the
    # blocking outbound delivery; the result is recorded in a short follow-up
    # transaction so a crash leaves an auditable pending/failed row instead of
    # holding a pooled connection across DNS/HTTP.
    await db.refresh(row)
    try:
        result = await asyncio.to_thread(deliver_webmention, source_url, target.canonical)
    except WebmentionOutboxError as exc:
        row.status = "failed"
        row.last_error = exc.detail[:MAX_ERROR_LENGTH]
    except Exception:  # noqa: BLE001 — persist any unexpected delivery failure
        row.status = "failed"
        row.last_error = "delivery_failed"
    else:
        row.status = "sent"
        row.endpoint_url = result.endpoint_url
        row.response_status = result.response_status
    await db.commit()
    await db.refresh(row)
    logger.info(
        "webmention_outbox_attempt",
        extra={
            "post_id": post.id,
            "outbox_id": row.id,
            "status": row.status,
            "attempts": row.attempts,
        },
    )
    return row
