"""Default-off Webmention receiver: URL validation, SSRF-safe verification, storage.

The receiver verifies the W3C Webmention source/target pair before inserting a
pending row for moderation:

* targets must be canonical public post URLs on ``settings.site_url``;
* sources must be external HTTP(S) URLs on ports 80/443 that resolve only to
  public addresses (SSRF guard: private, loopback, link-local, multicast,
  reserved and shared ranges are rejected; every redirect hop is re-validated);
* outbound fetches pin the validated IP while keeping the original hostname for
  TLS SNI/certificate verification, cap redirects/bytes/time, and require HTML;
* the parsed source page must contain an href/src link to the target post.

No source content other than the ``<title>`` is stored, and the mention never
auto-publishes; the row starts ``pending`` for an admin decision.
"""

from __future__ import annotations

import asyncio
import http.client
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import models
from app.core.config import settings
from app.middleware.logging import get_logger
from app.repositories._base import is_publicly_visible, utc_now_naive

logger = get_logger(__name__)

WebmentionStatus = Literal["pending", "approved", "rejected"]
VALID_WEBMENTION_STATUSES: tuple[str, ...] = ("pending", "approved", "rejected")

MAX_URL_LENGTH = 2048
MAX_TITLE_LENGTH = 300
MAX_SOURCE_BYTES = 512 * 1024
MAX_REDIRECTS = 3
FETCH_TIMEOUT_SECONDS = 5.0
ALLOWED_SOURCE_CONTENT_TYPES = frozenset({"text/html", "application/xhtml+xml"})
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
USER_AGENT = "X-Blog-Webmention/0.1"
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")


class WebmentionError(Exception):
    """A safe, generic error suitable to return to an unauthenticated caller."""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class SourceGoneError(WebmentionError):
    """Source returned 404/410 during revalidation; public responses keep 422."""

    def __init__(self) -> None:
        super().__init__("source_unverifiable", status_code=422)


SYSTEM_REMOVAL_REASONS = frozenset({"source_gone", "source_link_removed"})


@dataclass(frozen=True)
class ParsedHttpUrl:
    scheme: str
    hostname: str
    port: int
    path: str
    query: str
    origin: str
    canonical: str
    match_key: str
    host_header: str


@dataclass(frozen=True)
class FetchedSource:
    final_url: str
    html: str


@dataclass(frozen=True)
class SourceMention:
    title: str | None


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    # ``is_global`` is the primary guard; keep explicit belt-and-braces for
    # CGNAT/shared and documentation ranges across Python versions.
    if isinstance(ip, ipaddress.IPv4Address):
        return ip not in ipaddress.ip_network("100.64.0.0/10") and ip not in ipaddress.ip_network("192.0.0.0/24")
    return ip not in ipaddress.ip_network("2001:db8::/32")


def _parse_http_url(value: str, *, field: str) -> ParsedHttpUrl:
    text = value.strip()
    if not text or len(text) > MAX_URL_LENGTH:
        raise WebmentionError(f"invalid_{field}", 400)
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in text) or "\\" in text:
        raise WebmentionError(f"invalid_{field}", 400)
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError as exc:
        raise WebmentionError(f"invalid_{field}", 400) from exc
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise WebmentionError(f"invalid_{field}", 400)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise WebmentionError(f"invalid_{field}", 400)
    default_port = 443 if scheme == "https" else 80
    effective_port = port if port is not None else default_port
    if effective_port <= 0 or effective_port > 65535:
        raise WebmentionError(f"invalid_{field}", 400)
    raw_host = parsed.hostname.lower()
    try:
        hostname = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise WebmentionError(f"invalid_{field}", 400) from exc
    host_literal = f"[{hostname}]" if ":" in hostname else hostname
    port_suffix = "" if effective_port == default_port else f":{effective_port}"
    origin = f"{scheme}://{host_literal}{port_suffix}"
    path = parsed.path or "/"
    canonical = urlunsplit((scheme, f"{host_literal}{port_suffix}", path, parsed.query, ""))
    match_path = path.rstrip("/") or "/"
    match_key = f"{origin}{match_path}"
    return ParsedHttpUrl(
        scheme=scheme,
        hostname=hostname,
        port=effective_port,
        path=path,
        query=parsed.query,
        origin=origin,
        canonical=canonical,
        match_key=match_key,
        host_header=f"{host_literal}{port_suffix}",
    )


def parse_source_url(value: str) -> ParsedHttpUrl:
    """Validate and canonicalize a source URL (external HTTP(S), default port)."""
    parsed = _parse_http_url(value, field="source")
    default_port = 443 if parsed.scheme == "https" else 80
    if parsed.port != default_port:
        raise WebmentionError("invalid_source", 400)
    host = parsed.hostname
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise WebmentionError("source_unverifiable", 422)
    return parsed


def parse_target_url(value: str) -> tuple[ParsedHttpUrl, str]:
    """Validate a target as a public post URL on this site and return its slug."""
    parsed = _parse_http_url(value, field="target")
    site = _parse_http_url(settings.site_url, field="target")
    if parsed.origin != site.origin:
        raise WebmentionError("invalid_target", 400)
    path = parsed.path
    if not path.startswith("/posts/"):
        raise WebmentionError("invalid_target", 400)
    raw_slug = path[len("/posts/") :].strip("/")
    if not raw_slug or "/" in raw_slug:
        raise WebmentionError("invalid_target", 400)
    slug = unquote(raw_slug)
    if not slug or "/" in slug or len(slug) > 200:
        raise WebmentionError("invalid_target", 400)
    return parsed, slug


def _resolve_public_ip(parsed: ParsedHttpUrl) -> str:
    host = parsed.hostname
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise WebmentionError("source_unverifiable", 422)
    try:
        infos = socket.getaddrinfo(host, parsed.port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise WebmentionError("source_unverifiable", 422) from exc
    resolved: list[str] = []
    for info in infos:
        sockaddr = info[4]
        raw_address = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(raw_address)
        except ValueError as exc:
            raise WebmentionError("source_unverifiable", 422) from exc
        if not _is_public_ip(ip):
            raise WebmentionError("source_unverifiable", 422)
        resolved.append(str(ip))
    if not resolved:
        raise WebmentionError("source_unverifiable", 422)
    return resolved[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP whose SNI/cert check uses the hostname."""

    def __init__(self, ip: str, port: int, *, hostname: str, timeout: float) -> None:
        self._tls_context = ssl.create_default_context()
        super().__init__(ip, port, timeout=timeout, context=self._tls_context)
        self._server_hostname = hostname

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        self.sock = self._tls_context.wrap_socket(self.sock, server_hostname=self._server_hostname)


@dataclass(frozen=True)
class _FetchResponse:
    status: int
    content_type: str
    location: str | None
    body: bytes
    link_header: str | None = None


def _request_once(
    parsed: ParsedHttpUrl,
    ip: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> _FetchResponse:
    if parsed.scheme == "https":
        conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
            ip,
            parsed.port,
            hostname=parsed.hostname,
            timeout=FETCH_TIMEOUT_SECONDS,
        )
    else:
        conn = http.client.HTTPConnection(ip, parsed.port, timeout=FETCH_TIMEOUT_SECONDS)
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    try:
        conn.putrequest(method.upper(), target, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", parsed.host_header)
        conn.putheader("User-Agent", USER_AGENT)
        conn.putheader("Accept", "text/html,application/xhtml+xml")
        conn.putheader("Accept-Encoding", "identity")
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        response = conn.getresponse()
        content_type = (response.getheader("content-type") or "").split(";", 1)[0].strip().lower()
        location = response.getheader("location")
        link_header = ", ".join(response.headers.get_all("Link") or []) or None
        if response.status in REDIRECT_STATUSES:
            return _FetchResponse(response.status, content_type, location, b"", link_header)
        response_body = response.read(MAX_SOURCE_BYTES + 1)
        if len(response_body) > MAX_SOURCE_BYTES:
            raise WebmentionError("source_unverifiable", 422)
        return _FetchResponse(response.status, content_type, location, response_body, link_header)
    except WebmentionError:
        raise
    except (OSError, http.client.HTTPException, ssl.SSLError, ValueError) as exc:
        raise WebmentionError("source_unverifiable", 422) from exc
    finally:
        conn.close()


def fetch_source_page(url: str) -> FetchedSource:
    """Fetch a public HTML source page with pinned-IP SSRF protections."""
    parsed = parse_source_url(url)
    current = parsed
    for hop in range(MAX_REDIRECTS + 1):
        ip = _resolve_public_ip(current)
        response = _request_once(current, ip)
        if response.status in REDIRECT_STATUSES:
            if hop >= MAX_REDIRECTS or not response.location:
                raise WebmentionError("source_unverifiable", 422)
            next_url = urljoin(current.canonical, response.location)
            try:
                current = parse_source_url(next_url)
            except WebmentionError as exc:
                raise WebmentionError("source_unverifiable", 422) from exc
            continue
        if response.status in (404, 410):
            raise SourceGoneError()
        if response.status < 200 or response.status >= 300:
            raise WebmentionError("source_unverifiable", 422)
        if response.content_type not in ALLOWED_SOURCE_CONTENT_TYPES:
            raise WebmentionError("source_unverifiable", 422)
        text = response.body.decode("utf-8", errors="replace")
        return FetchedSource(final_url=current.canonical, html=text)
    raise WebmentionError("source_unverifiable", 422)


class _LinkExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self._in_title = False
        self._title_parts: list[str] = []
        self._title_done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and not self._title_done:
            self._in_title = True
        if len(self.links) >= 5000:
            return
        for name, value in attrs:
            if name.lower() in ("href", "src") and value:
                self.links.append(value.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self._in_title:
            self._in_title = False
            self._title_done = True

    def handle_data(self, data: str) -> None:
        if self._in_title and sum(len(part) for part in self._title_parts) < MAX_TITLE_LENGTH * 2:
            self._title_parts.append(data)

    @property
    def title(self) -> str | None:
        raw = "".join(self._title_parts)
        # PostgreSQL text columns reject NUL bytes; collapse other C0 controls
        # to spaces (tabs/newlines are already whitespace).
        cleaned = "".join(ch if ch >= " " or ch in "\t\n\r" else " " for ch in raw)
        title = " ".join(cleaned.split())
        if not title:
            return None
        return title[:MAX_TITLE_LENGTH]


def extract_source_mention(html: str, base_url: str, target_url: str) -> SourceMention | None:
    """Return mention metadata when ``html`` links to ``target_url``."""
    target = _parse_http_url(target_url, field="target")
    parser = _LinkExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        raise WebmentionError("source_unverifiable", 422) from exc
    for link in parser.links:
        absolute = urljoin(base_url, link)
        try:
            candidate = _parse_http_url(absolute, field="source")
        except WebmentionError:
            continue
        if candidate.match_key == target.match_key:
            return SourceMention(title=parser.title)
    return None


async def list_public_webmentions(
    db: AsyncSession,
    post_id: int,
    limit: int,
) -> tuple[list[models.Webmention], int]:
    """Approved mentions for a publicly readable post, newest first."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise WebmentionError("Post not found", status_code=404)
    approved = (models.Webmention.post_id == post_id) & (models.Webmention.status == "approved")
    total = int((await db.execute(select(func.count()).select_from(models.Webmention).where(approved))).scalar() or 0)
    rows = (
        (
            await db.execute(
                select(models.Webmention)
                .where(approved)
                .order_by(models.Webmention.created_at.desc(), models.Webmention.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def list_admin_webmentions(
    db: AsyncSession,
    review_status: WebmentionStatus | None,
    page: int,
    limit: int,
) -> tuple[list[models.Webmention], int]:
    """Moderation queue, newest-first with exact pagination."""
    stmt = select(models.Webmention)
    if review_status is not None:
        stmt = stmt.where(models.Webmention.status == review_status)
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.options(joinedload(models.Webmention.post))
                .order_by(models.Webmention.created_at.desc(), models.Webmention.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def moderate_webmention(
    db: AsyncSession,
    webmention_id: int,
    *,
    action: Literal["approve", "reject"],
    reason: str | None,
) -> models.Webmention:
    """Persist an admin decision on one pending or previously reviewed mention."""
    row = (
        await db.execute(
            select(models.Webmention)
            .options(joinedload(models.Webmention.post))
            .where(models.Webmention.id == webmention_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise WebmentionError("Webmention not found", status_code=404)
    approved = action == "approve"
    row.status = "approved" if approved else "rejected"
    row.reject_reason = None if approved else ((reason or "").strip() or None)
    row.reviewed_at = utc_now_naive()
    await db.commit()
    return row


async def accept_webmention(
    db: AsyncSession,
    *,
    source: str,
    target: str,
    source_ip: str | None,
) -> tuple[models.Webmention, bool]:
    """Validate, verify, and persist a pending mention. Returns (row, duplicate)."""
    source_parsed = parse_source_url(source)
    target_parsed, slug = parse_target_url(target)
    post = (await db.execute(select(models.Post).where(models.Post.slug == slug))).scalar_one_or_none()
    if post is None or not is_publicly_visible(post):
        raise WebmentionError("target_not_found", 404)
    if source_parsed.origin == target_parsed.origin:
        raise WebmentionError("source_must_be_external", 422)
    existing = (
        await db.execute(
            select(models.Webmention).where(
                models.Webmention.post_id == post.id,
                models.Webmention.source_url == source_parsed.canonical,
            )
        )
    ).scalar_one_or_none()
    target_canonical = f"{target_parsed.origin}/posts/{slug}"
    if existing is not None:
        await _revalidate_existing(
            db,
            existing,
            source_parsed,
            target_canonical,
            source_ip=source_ip,
        )
        return existing, True
    fetched = await asyncio.to_thread(fetch_source_page, source_parsed.canonical)
    mention = extract_source_mention(fetched.html, fetched.final_url, target_canonical)
    if mention is None:
        raise WebmentionError("source_does_not_link_target", 422)
    row = models.Webmention(
        post_id=post.id,
        source_url=source_parsed.canonical,
        target_url=target_canonical,
        source_title=mention.title,
        source_ip=source_ip,
        status="pending",
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = (
            await db.execute(
                select(models.Webmention).where(
                    models.Webmention.post_id == post.id,
                    models.Webmention.source_url == source_parsed.canonical,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, True
        raise
    await db.refresh(row)
    logger.info(
        "webmention_received",
        extra={"post_id": post.id, "source_host": source_parsed.hostname},
    )
    return row, False


async def _revalidate_existing(
    db: AsyncSession,
    existing: models.Webmention,
    source_parsed: ParsedHttpUrl,
    target_canonical: str,
    *,
    source_ip: str | None,
) -> None:
    """Apply receiver-side Update/Delete semantics on a duplicate Webmention.

    A source that still links the target refreshes the stored title in place
    without clearing its moderation status. A source that is gone (404/410) or
    no longer links the target is soft-deleted by marking the row rejected with
    a stable reason, so it disappears from the public list but stays visible in
    the admin queue. Transient fetch failures leave the existing row untouched.
    """
    if existing.status == "rejected" and existing.reject_reason not in SYSTEM_REMOVAL_REASONS:
        # Preserve an admin rejection; only system-removed rows are eligible to
        # return to pending when the source links the target again.
        return
    try:
        fetched = await asyncio.to_thread(fetch_source_page, source_parsed.canonical)
    except SourceGoneError:
        existing.status = "rejected"
        existing.reject_reason = "source_gone"
        existing.reviewed_at = utc_now_naive()
        if source_ip:
            existing.source_ip = source_ip
        await db.commit()
        await db.refresh(existing)
        logger.info(
            "webmention_removed",
            extra={"post_id": existing.post_id, "reason": "source_gone"},
        )
        return
    except WebmentionError:
        # Unreachable/invalid source during a duplicate: keep the last verified
        # state rather than deleting or failing the idempotent request.
        return
    mention = extract_source_mention(fetched.html, fetched.final_url, target_canonical)
    if mention is None:
        existing.status = "rejected"
        existing.reject_reason = "source_link_removed"
        existing.reviewed_at = utc_now_naive()
        if source_ip:
            existing.source_ip = source_ip
        await db.commit()
        await db.refresh(existing)
        logger.info(
            "webmention_removed",
            extra={"post_id": existing.post_id, "reason": "source_link_removed"},
        )
        return
    changed = False
    if mention.title != existing.source_title:
        existing.source_title = mention.title
        changed = True
    if source_ip and source_ip != existing.source_ip:
        existing.source_ip = source_ip
        changed = True
    if existing.status == "rejected" and existing.reject_reason in SYSTEM_REMOVAL_REASONS:
        existing.status = "pending"
        existing.reject_reason = None
        existing.reviewed_at = None
        changed = True
    if changed:
        await db.commit()
        await db.refresh(existing)
