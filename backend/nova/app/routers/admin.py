"""Admin API router composition."""

from __future__ import annotations

from fastapi import APIRouter

from app.routers import admin_account, admin_comments, admin_posts, admin_settings, admin_taxonomy

router = APIRouter(prefix="/api/admin")
router.include_router(admin_account.router)
router.include_router(admin_posts.router)
router.include_router(admin_taxonomy.router)
router.include_router(admin_comments.router)
router.include_router(admin_settings.router)
