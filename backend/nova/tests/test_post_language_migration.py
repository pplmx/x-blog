import sqlite3
from pathlib import Path

from app.migrations import run_migrations


def _upgrade_to(url: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    from app.migrations import _ALEMBIC_INI, _MIGRATIONS_DIR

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
