"""Runtime lifecycle dependencies.

FastAPI 0.166 executes ``Depends(..., scope="lifespan")`` dependencies when
the application starts, not once per request.  ``runtime_lifespan`` is the
marker such a dependency depends on: its yield is reached only after the
application's startup phase has completed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator


async def runtime_lifespan() -> AsyncIterator[None]:
    """Yield once application startup has finished.

    Routes that must not run before startup work (migrations, shared-state
    initialisation) can depend on this function.  Every request then uses the
    already-created scope instead of re-running it.
    """
    yield
