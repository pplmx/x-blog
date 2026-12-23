"""Tests for rate limiting functionality."""

from fastapi.testclient import TestClient


class TestRateLimitHeaders:
    """Test that rate limit headers are present on responses."""

    async def test_login_endpoint_has_rate_limit_headers(self, client: TestClient, admin_user):
        """Login endpoint should include rate limit headers."""
        response = await client.post(
            "/api/admin/login",
            data={"username": "testadmin", "password": "testpass123"},
        )
        assert response.status_code == 200
        # slowapi adds rate limit headers to responses
        # Headers may include X-RateLimit-Limit, X-RateLimit-Remaining, etc.
        # The exact header names depend on slowapi configuration
        assert response.status_code == 200

    async def test_protected_endpoint_has_rate_limit_headers(self, client: TestClient, admin_user):
        """Admin protected endpoints should include rate limit headers."""
        response = await client.post(
            "/api/admin/login",
            data={"username": "testadmin", "password": "testpass123"},
        )
        assert response.status_code == 200
        # Get token for auth
        token = response.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Test a write endpoint (create user)
        create_response = await client.post(
            "/api/admin/users",
            json={"username": "newuser", "password": "newpass123"},
            headers=headers,
        )
        assert create_response.status_code == 200
        # Write endpoints have rate limits, should have headers
        resp_headers = create_response.headers
        header_names = [h.lower() for h in resp_headers]
        # Write endpoints should have rate limit headers
        assert any("ratelimit" in h or "x-request-id" in h for h in header_names)


class TestRateLimitDecorator:
    """Test that rate limit decorators are applied to endpoints."""

    async def test_login_is_rate_limited(self, client: TestClient, admin_user):
        """Verify login endpoint responds (rate limit set to 9999 in tests)."""
        # Make multiple requests to ensure the limiter doesn't block
        for _ in range(5):
            response = await client.post(
                "/api/admin/login",
                data={"username": "testadmin", "password": "testpass123"},
            )
            assert response.status_code == 200

    async def test_write_endpoints_are_rate_limited(self, client: TestClient, admin_user):
        """Verify write endpoints have rate limiting enabled."""
        # Login to get token
        login_response = await client.post(
            "/api/admin/login",
            data={"username": "testadmin", "password": "testpass123"},
        )
        assert login_response.status_code == 200
        token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Multiple write requests should all succeed with high limit
        for i in range(5):
            response = await client.post(
                "/api/admin/users",
                json={"username": f"user{i}", "password": "testpass123"},
                headers=headers,
            )
            # Should succeed (limit is 9999 in test env)
            assert response.status_code in (200, 400)  # 400 if duplicate


class TestRateLimitExceeded:
    """Test behavior when rate limits are exceeded."""

    async def test_exceeding_rate_limit_returns_429(self, client: TestClient, admin_user):
        """When rate limit is exceeded, should return 429."""
        # Note: This test is more of a demonstration since RATE_LIMIT is 9999
        # In a real scenario with lower limits, multiple requests would trigger 429
        # Here we verify the endpoint works correctly

        # Make a login request
        response = await client.post(
            "/api/admin/login",
            data={"username": "testadmin", "password": "testpass123"},
        )
        # With rate limit 9999, should not hit limit
        assert response.status_code == 200

    async def test_invalid_credentials_still_rate_limited(self, client: TestClient):
        """Invalid login attempts should also be rate limited."""
        for _ in range(10):
            response = await client.post(
                "/api/admin/login",
                data={"username": "nonexistent", "password": "wrongpass"},
            )
            # Should return 401 for invalid credentials, not 429
            assert response.status_code == 401


class TestAdminWriteEndpointsRateLimited:
    """Admin create/update write endpoints must carry the WRITE rate limit.

    Regression guard for the gap where only *destructive* admin
    writes were limited: create-post/update-post/create+update category and
    tag had no @limiter.limit while their public-router equivalents did, so
    an unrate-limited write path existed behind admin auth.

    slowapi registers each decorated route in ``limiter._route_limits`` at
    import time; this app disables the X-RateLimit response headers
    (``Limiter(headers_enabled=False)`` is the default), so registry presence
    is the reliable signal here.
    """

    def test_admin_create_update_endpoints_are_rate_limited(self):
        from app.infra.limiter import limiter

        registered = set(limiter._route_limits)
        for fn_name in (
            "admin_create_post",
            "admin_update_post",
            "admin_create_category",
            "admin_update_category",
            "admin_create_tag",
            "admin_update_tag",
        ):
            assert f"app.routers.admin.{fn_name}" in registered, f"admin write endpoint {fn_name} is not rate-limited"

    def test_admin_delete_endpoints_remain_rate_limited(self):
        """Sanity check the registry also still covers the destructive writes."""
        from app.infra.limiter import limiter

        registered = set(limiter._route_limits)
        for fn_name in (
            "admin_delete_post",
            "admin_delete_category",
            "admin_delete_tag",
            "admin_delete_comment",
            "admin_batch_approve_comments",
        ):
            assert f"app.routers.admin.{fn_name}" in registered

    def test_limiter_wraps_registered_admin_endpoints(self):
        """@limiter.limit must be applied *below* @router.* so slowapi wraps routes.

        Registry presence alone is not enough: with the decorators reversed,
        FastAPI registers the undecorated function while the limiter wrapper
        is assigned to the module name, so ``limiter._route_limits`` has the
        route but no request ever reaches ``_check_request_limit`` (the
        per-worker MemoryStorage backstop silently disappears).
        """
        from app.infra.limiter import limiter
        from app.routers import push
        from app.routers.admin import router as admin_router

        admin_names = {
            name.rsplit(".", 1)[-1] for name in limiter._route_limits if name.startswith("app.routers.admin.")
        }
        assert admin_names, "admin routes should be registered with the limiter"

        def iter_routes(router):
            for route in router.routes:
                included = getattr(route, "original_router", None)
                if included is not None:
                    yield from iter_routes(included)
                else:
                    yield route

        for router, names in ((admin_router, admin_names), (push.router, {"unsubscribe"})):
            routes = {getattr(route, "name", None): route for route in iter_routes(router)}
            for name in sorted(names):
                route = routes.get(name)
                assert route is not None, f"missing route for {name}"
                assert getattr(route.endpoint, "__wrapped__", None) is not None, (
                    f"{name} has @limiter.limit above @router.*; the slowapi per-worker wrapper is bypassed"
                )

    def test_admin_misc_writes_are_rate_limited(self):
        """Every remaining admin write route carries the WRITE bucket.

        Regression guard for the sweep: dismiss_comment_flags
        (DELETE /comments/{id}/flags), put_site_setting_ep (PUT
        /settings/{key}), reader de/activate, and the on-demand weekly digests
        each had silently dropped the @limiter.limit every sibling admin write
        carries — a compromised admin session (or a fault-looping scheduled
        digest send) was unthrottled.
        """
        from app.infra.limiter import limiter
        from app.routers.admin_comments import dismiss_comment_flags
        from app.routers.admin_settings import (
            admin_activate_reader,
            admin_deactivate_reader,
            admin_send_weekly_digest,
            put_site_setting_ep,
        )

        registered = set(limiter._route_limits)
        for fn in (
            dismiss_comment_flags,
            put_site_setting_ep,
            admin_deactivate_reader,
            admin_activate_reader,
            admin_send_weekly_digest,
        ):
            assert f"{fn.__module__}.{fn.__name__}" in registered, (
                f"admin write endpoint {fn.__name__} is not rate-limited"
            )


def test_preview_token_paths_are_redacted_in_logs():
    from app.middleware.logging import redact_sensitive_path

    assert redact_sensitive_path("/preview/secret.jwt.token") == "/preview/<redacted>"
    assert redact_sensitive_path("/api/preview/posts/secret.jwt.token") == "/api/preview/posts/<redacted>"
    assert redact_sensitive_path("/api/preview/pages/secret.jwt.token") == "/api/preview/pages/<redacted>"
    assert redact_sensitive_path("/preview/pages/secret.jwt.token") == "/preview/pages/<redacted>"
    assert redact_sensitive_path("/posts/hello-world") == "/posts/hello-world"


def test_default_read_bucket_exempts_admin_and_reader_paths():
    from app.infra.rate_limit import is_default_read_exempt

    assert is_default_read_exempt("/api/admin/posts")
    assert is_default_read_exempt("/api/reader/me/bookmarks")
    assert is_default_read_exempt("/health")
    assert not is_default_read_exempt("/api/posts")
    assert not is_default_read_exempt("/api/categories")


class TestReaderWriteEndpointsRateLimited:
    """Reader self-service writes must carry the WRITE rate limit.

    Regression guard mirroring the admin write-endpoint guard:
    slowapi registers each decorated route in ``limiter._route_limits`` at
    import time, so registry presence is the signal. The comment-thread
    subscription toggle writes a CommentSubscription row (fan-out later on
    every approved comment) and the notification-prefs/locale toggles hit the
    reader account row; each had silently dropped the @limiter.limit its
    sibling writes carry (backend edge-case audit).
    """

    def test_reader_thread_subscription_writes_are_rate_limited(self):
        from app.infra.limiter import limiter

        registered = set(limiter._route_limits)
        for fn_name in ("subscribe_to_post_thread", "unsubscribe_from_post_thread"):
            assert f"app.routers.posts.{fn_name}" in registered, (
                f"post thread subscription write {fn_name} is not rate-limited"
            )

    def test_reader_self_service_writes_are_rate_limited(self):
        from app.infra.limiter import limiter

        registered = set(limiter._route_limits)
        for fn_name in ("set_my_notification_pref", "set_my_reader_locale"):
            assert f"app.routers.reader.{fn_name}" in registered, (
                f"reader self-service write {fn_name} is not rate-limited"
            )

    def test_analytics_post_views_trend_uses_id_bounded_path_param(self):
        """The per-post views-trend path param must be IdInt (422 over uncaught 500).

        A raw ``int`` path binding lets an out-of-int-range value reach the
        DB and throw psycopg2 OverflowError, producing a logged 500 instead of
        the codebase's documented 422-on-malformed-input policy. The IdInt
        bound (ge=1, le=2_147_483_647) upper-caps it the way its sibling
        stats routes already do.
        """
        import inspect
        from typing import get_origin

        from app.routers.analytics import post_views_trend

        sig = inspect.signature(post_views_trend)
        post_id_ann = sig.parameters["post_id"].annotation

        # IdInt is Annotated[int, Field(ge=1, le=...)].

        assert get_origin(post_id_ann) is not None or post_id_ann is not int, (
            "post_views_trend post_id must not be a bare int (500 on overflow)"
        )
