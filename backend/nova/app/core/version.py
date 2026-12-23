"""Single runtime source of the application version.

``pyproject.toml`` is the release metadata; this constant is mirrored here and
checked by ``tests/contracts/test_version.py`` so app surfaces (FastAPI docs,
``/health``, MCP serverInfo) cannot drift from the package version.
"""

from __future__ import annotations

APP_VERSION = "0.5.1"


def get_app_version() -> str:
    return APP_VERSION
