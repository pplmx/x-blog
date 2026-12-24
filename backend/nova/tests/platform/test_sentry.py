"""Tests for sentry module."""

import json
from unittest.mock import patch


class TestSetupSentry:
    """Tests for setup_sentry function."""

    def test_setup_sentry_no_dsn(self):
        """Test setup_sentry returns early when no DSN is configured."""
        from app.infra.sentry import setup_sentry

        with patch("sentry_sdk.init") as mock_init:
            setup_sentry()

        # sentry_sdk.init should NOT be called when DSN is not set
        mock_init.assert_not_called()

    def test_setup_sentry_with_dsn(self):
        """Test setup_sentry initializes sentry when DSN is configured."""
        from app.infra.sentry import setup_sentry

        with (
            patch("app.infra.sentry.sentry_sdk.init") as mock_init,
            patch("app.core.config.settings.sentry_dsn", "https://test@example.com/123"),
        ):
            setup_sentry()

        mock_init.assert_called_once()
        call_kwargs = mock_init.call_args
        assert call_kwargs[1]["dsn"] == "https://test@example.com/123"
        assert call_kwargs[1]["environment"] == "production"
        assert call_kwargs[1]["traces_sample_rate"] == 0.1
        # sentry-sdk 3.x replaced send_default_pii with data_collection; the
        # no-PII recipe must stay applied so reader emails/comment bodies never
        # reach Sentry.
        data_collection = call_kwargs[1]["data_collection"]
        assert data_collection["user_info"] is False
        assert data_collection["http_bodies"] == []
        assert data_collection["gen_ai"] == {"inputs": False, "outputs": False}
        assert data_collection["url_query_params"] == {"mode": "off"}
        assert call_kwargs[1]["before_send"].__name__ == "scrub_sentry_event"
        assert call_kwargs[1]["before_send_span"].__name__ == "scrub_sentry_span"

    def test_scrubbers_redact_preview_tokens_and_queries(self):
        from app.infra.sentry import scrub_sentry_event, scrub_sentry_span

        event = {
            "request": {
                "url": "https://blog.example/api/preview/posts/secret.jwt.token?q=alice@example.com",
                "query_string": "q=alice@example.com",
            },
            "contexts": {
                "trace": {
                    "data": {
                        "url.path": "/api/preview/pages/secret.jwt.token",
                        "url.full": "https://blog.example/api/preview/pages/secret.jwt.token?token=abc",
                        "http.query": "token=abc",
                    }
                }
            },
            "description": "failed /preview/posts/another.secret.token",
        }
        scrubbed = scrub_sentry_event(event, {})
        serialized = json.dumps(scrubbed)
        assert "secret.jwt.token" not in serialized
        assert "alice@example.com" not in serialized
        assert "token=abc" not in serialized
        assert scrubbed["request"]["url"] == "https://blog.example/api/preview/posts/<redacted>"
        assert "query_string" not in scrubbed["request"]
        trace_data = scrubbed["contexts"]["trace"]["data"]
        assert trace_data["url.path"] == "/api/preview/pages/<redacted>"
        assert trace_data["url.full"] == "https://blog.example/api/preview/pages/<redacted>"
        assert "http.query" not in trace_data
        assert "another.secret.token" not in scrubbed["description"]

        span = {
            "name": "GET /api/posts/{slug}",
            "attributes": {
                "url.path": "/api/preview/posts/span.secret",
                "url.full": "https://blog.example/api/preview/posts/span.secret?q=secret",
                "http.query": "q=secret",
                "http.route": "/api/posts/{slug}",
            },
        }
        scrubbed_span = scrub_sentry_span(span, {})
        assert scrubbed_span["attributes"]["url.path"] == "/api/preview/posts/<redacted>"
        assert scrubbed_span["attributes"]["url.full"] == "https://blog.example/api/preview/posts/<redacted>"
        assert "http.query" not in scrubbed_span["attributes"]
        assert scrubbed_span["attributes"]["http.route"] == "/api/posts/{slug}"

    def test_setup_sentry_integrations(self):
        """Test setup_sentry configures FastAPI and SQLAlchemy integrations."""
        from app.infra.sentry import setup_sentry

        with (
            patch("app.infra.sentry.sentry_sdk.init") as mock_init,
            patch("app.core.config.settings.sentry_dsn", "https://test@example.com/123"),
        ):
            setup_sentry()

        call_kwargs = mock_init.call_args
        integrations = call_kwargs[1]["integrations"]
        assert len(integrations) == 2
        # Verify integration types (FastApiIntegration and SqlalchemyIntegration)
        integration_types = [type(i).__name__ for i in integrations]
        assert "FastApiIntegration" in integration_types
        assert "SqlalchemyIntegration" in integration_types
