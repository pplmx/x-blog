"""Filesystem locations and URL patterns for uploaded media.

Kept free of router imports so services (content health, backup) can reference
the uploads convention without depending on the HTTP layer.
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).parent.parent / "static"

# References to uploaded images inside post content/cover_image.
UPLOAD_URL_RE = re.compile(r"/static/uploads/(\d{4})/(\d{2})/([0-9a-f-]{36}\.[a-z]+)")
