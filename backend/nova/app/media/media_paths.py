"""Filesystem locations and URL patterns for uploaded media.

Kept free of router imports so services (content health, backup) can reference
the uploads convention without depending on the HTTP layer.
"""

from __future__ import annotations

import re
from pathlib import Path

# backend/nova/static (app/media/media_paths.py -> parents[2])
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

# References to uploaded images inside post content/cover_image.
UPLOAD_URL_RE = re.compile(r"/static/uploads/(\d{4})/(\d{2})/([0-9a-f-]{36}\.[a-z]+)")
# References to a post's uploaded audio under static/audio.
AUDIO_URL_RE = re.compile(r"/static/audio/(\d{4})/(\d{2})/([0-9a-f-]{36}\.[a-z0-9]+)")
