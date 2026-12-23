"""Export the FastAPI OpenAPI schema for the frontend type generator.

Run from ``backend/nova``; the app is imported but never started, so this needs
no database, network, or lifespan. The output is sorted so regenerating it is
deterministic.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Schema export is a hermetic, local build step; ignore ambient deployment
# env so `just openapi` cannot import the app under production secret policy.
os.environ["APP_ENV"] = "development"
os.environ.setdefault("DATABASE_URL", "sqlite:///./_openapi_export.db")
os.environ.setdefault("JWT_SECRET_KEY", "openapi-export-secret-32-bytes-min")

# The script lives in scripts/, so make the backend project importable when it is
# invoked as `python scripts/export_openapi.py`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app

DEFAULT_OUTPUT = Path(__file__).resolve().parents[3] / "frontend/aura/api/openapi.json"


def main() -> None:
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    output.parent.mkdir(parents=True, exist_ok=True)
    schema = json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False)
    output.write_text(schema + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
