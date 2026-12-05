"""Shared rate limiter instance for the application."""

from __future__ import annotations

import ipaddress
import os
import time

from limits.storage import SCHEMES, MemoryStorage, Storage, storage_from_string
from slowapi import Limiter
from starlette.requests import Request

from app.middleware.logging import get_logger

logger = get_logger(__name__)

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
    * only when the peer is trusted (``TRUSTED_PROXIES`` = comma-separated IPs,
      or ``*`` to trust any peer, e.g. a single-gateway dev topology) uses the
      leftmost X-Forwarded-For entry — which is the original client per RFC 7239
      — but only when it is a well-formed IP literal (see ``_xff_client``); a
      non-IP entry is forged, so it falls back to the peer instead of being
      stored/spoofed.
    """
    peer = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for", "").strip()
    if not xff:
        return peer
    trusted = os.getenv("TRUSTED_PROXIES", "").strip()
    if trusted == "*" or peer in {p.strip() for p in trusted.split(",") if p.strip()}:
        return _xff_client(xff) or peer
    return peer


class FallbackStorage(Storage):
    """Shared Redis/Valkey limiter storage with a per-process safety net.

    Every limits operation tries Valkey first. A connection/command failure
    trips a 30-second circuit breaker and serves the same call from an
    in-process ``MemoryStorage`` instead, so an outage degrades to per-worker
    buckets rather than 500s or a disabled limiter. ``check()`` always reports
    healthy: slowapi's own fallback would bypass the per-route limits this
    wrapper is here to preserve.
    """

    def __init__(self, uri: str, **options: float | str | bool) -> None:
        # uri is "fallback+redis://host:6379/0"; the limits storage factory
        # needs the inner scheme.
        inner = uri.split("+", 1)[1]
        self._primary = storage_from_string(inner, **options)
        self._fallback = MemoryStorage()
        self._dead_until = 0.0
        self._reported = False

    def _call(self, method: str, *args: object, **kwargs: object):
        if time.monotonic() < self._dead_until:
            return getattr(self._fallback, method)(*args, **kwargs)
        try:
            result = getattr(self._primary, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 — any transport error trips the breaker
            self._dead_until = time.monotonic() + 30
            if not self._reported:
                logger.warning("rate-limit storage unavailable; using in-memory fallback: %s", exc)
                self._reported = True
            return getattr(self._fallback, method)(*args, **kwargs)
        self._reported = False
        return result

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: self._call(name, *args, **kwargs)

    @property
    def base_exceptions(self):
        return self._primary.base_exceptions

    def incr(self, *args: object, **kwargs: object):
        return self._call("incr", *args, **kwargs)

    def get(self, *args: object, **kwargs: object):
        return self._call("get", *args, **kwargs)

    def get_expiry(self, *args: object, **kwargs: object):
        return self._call("get_expiry", *args, **kwargs)

    def clear(self, *args: object, **kwargs: object):
        return self._call("clear", *args, **kwargs)

    def check(self) -> bool:
        """The wrapper itself is always available (primary or fallback)."""
        return True

    def reset(self) -> None:
        self._call("reset")
        self._fallback.reset()


SCHEMES["fallback+redis"] = FallbackStorage
SCHEMES["fallback+rediss"] = FallbackStorage


def _shared_limiter() -> Limiter:
    """Build the limiter, sharing counters through Valkey when configured."""
    uri = os.getenv("VALKEY_URL", "").strip()
    if not uri:
        return Limiter(key_func=client_rate_key)
    if uri.startswith("valkey://"):
        inner = "redis://" + uri[len("valkey://") :]
    elif uri.startswith(("redis://", "rediss://")):
        inner = uri
    else:
        logger.warning("VALKEY_URL must use redis://, rediss://, or valkey://; rate limits stay per-process")
        return Limiter(key_func=client_rate_key)
    timeout = float(os.getenv("VALKEY_TIMEOUT", "0.5"))
    return Limiter(
        key_func=client_rate_key,
        storage_uri=f"fallback+{inner}",
        storage_options={
            "socket_connect_timeout": str(timeout),
            "socket_timeout": str(timeout),
        },
    )


# Shared limiter instance — import this in routers and main.py
limiter = _shared_limiter()
