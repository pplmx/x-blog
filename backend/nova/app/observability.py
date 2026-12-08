"""Application-level Prometheus metrics and their ASGI middleware.

The app runs uvicorn with multiple workers in production. In-process counters
would expose only the worker that happens to handle a scrape, so request and
L2-cache series are written through prometheus_client's multiprocess backend
when ``PROMETHEUS_MULTIPROC_DIR`` is configured. Without that directory the
same definitions work as ordinary per-process metrics for development and
tests.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Histogram, generate_latest, multiprocess
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# prometheus_client reads this variable when the first metric is created. The
# directory is intentionally optional: a single-worker dev process should not
# need a writable shared directory just to expose request metrics.
_MULTIPROC_DIR = os.getenv("PROMETHEUS_MULTIPROC_DIR", "").strip()
if _MULTIPROC_DIR:
    Path(_MULTIPROC_DIR).mkdir(parents=True, exist_ok=True)

REQUEST_TOTAL = Counter(
    "xblog_http_requests_total",
    "HTTP requests handled by the application.",
    ["method", "path", "status"],
    registry=REGISTRY,
)
REQUEST_DURATION = Histogram(
    "xblog_http_request_duration_seconds",
    "HTTP request duration in seconds, measured through the response headers.",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
    registry=REGISTRY,
)
L2_TOTAL = Counter(
    "xblog_cache_l2_requests_total",
    "L2 cache lookups by namespace and outcome.",
    ["namespace", "result"],
    registry=REGISTRY,
)


def record_l2(namespace: str, result: str) -> None:
    """Record one L2 lookup outcome: hit, miss, disabled, or error."""
    L2_TOTAL.labels(namespace=namespace, result=result).inc()


def _scrape_registry() -> CollectorRegistry | None:
    """Return a registry that aggregates every multiprocess worker."""
    if not _MULTIPROC_DIR:
        return None
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return registry


def render() -> str:
    """Render application metrics in Prometheus text exposition format."""
    registry = _scrape_registry()
    if registry is None:
        return generate_latest(REGISTRY).decode()
    return generate_latest(registry).decode()


def mark_process_dead() -> None:
    """Drop this worker's metric files on graceful shutdown."""
    if _MULTIPROC_DIR:
        multiprocess.mark_process_dead(os.getpid())


class MetricsMiddleware(BaseHTTPMiddleware):
    """Count every application request using the matched route template."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # A scrape must not recursively count itself (and must stay cheap).
        if request.url.path == "/metrics":
            return await call_next(request)

        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", None) or "__unmatched__"
            method = request.method
            REQUEST_TOTAL.labels(method=method, path=path, status=str(status)).inc()
            REQUEST_DURATION.labels(method=method, path=path).observe(time.perf_counter() - started)
