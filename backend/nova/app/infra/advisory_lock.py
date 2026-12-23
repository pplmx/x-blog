"""Dedicated-connection PostgreSQL advisory locks for periodic jobs.

Session-level advisory locks live on the pooled connection that acquired them.
Running the lock on the request/worker AsyncSession couples its lifetime to
business transactions: an aborted transaction makes the later
``pg_advisory_unlock`` raise ``PendingRollbackError`` and can strand the lock on
the returned pool connection. Jobs instead borrow a dedicated AUTOCOMMIT
connection for the lease, perform DB work on their normal session, and always
close the lease connection in ``finally`` (closing a PostgreSQL session also
releases any remaining session-level advisory locks).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession


@dataclass(frozen=True)
class AdvisoryLockLease:
    """Result of a non-blocking advisory-lock attempt."""

    connection: AsyncConnection | None
    acquired: bool


async def acquire_advisory_lock(db: AsyncSession, key: int) -> AdvisoryLockLease:
    """Try to take a PostgreSQL advisory lock on a dedicated connection.

    Non-PostgreSQL backends (SQLite tests/development) are single-process by
    construction and return a no-op acquired lease without opening anything.
    """
    if db.get_bind().dialect.name != "postgresql":
        return AdvisoryLockLease(connection=None, acquired=True)
    bind = db.bind
    if isinstance(bind, AsyncConnection):
        engine = bind.engine
    elif isinstance(bind, AsyncEngine):
        engine = bind
    else:  # pragma: no cover - AsyncSession on an unsupported sync bind
        raise RuntimeError("advisory locks require an async SQLAlchemy engine")
    connection = await engine.connect()
    try:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        acquired = bool((await connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})).scalar())
    except Exception:
        await connection.close()
        raise
    if not acquired:
        await connection.close()
        return AdvisoryLockLease(connection=None, acquired=False)
    return AdvisoryLockLease(connection=connection, acquired=True)


async def release_advisory_lock(lease: AdvisoryLockLease, key: int) -> None:
    """Unlock and close the dedicated connection; never mask caller errors."""
    connection = lease.connection
    if connection is None:
        return
    try:
        await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    except Exception:  # noqa: BLE001 — close() below releases the session lock
        pass
    finally:
        await connection.close()
