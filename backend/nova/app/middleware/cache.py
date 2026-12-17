"""Default every API response to ``Cache-Control: no-store``.

Routes that want caching set their own ``Cache-Control``/ETag (see
``routers/conditional.py``); the middleware uses ``setdefault`` so it leaves
explicit headers untouched.
"""

from __future__ import annotations

from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import Response


async def add_cache_policy(request: Request, call_next: Callable) -> Response:
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    return response
