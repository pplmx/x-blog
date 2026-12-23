"""Helpers for split routers that preserve legacy limiter registration names."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.infra import limiter as limiter_module


def module_limiter(module_name: str) -> Callable[..., Callable[[Any], Any]]:
    """Build a ``limiter.limit`` decorator that registers under a legacy module.

    slowapi keys ``_route_limits`` by ``{func.__module__}.{func.__name__}`` at
    decoration time, and the shared rate-limit dependency resolves the same key
    from the mounted endpoint's ``__module__``. Keeping the legacy router module
    name preserves both contracts while route code lives in domain modules.
    """

    def limit(*args: Any, **kwargs: Any) -> Callable[[Any], Any]:
        def decorator(func: Any) -> Any:
            func.__module__ = module_name
            return limiter_module.limiter.limit(*args, **kwargs)(func)

        return decorator

    return limit


admin_limit = module_limiter("app.routers.admin")
reader_limit = module_limiter("app.routers.reader")
