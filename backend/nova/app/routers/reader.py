"""Reader API router composition."""

from __future__ import annotations

from fastapi import APIRouter

from app.infra import emailer  # noqa: F401 — re-exported so tests can monkeypatch it
from app.routers import (
    reader_account,
    reader_activity,
    reader_engagement,
    reader_follows,
    reader_highlights,
    reader_history,
)

router = APIRouter(prefix="/api/reader")
router.include_router(reader_account.router)
router.include_router(reader_engagement.router)
router.include_router(reader_follows.router)
router.include_router(reader_history.router)
router.include_router(reader_activity.router)
router.include_router(reader_highlights.router)
