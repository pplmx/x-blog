import time
from collections.abc import Iterator
from contextlib import contextmanager
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import make_url

import app.auth  # ensures User model is in metadata
import app.models  # noqa: F401
from app.core.config import libpq_url, settings
from app.core.database import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Honour an explicit URL (set by app.core.migrations.run_migrations for tests on a
# throwaway DB); otherwise fall back to the configured database URL. Without
# this, passing sqlalchemy.url to the Config would be silently overridden and
# a test migration could not point at a temp database.
# Alembic's migration path uses a synchronous engine; accept the same async
# PostgreSQL driver URLs the app/worker accept by normalizing them to libpq.
url = libpq_url(config.get_main_option("sqlalchemy.url") or settings.database_url)
# ConfigParser interpolates ``%`` on set; escape it so percent-encoded
# PostgreSQL passwords survive the round-trip.
config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

target_metadata = Base.metadata

# PostgreSQL session-level advisory lock key shared by every migrator (backend
# startup, worker startup, CLI). Concurrent containers must not race the same
# Alembic version table; the lock is released when the migration process ends.
_MIGRATION_LOCK_KEY = 0x58424C4F47  # "XBLOG"


@contextmanager
def _serialized_migrations(url: str) -> Iterator[None]:
    if make_url(url).get_backend_name() != "postgresql":
        yield
        return
    lock_engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with lock_engine.connect() as lock_connection:
            connection = lock_connection.execution_options(isolation_level="AUTOCOMMIT")
            # Poll instead of blocking in SELECT pg_advisory_lock: a session
            # waiting on a blocking lock call keeps an active snapshot, which
            # stalls another migrator's CREATE INDEX CONCURRENTLY indefinitely.
            while not connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": _MIGRATION_LOCK_KEY}
            ).scalar():
                time.sleep(0.25)
            try:
                yield
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _MIGRATION_LOCK_KEY})
    finally:
        lock_engine.dispose()


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Build the engine from the explicitly-resolved URL. engine_from_config
    # reads get_section(), which does NOT include a sqlalchemy.url set via
    # Config.set_main_option (that populates attributes only) — falling back
    # to an empty "sqlite:///" would make every online migration fail with
    # "unable to open database file".
    url = config.get_main_option("sqlalchemy.url") or settings.database_url
    with _serialized_migrations(url):
        connectable = create_engine(url, poolclass=pool.NullPool)
        try:
            with connectable.connect() as connection:
                context.configure(connection=connection, target_metadata=target_metadata)
                with context.begin_transaction():
                    context.run_migrations()
        finally:
            connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
