#!/usr/bin/env python3
"""Assert the adapted Caddy config keeps the required route precedence/headers.

Reads the JSON produced by `caddy adapt --config infra/caddy/Caddyfile
--adapter caddyfile` and verifies the rules that cannot be expressed by
`caddy validate` alone: /api/og*, /api/cover*, and the media restore route must
precede the generic /api/* proxy, docs/preview routes must precede the catch-all
404/SPA handler, and the baseline/preview security headers must remain present.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _routes(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    for server in cfg["apps"]["http"]["servers"].values():
        routes = server.get("routes", [])
        for route in routes:
            for handler in route.get("handle", []):
                if handler.get("handler") == "subroute":
                    return handler["routes"]
    raise SystemExit("no Caddy subroute routes found")


def _paths(route: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    for matcher in route.get("match", []):
        result.update(matcher.get("path", []))
    return result


def _index(routes: list[dict[str, Any]], path: str) -> int:
    for index, route in enumerate(routes):
        if path in _paths(route):
            return index
    raise SystemExit(f"missing Caddy route for {path}")


def _header_sets(node: Any) -> list[dict[str, Any]]:
    """Collect every headers handler response `set` mapping in the config."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("handler") == "headers":
            response = node.get("response")
            if isinstance(response, dict) and isinstance(response.get("set"), dict):
                found.append(response["set"])
        for value in node.values():
            found.extend(_header_sets(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_header_sets(value))
    return found


def _header_value(headers: dict[str, Any], name: str) -> str | None:
    for key, values in headers.items():
        if key.lower() == name.lower():
            if isinstance(values, list) and values:
                return str(values[0])
            return str(values)
    return None


BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


def _check_headers(cfg: dict[str, Any], routes: list[dict[str, Any]]) -> None:
    header_sets = _header_sets(cfg)
    if not any(
        all(
            _header_value(headers, name) == value
            for name, value in BASE_HEADERS.items()
        )
        for headers in header_sets
    ):
        raise SystemExit("Caddy baseline security headers are missing or changed")
    if any(
        _header_value(headers, "X-XSS-Protection") is not None
        for headers in header_sets
    ):
        raise SystemExit("X-XSS-Protection must not be set")

    preview_routes = [
        route for route in routes if _paths(route) & {"/preview", "/preview/*"}
    ]
    if not preview_routes:
        raise SystemExit("missing Caddy route for /preview")
    preview_headers = [
        headers for route in preview_routes for headers in _header_sets(route)
    ]
    if not any(
        _header_value(headers, "Referrer-Policy") == "no-referrer"
        for headers in preview_headers
    ):
        raise SystemExit("/preview must set Referrer-Policy: no-referrer")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: check_routes.py <adapted-caddy.json>")
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    routes = _routes(cfg)

    api = _index(routes, "/api/*")
    assert _index(routes, "/api/og*") < api, "/api/og* must precede /api/*"
    assert _index(routes, "/api/cover*") < api, "/api/cover* must precede /api/*"
    assert _index(routes, "/api/admin/backup/media/restore") < api, (
        "media restore must precede /api/*"
    )

    doc_indices = [
        _index(routes, path) for path in ("/docs", "/redoc", "/openapi.json")
    ]
    catch_all = max(
        index
        for index, route in enumerate(routes)
        if not _paths(route) and route.get("handle")
    )
    assert max(doc_indices) < catch_all, "API docs 404 must precede the catch-all"
    assert _index(routes, "/preview") < catch_all, "/preview must precede the catch-all"
    assert _index(routes, "/preview/*") < catch_all, (
        "/preview/* must precede the catch-all"
    )
    docs_route = routes[doc_indices[0]]
    doc_handlers = [
        handler
        for sub in docs_route.get("handle", [])
        for handler in sub.get("routes", [{}])[0].get("handle", [])
    ]
    assert any(
        handler.get("handler") == "static_response"
        and handler.get("status_code") == 404
        for handler in doc_handlers
    ), "API docs route must respond 404"

    _check_headers(cfg, routes)
    print("Caddy route precedence and security headers OK")


if __name__ == "__main__":
    main()
