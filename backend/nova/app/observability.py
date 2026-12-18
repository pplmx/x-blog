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
SEARCH_ROUTE_TOTAL = Counter(
    "xblog_search_route_total",
    "CJK search route decisions by outcome and reason.",
    ["route", "reason"],
    registry=REGISTRY,
)
SEARCH_ROUTE_PLAN_SECONDS = Histogram(
    "xblog_search_route_plan_seconds",
    "Time spent deciding the CJK search route (excluding the search query).",
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
    registry=REGISTRY,
)
SEARCH_ROUTE_CANDIDATES = Histogram(
    "xblog_search_route_candidates",
    "Candidate upper bound counted while deciding the CJK search route.",
    buckets=(0, 1, 10, 100, 1_000, 5_000, 10_000, 20_000, 50_000, 100_000),
    registry=REGISTRY,
)
AGENT_REQUESTS_TOTAL = Counter(
    "xblog_agent_requests_total",
    "Public agent surface requests by surface and outcome.",
    ["surface", "outcome"],
    registry=REGISTRY,
)
AGENT_REQUEST_DURATION = Histogram(
    "xblog_agent_request_duration_seconds",
    "Duration of public agent surface requests by surface.",
    ["surface"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
    registry=REGISTRY,
)
AGENT_MCP_TOOL_CALLS_TOTAL = Counter(
    "xblog_agent_mcp_tool_calls_total",
    "Read-only MCP tool calls by tool and outcome.",
    ["tool", "outcome"],
    registry=REGISTRY,
)
WEB_VITAL_LCP = Histogram(
    "xblog_web_vital_lcp_milliseconds",
    "Browser LCP values reported by the web-vitals beacon.",
    ["rating", "route"],
    buckets=(250, 500, 1_000, 1_500, 2_500, 3_000, 4_000, 6_000, 10_000, 20_000, 60_000),
    registry=REGISTRY,
)
WEB_VITAL_INP = Histogram(
    "xblog_web_vital_inp_milliseconds",
    "Browser INP values reported by the web-vitals beacon.",
    ["rating", "route"],
    buckets=(25, 50, 100, 150, 200, 300, 500, 750, 1_000, 2_000, 5_000),
    registry=REGISTRY,
)
WEB_VITAL_CLS = Histogram(
    "xblog_web_vital_cls_score",
    "Browser CLS values reported by the web-vitals beacon.",
    ["rating", "route"],
    buckets=(0.01, 0.05, 0.1, 0.15, 0.25, 0.4, 0.6, 1, 2, 5),
    registry=REGISTRY,
)
WEB_VITAL_TTFB = Histogram(
    "xblog_web_vital_ttfb_milliseconds",
    "Browser TTFB values reported by the web-vitals beacon.",
    ["rating", "route"],
    buckets=(50, 100, 200, 400, 800, 1_200, 1_800, 3_000, 5_000, 10_000),
    registry=REGISTRY,
)
_WEB_VITAL_HISTOGRAMS = {
    "LCP": WEB_VITAL_LCP,
    "INP": WEB_VITAL_INP,
    "CLS": WEB_VITAL_CLS,
    "TTFB": WEB_VITAL_TTFB,
}


def record_l2(namespace: str, result: str) -> None:
    """Record one L2 lookup outcome: hit, miss, disabled, or error."""
    L2_TOTAL.labels(namespace=namespace, result=result).inc()


def record_web_vital(name: str, value: float, rating: str, route: str = "other") -> None:
    """Record one browser Core Web Vital without retaining page or reader data.

    ``route`` is a small fixed bucket (home/post/search/admin/reader/content/
    other), never the full pathname, so label cardinality stays bounded.
    """
    histogram = _WEB_VITAL_HISTOGRAMS.get(name)
    if histogram is not None:
        histogram.labels(rating=rating, route=route).observe(max(0.0, value))


def record_search_route(route: str, reason: str, candidate_count: int | None, plan_ms: float) -> None:
    """Record one CJK route decision without exposing the search term.

    ``route`` and ``reason`` are a small fixed vocabulary from the planner;
    keeping them as labels keeps cardinality bounded. The candidate histogram
    is observed only when the planner counted candidates, so fallback paths
    that skip the count are not distorted by a synthetic zero.
    """
    SEARCH_ROUTE_TOTAL.labels(route=route, reason=reason).inc()
    SEARCH_ROUTE_PLAN_SECONDS.observe(max(0.0, plan_ms) / 1000.0)
    if candidate_count is not None:
        SEARCH_ROUTE_CANDIDATES.observe(candidate_count)


def record_agent_request(surface: str, outcome: str, elapsed_seconds: float) -> None:
    """Record one public agent surface request (surface/outcome are fixed sets)."""
    AGENT_REQUESTS_TOTAL.labels(surface=surface, outcome=outcome).inc()
    AGENT_REQUEST_DURATION.labels(surface=surface).observe(max(0.0, elapsed_seconds))


def record_agent_tool_call(tool: str, outcome: str) -> None:
    """Record one read-only MCP tool call without retaining arguments or slugs."""
    AGENT_MCP_TOOL_CALLS_TOTAL.labels(tool=tool, outcome=outcome).inc()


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
