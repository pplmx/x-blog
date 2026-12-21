import sqlite3
from pathlib import Path

from app.core.migrations import run_migrations


def _upgrade_to(url: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    from app.core.migrations import _ALEMBIC_INI, _MIGRATIONS_DIR

    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, revision)


def _query(url: str, sql: str):
    path = url.removeprefix("sqlite:///")
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _seed_legacy_languageless_db(tmp_path: Path) -> tuple[str, Path]:
    db_path = tmp_path / "legacy-post-language.db"
    url = f"sqlite:///{db_path}"
    _upgrade_to(url, "c8f1a3b5d7e9")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO posts (title, slug, content, published, created_at, updated_at) "
            "VALUES (?, ?, ?, 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00')",
            ("Legacy", "legacy-post", "body"),
        )
        post_id = conn.execute("SELECT id FROM posts WHERE slug = 'legacy-post'").fetchone()[0]
        conn.execute(
            "INSERT INTO post_revisions (post_id, title, slug, content, created_at) "
            "VALUES (?, ?, ?, ?, '2026-01-01 00:00:00')",
            (post_id, "Legacy", "legacy-post", "body"),
        )
        conn.commit()
    finally:
        conn.close()
    return url, db_path


async def test_language_migration_backfills_to_configured_default(tmp_path: Path, monkeypatch):
    url, _ = _seed_legacy_languageless_db(tmp_path)
    monkeypatch.setenv("DEFAULT_POST_LANGUAGE", "en")

    _upgrade_to(url, "head")

    assert _query(url, "SELECT language FROM posts WHERE slug = 'legacy-post'") == [("en",)]
    assert _query(url, "SELECT language FROM post_revisions") == [("en",)]
    indexes = {row[1] for row in _query(url, "PRAGMA index_list(posts)")}
    assert "ix_posts_language" in indexes


async def test_language_migration_defaults_to_zh_and_is_idempotent(tmp_path: Path, monkeypatch):
    url, _ = _seed_legacy_languageless_db(tmp_path)
    monkeypatch.delenv("DEFAULT_POST_LANGUAGE", raising=False)

    run_migrations(db_url=url)
    run_migrations(db_url=url)

    assert _query(url, "SELECT language FROM posts WHERE slug = 'legacy-post'") == [("zh",)]
    cols = [row[1] for row in _query(url, "PRAGMA table_info(posts)")]
    assert cols.count("language") == 1
    assert _query(url, "SELECT language FROM post_revisions") == [("zh",)]


def test_translation_group_migration_unique_index_and_idempotency(tmp_path: Path):
    db_path = tmp_path / "translation-group-migration.db"
    url = f"sqlite:///{db_path}"
    _upgrade_to(url, "e1a2b3c4d5f6")
    conn = sqlite3.connect(db_path)
    try:
        for slug in ("legacy-one", "legacy-two"):
            conn.execute(
                "INSERT INTO posts (title, slug, language, content, published, created_at, updated_at) "
                "VALUES (?, ?, 'zh', 'body', 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00')",
                (slug, slug),
            )
        conn.commit()
    finally:
        conn.close()

    run_migrations(db_url=url)
    run_migrations(db_url=url)

    indexes = {row[1]: row for row in _query(url, "PRAGMA index_list(posts)")}
    assert "uq_posts_translation_group_language" in indexes
    assert indexes["uq_posts_translation_group_language"][2] == 1  # unique

    conn = sqlite3.connect(db_path)
    try:
        # Multiple ungrouped rows in the same language remain valid (NULL keys).
        assert conn.execute("SELECT COUNT(*) FROM posts WHERE translation_group_key IS NULL").fetchone()[0] == 2
        insert_sql = (
            "INSERT INTO posts "
            "(title, slug, language, translation_group_key, content, published, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'body', 0, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        conn.execute(insert_sql, ("A", "group-zh", "zh", "group-1"))
        conn.execute(insert_sql, ("B", "group-en", "en", "group-1"))
        conn.commit()
        try:
            conn.execute(insert_sql, ("C", "group-zh-2", "zh", "group-1"))
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("unique index allowed a duplicate language in one group")
    finally:
        conn.close()
