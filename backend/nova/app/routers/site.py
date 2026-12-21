from __future__ import annotations

from fastapi import APIRouter

from app import schemas
from app.core.config import settings

router = APIRouter(prefix="/api/site", tags=["site"])


@router.get("", response_model=schemas.SiteInfoResponse)
async def get_site_info() -> schemas.SiteInfoResponse:
    """Public site metadata needed before rendering content forms."""
    return schemas.SiteInfoResponse(default_post_language=settings.default_post_language)
