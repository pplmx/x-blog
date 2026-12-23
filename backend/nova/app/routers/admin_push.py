"""Admin Web Push subscriptions for moderation alerts.

The blog moderates every comment (no auto-approve), so an admin — superuser or
editor role tiers — only learns a comment is waiting by re-opening the
moderation queue. These endpoints let an admin opt this browser into a push
when a new comment is created (pending), deep-linking to /admin/comments.

Deliberately admin-scoped: guarded by ``get_current_admin`` and stored in
``AdminPushSubscription`` — a table separate from the reader
``PushSubscription`` so a moderation push can never leak into the reader
fan-outs, mirroring the User/ReaderAccount audience separation.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import User, get_current_admin
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.services import push as push_service

router = APIRouter(prefix="/api/admin/push", tags=["push"])


def _admin_push_http_error(error: push_service.PushError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detail)


class AdminSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class AdminPushSubscriptionCreate(BaseModel):
    # Endpoints are vendor push-service URLs (up to a few hundred chars);
    # match the AdminPushSubscription.endpoint VARCHAR(500) column so over-length
    # input is rejected with 422 instead of an uncaught DataError -> 500.
    endpoint: str = Field(max_length=500)
    keys: AdminSubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def check_endpoint_scheme(cls, value: str) -> str:
        return push_service.validate_push_endpoint(value)


class AdminPushSubscriptionResponse(BaseModel):
    id: int
    endpoint: str
    user_id: int


class AdminPushSubscriptionsList(BaseModel):
    """The current admin's registered moderation-push endpoints."""

    items: list[AdminPushSubscriptionResponse]


@router.get("/subscriptions", response_model=AdminPushSubscriptionsList)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_subscriptions(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """This admin's moderation-push endpoints.

    The admin UI calls this on mount to decide whether the ACTIVE browser
    subscription's endpoint is already registered, instead of inferring
    "subscribed" from the browser's push subscription alone — a browser can
    hold one push subscription (shared with the reader opt-in, same /sw.js
    registration), so the moderation opt-in lives in its own table and its
    state is queried here.
    """
    rows = await push_service.list_admin_subscriptions(db, current_user.id)
    return AdminPushSubscriptionsList(
        items=[
            AdminPushSubscriptionResponse(
                id=row.id,
                endpoint=row.endpoint,
                user_id=row.user_id,
            )
            for row in rows
        ]
    )


@router.post("/subscribe", response_model=AdminPushSubscriptionResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_subscribe(
    request: Request,  # noqa: ARG001
    data: AdminPushSubscriptionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Register (or update) this admin's browser for moderation pushes."""
    try:
        return await push_service.subscribe_admin(
            db,
            endpoint=data.endpoint,
            p256dh=data.keys.p256dh,
            auth=data.keys.auth,
            user_id=current_user.id,
        )
    except push_service.PushError as exc:
        raise _admin_push_http_error(exc) from exc


@router.post("/unsubscribe", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_unsubscribe(
    request: Request,  # noqa: ARG001
    data: AdminPushSubscriptionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Remove this admin's browser subscription (idempotent).

    Scoped to ``user_id`` so one admin cannot delete another's subscription
    (endpoints are opaque, but ownership is still enforced at the API layer,
    mirroring's "separate store, integrity at the API layer").

    Deliberately POST, not DELETE: the backend client and several browser fetch
    stacks do not serialize bodies on DELETE, and the request carries the
    endpoint the way subscribe does convention.
    """
    await push_service.unsubscribe_admin(
        db,
        endpoint=data.endpoint,
        user_id=current_user.id,
    )
