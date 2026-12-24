"""Per-route request timeout selection."""

from app.main import LONG_REQUEST_TIMEOUT, REQUEST_TIMEOUT, request_timeout_for_path


def test_long_backup_and_export_routes_get_five_minute_ceiling() -> None:
    assert LONG_REQUEST_TIMEOUT >= 300
    for path in (
        "/api/admin/backup",
        "/api/admin/backup/restore",
        "/api/admin/backup/media/restore",
        "/api/export/posts.csv",
        "/api/export/newsletter.csv",
    ):
        assert request_timeout_for_path(path) == LONG_REQUEST_TIMEOUT
    for path in ("/api/posts", "/api/admin/backupfoo", "/api/export"):
        assert request_timeout_for_path(path) == REQUEST_TIMEOUT
