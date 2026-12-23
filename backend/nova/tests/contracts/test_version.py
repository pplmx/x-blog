"""The runtime version constant must match pyproject release metadata."""

import tomllib
from pathlib import Path

from app.core.version import APP_VERSION, get_app_version


def test_app_version_matches_pyproject():
    project_root = Path(__file__).resolve().parents[2]
    data = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == APP_VERSION
    assert data["project"]["version"] == get_app_version()
