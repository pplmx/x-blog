"""Tests for the Alembic-based startup schema path.

The app now migrates to head via ``app.core.migrations.run_migrations`` instead of
``Base.metadata.create_all``. The baseline migration is self-adopting, so it
must upgrade a create_all-era SQLite DB in place — reproducing the reported
bug where a stale dev DB missing ``users.token_version`` failed admin login
with ``no such column``.
"""

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.migrations import run_migrations


@pytest.fixture()
def stale_sqlite_url(tmp_path: Path) -> str:
    """A create_all-era SQLite DB missing users.token_version (schema drift)."""
    db_path = tmp_path / "stale.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username VARCHAR(50) NOT NULL UNIQUE,
                password VARCHAR(200) NOT NULL,
                is_superuser BOOLEAN,
                created_at DATETIME
            );
            """
        )
        conn.commit()
    finally:
        conn.close()
    return f"sqlite:///{db_path}"


def _file(url: str) -> str:
    return url.removeprefix("sqlite:///")


def _query(url: str, sql: str, params: tuple = ()):
    conn = sqlite3.connect(_file(url))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


async def test_upgrade_adds_missing_column(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)

    cols = {row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(users)")}
    assert "token_version" in cols

    # The login query ("SELECT ... token_version FROM users WHERE username=?")
    # now succeeds against the upgraded DB.
    rows = _query(
        stale_sqlite_url,
        "SELECT id, username, token_version FROM users WHERE username = ?",
        ("admin",),
    )
    assert rows == []


async def test_upgrade_is_idempotent(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)
    run_migrations(db_url=stale_sqlite_url)

    cols = [row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(users)")]
    assert cols.count("token_version") == 1


async def test_upgrade_creates_audit_logs_idempotently(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)
    run_migrations(db_url=stale_sqlite_url)

    tables = {row[0] for row in _query(stale_sqlite_url, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "audit_logs" in tables
    cols = [row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(audit_logs)")]
    assert cols == [
        "id",
        "created_at",
        "actor_id",
        "actor_role",
        "action",
        "target_summary",
        "metadata_json",
    ]
    indexes = {row[1] for row in _query(stale_sqlite_url, "PRAGMA index_list(audit_logs)")}
    assert {
        "ix_audit_logs_id",
        "ix_audit_logs_created_at",
        "ix_audit_logs_actor_id",
        "ix_audit_logs_action",
    }.issubset(indexes)


async def test_upgrade_creates_post_templates_table(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)
    run_migrations(db_url=stale_sqlite_url)

    tables = {row[0] for row in _query(stale_sqlite_url, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "post_templates" in tables
    cols = [row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(post_templates)")]
    assert cols == [
        "id",
        "name",
        "description",
        "title",
        "slug",
        "body",
        "category_name",
        "tags_json",
        "series_slug",
        "created_at",
        "updated_at",
    ]
    indexes = {row[1] for row in _query(stale_sqlite_url, "PRAGMA index_list(post_templates)")}
    assert {"ix_post_templates_id", "ix_post_templates_name"}.issubset(indexes)


async def test_upgrade_adds_avatar_url_to_reader_accounts(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)

    cols = {row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(reader_accounts)")}
    assert "avatar_url" in cols


async def test_upgrade_adds_media_metadata_table(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)
    run_migrations(db_url=stale_sqlite_url)

    columns = {row[1]: row for row in _query(stale_sqlite_url, "PRAGMA table_info(media_metadata)")}
    assert set(columns) == {"url", "alt_text", "caption", "updated_at"}
    assert columns["url"][5] == 1


async def test_avatar_url_migration_is_idempotent(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)
    run_migrations(db_url=stale_sqlite_url)

    cols = [row[1] for row in _query(stale_sqlite_url, "PRAGMA table_info(reader_accounts)")]
    assert cols.count("avatar_url") == 1


async def test_upgrade_stamps_alembic_version(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)

    version = _query(stale_sqlite_url, "SELECT version_num FROM alembic_version")
    assert version and version[0][0]  # reaches head


async def test_upgrade_adds_reading_history_pagination_index(stale_sqlite_url: str):
    run_migrations(db_url=stale_sqlite_url)

    indexes = {row[1] for row in _query(stale_sqlite_url, "PRAGMA index_list(reading_history)")}
    assert "ix_reading_history_reader_viewed_post" in indexes

    columns = [
        row[2]
        for row in _query(
            stale_sqlite_url,
            "PRAGMA index_info(ix_reading_history_reader_viewed_post)",
        )
    ]
    assert columns == ["reader_id", "viewed_at", "post_id"]


async def test_history_pagination_index_is_created_concurrently_on_postgres(monkeypatch):
    from migrations.versions import m2e7a9c1d3f5_add_reading_history_pagination_index as migration

    class Dialect:
        name = "postgresql"

    class ScalarResult:
        @staticmethod
        def scalar():
            return None

    class Bind:
        dialect = Dialect()

        @staticmethod
        def execute(*_args, **_kwargs):
            return ScalarResult()

    class Inspector:
        @staticmethod
        def has_table(_table_name):
            return True

        @staticmethod
        def get_indexes(_table_name):
            return []

    entered_autocommit = False

    @contextmanager
    def autocommit_block():
        nonlocal entered_autocommit
        entered_autocommit = True
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    create_kwargs = {}

    def capture_create_index(*_args, **kwargs):
        create_kwargs.update(kwargs)

    monkeypatch.setattr(migration.op, "get_bind", lambda: Bind())
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "create_index", capture_create_index)
    monkeypatch.setattr(migration.sa, "inspect", lambda _bind: Inspector())

    migration.upgrade()

    assert entered_autocommit is True
    assert create_kwargs["postgresql_concurrently"] is True


async def test_history_pagination_index_rebuilds_invalid_postgres_index(monkeypatch):
    from migrations.versions import m2e7a9c1d3f5_add_reading_history_pagination_index as migration

    class Dialect:
        name = "postgresql"

    class ScalarResult:
        @staticmethod
        def scalar():
            return False

    class Bind:
        dialect = Dialect()

        @staticmethod
        def execute(*_args, **_kwargs):
            return ScalarResult()

    class Inspector:
        @staticmethod
        def has_table(_table_name):
            return True

        @staticmethod
        def get_indexes(_table_name):
            return [{"name": migration.INDEX_NAME}]

    operations = []

    @contextmanager
    def autocommit_block():
        operations.append("autocommit")
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: Bind())
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.sa, "inspect", lambda _bind: Inspector())
    monkeypatch.setattr(migration.op, "drop_index", lambda *_args, **_kwargs: operations.append("drop"))
    monkeypatch.setattr(migration.op, "create_index", lambda *_args, **_kwargs: operations.append("create"))

    migration.upgrade()

    assert operations == ["autocommit", "drop", "create"]


async def test_redundant_indexes_are_removed_from_create_all_era_schema(monkeypatch):
    from migrations.versions import n3f8b0d2e4a6_remove_redundant_admin_push_endpoint_index as migration

    class Dialect:
        name = "sqlite"

    class Bind:
        dialect = Dialect()

    existing = {
        "comment_subscriptions": [{"name": "ix_comment_subscriptions_id", "unique": False}],
        "admin_push_subscriptions": [
            {"name": "ix_admin_push_subscriptions_id", "unique": False},
            {"name": "ix_admin_push_subscriptions_endpoint", "unique": False},
        ],
        "post_views_daily": [{"name": "ix_post_views_daily_id", "unique": False}],
    }

    class Inspector:
        @staticmethod
        def has_table(table_name):
            return table_name in existing

        @staticmethod
        def get_indexes(table_name):
            return existing[table_name]

    dropped = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: Bind())
    monkeypatch.setattr(migration.sa, "inspect", lambda _bind: Inspector())
    monkeypatch.setattr(
        migration.op,
        "drop_index",
        lambda index_name, *, table_name, **_kwargs: dropped.append((table_name, index_name)),
    )

    migration.upgrade()

    assert dropped == [
        ("comment_subscriptions", "ix_comment_subscriptions_id"),
        ("admin_push_subscriptions", "ix_admin_push_subscriptions_id"),
        ("admin_push_subscriptions", "ix_admin_push_subscriptions_endpoint"),
        ("post_views_daily", "ix_post_views_daily_id"),
    ]


# ---------------------------------------------------------------------------
# Post-search tsvector GIN index (perf, PG-only — see the migration module):
# the ASCII tsvector path in crud.search_posts computed to_tsvector over the
# whole posts table per query (multi-second searches at ~5k posts) because no
# index drove the @@ match. A functional GIN index on the exact query
# expression fixes it (measured 2.8s+ -> ~2ms); it is migration-only because a
# __table_args__ Index would make SQLite create_all evaluate to_tsvector and
# fail. SQLite must be a no-op; PG must be concurrent + idempotent.
# ---------------------------------------------------------------------------


class _CreateIndex_AutocommitContext:
    """Shared autocommit-block helper so the two PG cases can assert there."""

    entered = False


def _tsvector_bind(index_exists: bool, dialect: str = "postgresql"):
    class Dialect:
        name = dialect

    class Result:
        @staticmethod
        def scalar():
            return 1 if index_exists else None

    class Bind:
        dialect = Dialect()

        @staticmethod
        def execute(*_args, **_kwargs):
            return Result()

    return Bind()


async def test_posts_tsvector_index_created_concurrently_on_postgres(monkeypatch):
    from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as migration

    _CreateIndex_AutocommitContext.entered = False
    executed = []

    @contextmanager
    def autocommit_block():
        _CreateIndex_AutocommitContext.entered = True
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()

    assert _CreateIndex_AutocommitContext.entered is True
    assert executed and "USING gin" in executed[0]
    assert migration.INDEX_NAME in executed[0]


async def test_posts_tsvector_index_skipped_when_present_on_postgres(monkeypatch):
    """Idempotency: an already-created index must not re-run CREATE INDEX
    CONCURRENTLY (which would error with 'already exists')."""
    from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as migration

    executed = []

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=True))
    monkeypatch.setattr(migration.op, "get_context", lambda: object())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()

    assert executed == []


async def test_posts_tsvector_index_is_noop_on_sqlite(monkeypatch):
    """SQLite (the default test back) lacks to_tsvector/GIN and uses the ILIKE
    substring branch — the migration must not attempt PG-only DDL there."""
    from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as migration

    executed = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False, dialect="sqlite"))
    monkeypatch.setattr(migration.op, "get_context", lambda: object())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()
    assert executed == []


async def test_posts_tsvector_index_downgrade_drops_on_postgres(monkeypatch):
    from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as migration

    executed = []

    @contextmanager
    def autocommit_block():
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=True))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.downgrade()

    assert executed and "DROP INDEX CONCURRENTLY" in executed[0]


# ---------------------------------------------------------------------------
# Audio-transcript tsvector GIN index (perf, PG-only):
# the second functional index covers to_tsvector('english', COALESCE(
# audio_transcript, '')) so the ASCII search OR expression can use a BitmapOr
# across the content and transcript indexes. SQLite is a no-op; PG creation
# and downgrade stay concurrent and idempotent.
# ---------------------------------------------------------------------------


async def test_audio_transcript_tsvector_index_created_concurrently_on_postgres(monkeypatch):
    from migrations.versions import b9d1e3f5a7c9_add_audio_transcript_tsvector_gin_index as migration

    executed = []

    @contextmanager
    def autocommit_block():
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()

    assert executed and "USING gin" in executed[0]
    assert "COALESCE(audio_transcript, '')" in executed[0]
    assert migration.INDEX_NAME in executed[0]


async def test_audio_transcript_tsvector_index_skipped_when_present_on_postgres(monkeypatch):
    from migrations.versions import b9d1e3f5a7c9_add_audio_transcript_tsvector_gin_index as migration

    executed = []

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=True))
    monkeypatch.setattr(migration.op, "get_context", lambda: object())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()

    assert executed == []


async def test_audio_transcript_tsvector_index_is_noop_on_sqlite(monkeypatch):
    from migrations.versions import b9d1e3f5a7c9_add_audio_transcript_tsvector_gin_index as migration

    executed = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False, dialect="sqlite"))
    monkeypatch.setattr(migration.op, "get_context", lambda: object())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()
    assert executed == []


async def test_audio_transcript_tsvector_index_downgrade_drops_on_postgres(monkeypatch):
    from migrations.versions import b9d1e3f5a7c9_add_audio_transcript_tsvector_gin_index as migration

    executed = []

    @contextmanager
    def autocommit_block():
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=True))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.downgrade()

    assert executed and "DROP INDEX CONCURRENTLY" in executed[0]
    assert migration.INDEX_NAME in executed[0]


async def test_audio_transcript_trgm_index_created_on_postgres(monkeypatch):
    from migrations.versions import c1e3f5a7b9d2_add_audio_transcript_trgm_index as migration

    executed = []

    @contextmanager
    def autocommit_block():
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()

    assert any("CREATE EXTENSION IF NOT EXISTS pg_trgm" in stmt for stmt in executed)
    assert any("USING gin (audio_transcript gin_trgm_ops)" in stmt for stmt in executed)
    assert any(migration.INDEX_NAME in stmt for stmt in executed)


async def test_audio_transcript_trgm_index_is_noop_on_sqlite(monkeypatch):
    from migrations.versions import c1e3f5a7b9d2_add_audio_transcript_trgm_index as migration

    executed = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=False, dialect="sqlite"))
    monkeypatch.setattr(migration.op, "get_context", lambda: object())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.upgrade()
    assert executed == []


async def test_audio_transcript_trgm_index_downgrade_drops_on_postgres(monkeypatch):
    from migrations.versions import c1e3f5a7b9d2_add_audio_transcript_trgm_index as migration

    executed = []

    @contextmanager
    def autocommit_block():
        yield

    class Context:
        pass

    Context.autocommit_block = staticmethod(autocommit_block)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _tsvector_bind(index_exists=True))
    monkeypatch.setattr(migration.op, "get_context", lambda: Context())
    monkeypatch.setattr(migration.op, "execute", lambda stmt: executed.append(str(stmt)))

    migration.downgrade()

    assert executed and "DROP INDEX CONCURRENTLY IF EXISTS" in executed[0]
    assert migration.INDEX_NAME in executed[0]


@pytest.fixture()
def stale_bookmark_sqlite_url(tmp_path: Path) -> str:
    """A create_all-era SQLite DB whose reader_bookmarks lacks the done column.

    The reader_bookmarks table is created by the app's pre schema
    (reader_id/post_id/folder_id/created_at, no done) and already holds rows —
    the migration must add done defaulting existing rows to To-read.
    """
    db_path = tmp_path / "stale_bookmark.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE reader_bookmarks (
                id INTEGER PRIMARY KEY,
                reader_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                folder_id INTEGER,
                created_at DATETIME
            );
            INSERT INTO reader_bookmarks (id, reader_id, post_id, folder_id, created_at)
            VALUES (1, 1, 1, NULL, '2026-01-01 00:00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()
    return f"sqlite:///{db_path}"


async def test_bookmark_done_migration_defaults_existing_rows_to_toread(stale_bookmark_sqlite_url: str) -> None:
    """Round 361: existing bookmarks must read back To-read after upgrade.

    Guards the dialect-safe default: SQLite must store a real false (DEFAULT 0),
    NOT the TEXT literal 'false' — the string form is read back as True by bool()
    and is invisible to the integer-bound.is_ filter.
    """
    run_migrations(db_url=stale_bookmark_sqlite_url)

    cols = {row[1] for row in _query(stale_bookmark_sqlite_url, "PRAGMA table_info(reader_bookmarks)")}
    assert "done" in cols

    # The raw stored default is 0 (real false), not the TEXT 'false'.
    assert _query(stale_bookmark_sqlite_url, "SELECT done FROM reader_bookmarks") == [(0,)]


@pytest.fixture()
def stale_account_public_likes_url(tmp_path: Path) -> str:
    """A create_all-era SQLite DB whose reader_accounts lacks public_likes."""
    db_path = tmp_path / "stale_plikes.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE reader_accounts (
                id INTEGER PRIMARY KEY,
                email VARCHAR(255) NOT NULL UNIQUE,
                password VARCHAR(200) NOT NULL,
                display_name VARCHAR(100),
                bio VARCHAR(500),
                avatar_url VARCHAR(500),
                created_at DATETIME,
                updated_at DATETIME
            );
            INSERT INTO reader_accounts (id, email, password, created_at)
            VALUES (1, 'seed@example.com', 'hash', '2026-01-01 00:00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()
    return f"sqlite:///{db_path}"


async def test_public_likes_migration_defaults_existing_readers_private(stale_account_public_likes_url: str) -> None:
    """Round 360: existing readers must read back private after upgrade.

    Same dialect-guard as the done column above: sa.false() stores DEFAULT 0 on
    SQLite so an opted-out reader never accidentally reads public_likes=True.
    """
    run_migrations(db_url=stale_account_public_likes_url)

    cols = {row[1] for row in _query(stale_account_public_likes_url, "PRAGMA table_info(reader_accounts)")}
    assert "public_likes" in cols
    assert _query(stale_account_public_likes_url, "SELECT public_likes FROM reader_accounts") == [(0,)]


def _upgrade_to(url: str, revision: str) -> None:
    """Apply one revision ceiling to a scratch DB (data-migration tests)."""
    from alembic import command
    from alembic.config import Config

    from app.core.migrations import _ALEMBIC_INI, _MIGRATIONS_DIR

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, revision)


async def test_scheduled_fanout_migration_stamps_only_due_posts(tmp_path: Path):
    """The one-time deploy backfill must suppress historical due posts only."""
    db_path = tmp_path / "scheduled-cutover.db"
    url = f"sqlite:///{db_path}"
    _upgrade_to(url, "2065ae69c25e")

    conn = sqlite3.connect(db_path)
    try:
        now = datetime.now(UTC).replace(tzinfo=None)
        past = (now - timedelta(days=1)).isoformat(sep=" ")
        future = (now + timedelta(days=1)).isoformat(sep=" ")
        conn.execute(
            "INSERT INTO posts (title, slug, content, published, publish_at, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("due", "migration-due", "x", 1, past, past, past),
        )
        conn.execute(
            "INSERT INTO posts (title, slug, content, published, publish_at, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("future", "migration-future", "x", 1, future, past, past),
        )
        conn.commit()
    finally:
        conn.close()

    _upgrade_to(url, "head")

    rows = dict(_query(url, "SELECT slug, new_post_notified_at FROM posts"))
    assert rows["migration-due"] is not None
    assert rows["migration-future"] is None


async def test_slug_redirect_flags_migration_preserves_existing_auto_rows(tmp_path: Path):
    """Existing slug_redirects rows become automatic + enabled after upgrade."""
    db_path = tmp_path / "redirect-flags.db"
    url = f"sqlite:///{db_path}"
    _upgrade_to(url, "a9d1e3f5b7c9")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO slug_redirects (kind, old_slug, new_slug, created_at) "
            "VALUES ('post', 'existing-old', 'existing-new', '2026-01-01 00:00:00')"
        )
        conn.commit()
    finally:
        conn.close()

    _upgrade_to(url, "head")
    _upgrade_to(url, "head")

    columns = {row[1] for row in _query(url, "PRAGMA table_info(slug_redirects)")}
    assert {"is_manual", "enabled"} <= columns
    assert _query(url, "SELECT old_slug, is_manual, enabled FROM slug_redirects") == [("existing-old", 0, 1)]
