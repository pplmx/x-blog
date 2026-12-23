"""Rate limits for preview link minting (per admin) and opening (per token).

The shared ``client`` fixture runs under ``LifespanManager``, whose shared
request-state dict preserves slowapi's once-per-request marker across calls —
so these tests use a plain ``ASGITransport(app=app)`` client (with the same
DB override installed by ``client``) so each request gets a fresh state like
a real server request. The registered route limit is lowered in place and the
in-memory counter store reset per test, then restored in ``finally``.
"""

import pytest
from httpx import ASGITransport, AsyncClient

from app import auth
from app.infra import rate_limit
from app.infra.limiter import limiter
from app.main import app

MINT_ROUTE = "app.routers.admin.admin_create_post_preview_link"
OPEN_ROUTE = "app.routers.preview.get_preview_post"


@pytest.fixture
async def rate_client(client):  # noqa: ARG001 - ensures app DB override is installed
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _set_limit_amount(route: str, amount: int) -> int:
    limits = limiter._route_limits[route]
    assert len(limits) == 1
    previous = limits[0].limit.amount
    limits[0].limit.amount = amount
    limiter._storage.reset()
    rate_limit.clear_local_rate_limit_store()
    return previous


def _restore_limit_amount(route: str, previous: int) -> None:
    limiter._route_limits[route][0].limit.amount = previous
    limiter._storage.reset()
    rate_limit.clear_local_rate_limit_store()


async def _create_draft(client, auth_headers, slug: str) -> int:
    response = await client.post(
        "/api/admin/posts",
        json={"title": slug, "slug": slug, "content": "# body", "published": False},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def _mint(client, auth_headers, post_id: int) -> dict:
    response = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def test_preview_mint_rate_limit_is_per_admin(rate_client, auth_headers, editor_headers, admin_user):
    post_id = await _create_draft(rate_client, auth_headers, "preview-mint-rl")
    target = f"/api/admin/posts/{post_id}/preview-link"
    previous = _set_limit_amount(MINT_ROUTE, 2)
    try:
        assert (await rate_client.post(target, headers=auth_headers)).status_code == 200
        assert (await rate_client.post(target, headers=auth_headers)).status_code == 200
        assert (await rate_client.post(target, headers=auth_headers)).status_code == 429

        # A second session token for the same admin shares the same bucket:
        # the key is the admin account, not the individual JWT or client IP.
        second_token = auth.create_access_token(
            data={"sub": admin_user.id},
            token_version=admin_user.token_version or 0,
        )
        other_session = {"Authorization": f"Bearer {second_token}"}
        assert (await rate_client.post(target, headers=other_session)).status_code == 429

        # A different admin from the same client IP gets their own bucket.
        assert (await rate_client.post(target, headers=editor_headers)).status_code == 200
    finally:
        _restore_limit_amount(MINT_ROUTE, previous)


async def test_preview_open_rate_limit_is_per_token(rate_client, auth_headers):
    post_id = await _create_draft(rate_client, auth_headers, "preview-open-rl")
    first = await _mint(rate_client, auth_headers, post_id)
    second = await _mint(rate_client, auth_headers, post_id)
    previous = _set_limit_amount(OPEN_ROUTE, 2)
    try:
        first_url = f"/api/preview/posts/{first['token']}"
        assert (await rate_client.get(first_url)).status_code == 200
        assert (await rate_client.get(first_url)).status_code == 200
        assert (await rate_client.get(first_url)).status_code == 429

        second_url = f"/api/preview/posts/{second['token']}"
        assert (await rate_client.get(second_url)).status_code == 200

        # Invalid tokens are rate-limited by the same per-token bucket before
        # any existence check, and fail uniformly with 404 until capped.
        bad_url = "/api/preview/posts/not-a-valid-token"
        assert (await rate_client.get(bad_url)).status_code == 404
        assert (await rate_client.get(bad_url)).status_code == 404
        assert (await rate_client.get(bad_url)).status_code == 429
    finally:
        _restore_limit_amount(OPEN_ROUTE, previous)


async def test_preview_open_rotating_invalid_tokens_share_ip_bucket(rate_client):
    """Unverified garbage tokens must not mint a fresh rate-limit bucket each."""
    previous = _set_limit_amount(OPEN_ROUTE, 2)
    try:
        assert (await rate_client.get("/api/preview/posts/garbage-one")).status_code == 404
        assert (await rate_client.get("/api/preview/posts/garbage-two")).status_code == 404
        assert (await rate_client.get("/api/preview/posts/garbage-three")).status_code == 429
    finally:
        _restore_limit_amount(OPEN_ROUTE, previous)
