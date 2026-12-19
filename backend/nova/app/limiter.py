"""Shared rate limiter instance for the application."""

from __future__ import annotations

import hashlib
import ipaddress
import os
from functools import lru_cache

from slowapi import Limiter
from starlette.requests import Request

_IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Rate limit per minute, configurable via environment
RATE_LIMIT_READ = os.getenv("RATE_LIMIT_READ_PER_MINUTE", "120")
RATE_LIMIT_WRITE = os.getenv("RATE_LIMIT_WRITE_PER_MINUTE", "30")
RATE_LIMIT_AUTH = os.getenv("RATE_LIMIT_AUTH_PER_MINUTE", "10")
# Stricter than login: open reader signup is the classic spam/abuse surface, so
# account creation gets a tight per-IP bucket.
RATE_LIMIT_REGISTER = os.getenv("RATE_LIMIT_REGISTER_PER_MINUTE", "5")
# Newsletter subscribe is an UNAUTHENTICATED open entry that
# fires an outbound email on a fresh address — the same spam/abuse class as
# register, so it gets the same tight per-IP bucket instead of the looser
# RATE_LIMIT_WRITE. confirm/unsubscribe carry a secret token, so they are not
# an abuse surface and stay on RATE_LIMIT_WRITE.
RATE_LIMIT_NEWSLETTER = os.getenv("RATE_LIMIT_NEWSLETTER_PER_MINUTE", "5")
RATE_LIMIT_SEARCH = os.getenv("RATE_LIMIT_SEARCH_PER_MINUTE", "60")
RATE_LIMIT_COMMENT = os.getenv("RATE_LIMIT_COMMENT_PER_MINUTE", "20")
RATE_LIMIT_EXPORT = os.getenv("RATE_LIMIT_EXPORT_PER_MINUTE", "10")
# Preview links are scoped per admin (minting) and per token (opening), so a
# single noisy admin or shared link cannot exhaust another's bucket.
RATE_LIMIT_PREVIEW_MINT = os.getenv("RATE_LIMIT_PREVIEW_MINT_PER_MINUTE", "10")
RATE_LIMIT_PREVIEW_OPEN = os.getenv("RATE_LIMIT_PREVIEW_OPEN_PER_MINUTE", "60")

# Webmention receiver is unauthenticated and triggers an outbound source fetch;
# keep its per-IP bucket tight (and configurable).
RATE_LIMIT_WEBMENTION = os.getenv("RATE_LIMIT_WEBMENTION_PER_MINUTE", "10")
# AI translation draft generation invokes a paid external API on explicit
# admin action; keep the per-admin/IP bucket tight and configurable.
RATE_LIMIT_AI = os.getenv("RATE_LIMIT_AI_PER_MINUTE", "10")


def _xff_client(xff: str) -> str | None:
    """The original client IP from an X-Forwarded-For entry, or None.

    ``XFF`` is written by the trusted proxy but the header itself is
    client-supplied, so a forged entry can be any string — a 5000-char line
    (VARCHAR overflow -> DataError -> 500 on the ``ip_address``/``ip_key``
    columns *and* a malformed rate-limit key) or a chosen literal that spoofs
    someone else's bucket.

    Only trust the entry when it is a genuinely well-formed IP literal:
    ``ipaddress`` canonicalizes it (bounded, always ≤ 45 chars — comfortably
    inside the VARCHAR(50) columns), dedupes equivalent spellings of the same
    IPv6/4-mapped address, and rejects anything non-IP outright. Returns None
    for garbage so the caller can fall back to the peer.

    RFC 7239 nodes may carry a port (``203.0.113.9:8080``,
    ``[2001:db8::1]:443``) — nginx/frps/ingres add the client port when the
    client connected to the proxy over a distinct source port. Strip it before
    validation so a port-carrying entry is still recognized (its bare host is
    canonical, bounded, and deduped); otherwise it would fall back to the
    proxy peer and collapse every proxied client into one shared bucket.
    """
    token = xff.split(",")[0].strip()
    if not token:
        return None
    candidates = [token]
    if token.startswith("["):
        # [IPv6] or [IPv6]:port — the bracketed form can hold the bare address.
        end = token.find("]")
        if end == -1:
            return None
        candidates.append(token[1:end])
    else:
        # A trailing :port (only possible for v4-unbraced tokens; a bare IPv6
        # has colons throughout and validates on the first candidate).
        head, sep, _tail = token.rpartition(":")
        if sep:
            candidates.append(head)
    for cand in candidates:
        try:
            return str(ipaddress.ip_address(cand))
        except ValueError:
            continue
    return None


@lru_cache(maxsize=16)
def _parsed_trusted_networks(trusted: str) -> tuple[_IPNetwork, ...]:
    """Parse a comma-separated IP/CIDR list once per configured value.

    Invalid entries are ignored rather than making startup fail: a typo must
    degrade to the safe peer key, never crash every request.
    """
    networks: list[_IPNetwork] = []
    for entry in trusted.split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            if "/" in entry:
                networks.append(ipaddress.ip_network(entry, strict=False))
            else:
                address = ipaddress.ip_address(entry)
                networks.append(ipaddress.ip_network(f"{address}/{address.max_prefixlen}", strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _is_trusted_proxy(peer: str, trusted: str) -> bool:
    """True when ``peer`` is ``*``, an exact IP, or inside a trusted CIDR."""
    if trusted == "*":
        return True
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(
        peer_ip.version == network.version and peer_ip in network for network in _parsed_trusted_networks(trusted)
    )


def client_rate_key(request: Request) -> str:
    """Rate-limit key: the caller's real IP when it is knowable, else the peer.

    Slowapi's default ``get_remote_address`` returns only ``request.client.host``
    — the immediate TCP peer. Behind a single proxy (the Nuxt same-origin API
    proxy, or nginx) every client then collapses into one shared 429 bucket,
    and per-client abuse protection is lost.

    This resolver:

    * keeps that default (peer) when there is no X-Forwarded-For, or the peer
      is NOT a trusted proxy — so a direct client cannot spoof a fresh bucket
      by sending an X-Forwarded-For header;
    * only when the peer is trusted (``TRUSTED_PROXIES`` = comma-separated
      IPs/CIDRs, or ``*`` to trust any peer, e.g. a loopback-only
      single-gateway topology) uses the leftmost X-Forwarded-For entry — which is the original client per RFC 7239
      — but only when it is a well-formed IP literal (see ``_xff_client``); a
      non-IP entry is forged, so it falls back to the peer instead of being
      stored/spoofed.
    """
    peer = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for", "").strip()
    if not xff:
        return peer
    trusted = os.getenv("TRUSTED_PROXIES", "").strip()
    if _is_trusted_proxy(peer, trusted):
        return _xff_client(xff) or peer
    return peer


def admin_preview_mint_rate_key(request: Request) -> str:
    """Per-admin key for minting preview links.

    The bearer admin token's verified subject is the bucket key, so one admin
    hitting the limit cannot affect another admin behind the same proxy/IP.
    Invalid/missing/foreign-audience tokens fall back to the client-IP bucket
    so unauthenticated junk still shares a backstop (the endpoint still 401s).
    """
    from app import auth

    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token:
        user_id = auth.decode_admin_token_id(token)
        if user_id is not None:
            return f"preview-mint:admin:{user_id}"
    return f"preview-mint:ip:{client_rate_key(request)}"


def preview_open_rate_key(request: Request) -> str:
    """Per-token key for opening preview links (token hashed, never stored raw).

    Only a verifiably signed preview token gets its own bucket. An attacker
    could otherwise rotate arbitrary garbage tokens to mint fresh per-token
    buckets and send unlimited 404/JWT-parse traffic; invalid/tampered/expired
    tokens therefore share the client-IP bucket.
    """
    token = request.path_params.get("token")
    if isinstance(token, str) and token:
        from app import auth

        if auth.decode_post_preview_token(token) is not None or auth.decode_page_preview_token(token) is not None:
            digest = hashlib.sha256(token.encode()).hexdigest()
            return f"preview-open:token:{digest}"
    return f"preview-open:ip:{client_rate_key(request)}"


# Slowapi's in-process limiter is a fast per-worker backstop. The shared
# Valkey limiter is an async FastAPI dependency (app/rate_limit.py); keeping
# this one on MemoryStorage avoids a synchronous Redis call in the event loop.
# key_style="endpoint" keeps URL paths (which may carry preview JWTs) out of
# slowapi's memory keys and its "ratelimit exceeded" log line; the custom key
# functions still carry the admin/token identity.
limiter = Limiter(key_func=client_rate_key, key_style="endpoint")
