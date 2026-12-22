"""AI translation draft tests: strict parser, remote API config, endpoint guardrails."""

from __future__ import annotations

import json
import urllib.error
from email.message import Message
from typing import Any

import pytest
from sqlalchemy import select

from app import models
from app.core.config import settings
from app.services import ai_quota
from app.services import ai_translation as ai_service

AI_DRAFT = "/api/admin/posts/{post_id}/translations/ai-draft"
AI_SUMMARY = "/api/admin/posts/{post_id}/ai-summary"
AI_REVIEW = "/api/admin/posts/{post_id}/ai-review"
SOURCE_CONTENT = "# 你好\n\n这是**正文**，包含 `code` 与 https://example.com 。"


async def _add_source(db_session, *, slug: str = "ai-source", language: str = "zh", published: bool = True):
    post = models.Post(
        title="原始标题",
        slug=slug,
        language=language,
        content=SOURCE_CONTENT,
        excerpt="原始摘要",
        published=published,
        pinned=False,
        comments_enabled=True,
    )
    db_session.add(post)
    await db_session.flush()
    return post


def _configure(monkeypatch, **overrides):
    values = {
        "ai_translation_enabled": True,
        "ai_translation_api_url": "https://api.example.test/v1/chat/completions",
        "ai_translation_api_key": "sk-test-secret",
        "ai_translation_allow_insecure_http": False,
        "ai_translation_api_format": "chat-completions",
        "ai_translation_model": "test-model",
        "ai_translation_timeout_seconds": 12.0,
        "ai_translation_max_input_chars": 30_000,
        "ai_translation_max_output_tokens": 2048,
        "ai_daily_request_limit": 0,
    }
    values.update(overrides)
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def _provider_completion(
    title: str = "Translated title",
    excerpt: str | None = "Translated excerpt",
    content: str = "# Translated body\n\nBody.",
) -> dict:
    payload = {"title": title, "excerpt": excerpt, "content": content}
    return {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]}


class TestParser:
    def test_parses_plain_and_code_fenced_json_and_trims_fields(self):
        fenced = _provider_completion(
            title="  Translated title  ",
            excerpt="  ",
            content="  正文内容  ",
        )
        fenced["choices"][0]["message"]["content"] = "```json\n" + fenced["choices"][0]["message"]["content"] + "\n```"
        draft = ai_service.parse_provider_response(fenced)
        assert draft.title == "Translated title"
        assert draft.excerpt is None
        assert draft.content == "正文内容"

        plain = _provider_completion(title="T", excerpt="E", content="C")
        assert ai_service.parse_provider_response(plain).excerpt == "E"

    @pytest.mark.parametrize(
        "api_format,response,expected_content",
        [
            (
                "responses",
                {
                    "output": [
                        {"type": "reasoning", "content": [{"type": "text", "text": "think"}]},
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "title": "R",
                                            "excerpt": "RE",
                                            "content": "RC",
                                        }
                                    ),
                                }
                            ],
                        },
                    ]
                },
                "RC",
            ),
            (
                "responses",
                {"output_text": json.dumps({"title": "R2", "excerpt": None, "content": "RC2"})},
                "RC2",
            ),
            (
                "anthropic-messages",
                {
                    "content": [
                        {"type": "thinking", "thinking": "hidden"},
                        {
                            "type": "text",
                            "text": json.dumps({"title": "A", "excerpt": "AE", "content": "AC"}),
                        },
                    ]
                },
                "AC",
            ),
        ],
    )
    def test_parses_responses_and_anthropic_messages_shapes(self, api_format, response, expected_content):
        draft = ai_service.parse_provider_response(response, api_format)
        assert draft.content == expected_content
        assert draft.title

    @pytest.mark.parametrize(
        "api_format,response",
        [
            ("responses", {}),
            ("responses", {"output": [{"type": "message", "content": []}]}),
            ("responses", {"output": [{"content": [{"type": "refusal", "refusal": "no"}]}]}),
            ("anthropic-messages", {}),
            ("anthropic-messages", {"content": [{"type": "tool_use", "name": "x"}]}),
            ("anthropic-messages", {"content": [{"type": "text", "text": "not json"}]}),
        ],
    )
    def test_rejects_malformed_responses_and_anthropic_payloads(self, api_format, response):
        with pytest.raises(ai_service.AITranslationError):
            ai_service.parse_provider_response(response, api_format)

    def test_supports_list_content_parts_and_bounds_title_excerpt(self):
        long_title = "x" * 250
        long_excerpt = "y" * 600
        body = json.dumps({"title": long_title, "excerpt": long_excerpt, "content": "Body"})
        response = {
            "choices": [{"message": {"content": [{"type": "text", "text": body}]}}],
        }
        draft = ai_service.parse_provider_response(response)
        assert len(draft.title) == 200
        assert draft.excerpt is not None and len(draft.excerpt) == 500
        assert draft.content == "Body"

    @pytest.mark.parametrize(
        "response",
        [
            None,
            {},
            {"choices": []},
            {"choices": ["bad"]},
            {"choices": [{"message": {"content": "not json"}}]},
            {"choices": [{"message": {"content": "[]"}}]},
            {"choices": [{"message": {"content": json.dumps({"title": "", "content": "x"})}}]},
            {"choices": [{"message": {"content": json.dumps({"title": "t", "content": " "})}}]},
            {"choices": [{"message": {"content": json.dumps({"title": "t", "content": "x", "excerpt": 5})}}]},
        ],
    )
    def test_rejects_malformed_provider_responses(self, response):
        with pytest.raises(ai_service.AITranslationError) as exc:
            ai_service.parse_provider_response(response)
        assert exc.value.status_code == 502
        assert "invalid response" in exc.value.detail

    def test_rejects_oversized_content(self):
        response = _provider_completion(content="x" * (ai_service.MAX_CONTENT_LENGTH + 1))
        with pytest.raises(ai_service.AITranslationError):
            ai_service.parse_provider_response(response)


class TestPostJson:
    @pytest.mark.parametrize(
        "api_format,expected_header,absent_header",
        [
            ("chat-completions", ("Authorization", "Bearer sk-secret"), None),
            ("responses", ("Authorization", "Bearer sk-secret"), None),
            (
                "anthropic-messages",
                ("x-api-key", "sk-secret"),
                ("Authorization", None),
            ),
        ],
    )
    def test_uses_provider_specific_auth_headers(self, monkeypatch, api_format, expected_header, absent_header):
        captured: dict[str, Any] = {}

        class FakeResponse:
            def read(self, _size: int) -> bytes:
                return json.dumps({}).encode()

            def close(self) -> None:
                pass

        def fake_urlopen(request, timeout):  # noqa: ARG001
            captured["headers"] = {key.lower(): value for key, value in request.headers.items()}
            return FakeResponse()

        monkeypatch.setattr(ai_service.urllib.request, "urlopen", fake_urlopen)
        ai_service._post_json(
            "https://api.example.test/v1/x",
            {"model": "test-model"},
            "sk-secret",
            5.0,
            api_format,
        )
        key, value = expected_header
        assert captured["headers"][key.lower()] == value
        if api_format == "anthropic-messages":
            assert captured["headers"]["anthropic-version"] == ai_service.ANTHROPIC_VERSION
        if absent_header:
            name, _ = absent_header
            assert name.lower() not in captured["headers"]

    def test_posts_expected_request_and_reads_bounded_response(self, monkeypatch):
        captured: dict[str, Any] = {}

        class FakeResponse:
            def read(self, size: int) -> bytes:
                captured["read_size"] = size
                return json.dumps(_provider_completion()).encode()

            def close(self) -> None:
                captured["closed"] = True

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["authorization"] = request.get_header("Authorization")
            captured["user_agent"] = request.get_header("User-agent")
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse()

        monkeypatch.setattr(ai_service.urllib.request, "urlopen", fake_urlopen)
        result = ai_service._post_json(
            "https://api.example.test/v1/chat/completions",
            {"model": "test-model", "messages": []},
            "sk-secret",
            12.0,
        )
        assert isinstance(result, dict)
        assert isinstance(result["choices"], list)
        assert result["choices"][0]["message"]
        assert captured["url"] == "https://api.example.test/v1/chat/completions"
        assert captured["method"] == "POST"
        assert captured["authorization"] == "Bearer sk-secret"
        assert captured["user_agent"] == ai_service.USER_AGENT
        assert captured["body"]["model"] == "test-model"
        assert captured["timeout"] == 12.0
        assert captured["read_size"] == ai_service.MAX_RESPONSE_BYTES + 1
        assert captured["closed"] is True

    def test_maps_http_and_transport_errors_without_leaking_keys(self, monkeypatch):
        def http_error(request, timeout):  # noqa: ARG001
            raise urllib.error.HTTPError(request.full_url, 429, "rate limited", Message(), None)

        monkeypatch.setattr(ai_service.urllib.request, "urlopen", http_error)
        with pytest.raises(ai_service.AITranslationError) as exc:
            ai_service._post_json("https://api.example.test/v1/x", {}, "sk-secret", 5.0)
        assert exc.value.status_code == 502
        assert "HTTP 429" in exc.value.detail
        assert "sk-secret" not in exc.value.detail

        def offline(request, timeout):  # noqa: ARG001
            raise urllib.error.URLError("connection refused")

        monkeypatch.setattr(ai_service.urllib.request, "urlopen", offline)
        with pytest.raises(ai_service.AITranslationError) as exc:
            ai_service._post_json("https://api.example.test/v1/x", {}, "sk-secret", 5.0)
        assert exc.value.status_code == 502
        assert exc.value.detail == "AI provider request failed"


class TestEndpoint:
    @pytest.mark.parametrize(
        "api_format,api_url,expected_url,response,expected_payload_keys",
        [
            (
                "responses",
                "https://api.example.test/v1",
                "https://api.example.test/v1/responses",
                {
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "title": "Resp",
                                            "excerpt": None,
                                            "content": "Resp body",
                                        }
                                    ),
                                }
                            ],
                        }
                    ]
                },
                {"model", "input", "max_output_tokens"},
            ),
            (
                "anthropic-messages",
                "https://api.example.test/v1",
                "https://api.example.test/v1/messages",
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "title": "Claude",
                                    "excerpt": "Claude excerpt",
                                    "content": "Claude body",
                                }
                            ),
                        }
                    ]
                },
                {"model", "max_tokens", "temperature", "system", "messages"},
            ),
        ],
    )
    async def test_builds_provider_specific_payloads_for_responses_and_anthropic(
        self,
        db_session,
        monkeypatch,
        api_format,
        api_url,
        expected_url,
        response,
        expected_payload_keys,
    ):
        source = await _add_source(db_session)
        _configure(
            monkeypatch,
            ai_translation_api_format=api_format,
            ai_translation_api_url=api_url,
        )
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout, received_format):
            calls.append(
                {
                    "url": url,
                    "payload": payload,
                    "api_key": api_key,
                    "timeout": timeout,
                    "format": received_format,
                }
            )
            return response

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        draft = await ai_service.generate_translation_draft(source, "en")
        assert draft.content.endswith("body")
        assert len(calls) == 1
        call = calls[0]
        assert call["url"] == expected_url
        assert call["format"] == api_format
        payload = call["payload"]
        assert isinstance(payload, dict)
        assert set(payload) == expected_payload_keys
        if api_format == "responses":
            assert payload["input"] == ai_service.build_messages(source, "en")
            assert payload["max_output_tokens"] == 2048
            assert "temperature" not in payload
        else:
            assert payload["system"] == ai_service.build_messages(source, "en")[0]["content"]
            assert payload["messages"] == ai_service.build_messages(source, "en")[1:]
            assert payload["max_tokens"] == 2048
            assert payload["temperature"] == 0.2

    async def test_opt_in_http_lan_base_url_is_normalized_for_remote_api(self, db_session, monkeypatch):
        source = await _add_source(db_session)
        _configure(
            monkeypatch,
            ai_translation_api_url="http://10.112.9.48:6789/v1",
            ai_translation_allow_insecure_http=True,
        )
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout):
            calls.append(
                {
                    "url": url,
                    "payload": payload,
                    "api_key": api_key,
                    "timeout": timeout,
                }
            )
            return _provider_completion()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        draft = await ai_service.generate_translation_draft(source, "en")
        assert draft.title == "Translated title"
        assert calls == [
            {
                "url": "http://10.112.9.48:6789/v1/chat/completions",
                "payload": {
                    "model": "test-model",
                    "messages": ai_service.build_messages(source, "en"),
                    "temperature": 0.2,
                    "max_tokens": 2048,
                },
                "api_key": "sk-test-secret",
                "timeout": 12.0,
            }
        ]

    async def test_generates_unpublished_draft_and_audits_without_key(
        self, client, db_session, editor_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch)
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout):
            calls.append(
                {
                    "url": url,
                    "payload": payload,
                    "api_key": api_key,
                    "timeout": timeout,
                }
            )
            return _provider_completion()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        response = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=editor_headers,
        )
        assert response.status_code == 201, response.text
        result = response.json()
        assert result["language"] == "en"
        assert result["id"] > 0

        draft = (await db_session.execute(select(models.Post).where(models.Post.id == result["id"]))).scalars().one()
        refreshed_source = (
            (await db_session.execute(select(models.Post).where(models.Post.id == source.id))).scalars().one()
        )
        assert draft.title == "Translated title"
        assert draft.excerpt == "Translated excerpt"
        assert draft.content == "# Translated body\n\nBody."
        assert draft.language == "en"
        assert draft.published is False
        assert draft.publish_at is None
        assert draft.translation_group_key == refreshed_source.translation_group_key
        assert draft.ai_assisted is True
        assert draft.slug

        admin_detail = await client.get(f"/api/admin/posts/{result['id']}", headers=editor_headers)
        assert admin_detail.status_code == 200
        assert admin_detail.json()["ai_assisted"] is True

        assert len(calls) == 1
        call = calls[0]
        assert call["url"] == "https://api.example.test/v1/chat/completions"
        assert call["api_key"] == "sk-test-secret"
        assert call["timeout"] == 12.0
        payload = call["payload"]
        assert isinstance(payload, dict)
        assert payload["model"] == "test-model"
        messages = payload["messages"]
        assert len(messages) == 2
        source_json = json.loads(messages[1]["content"])
        assert source_json["source_language"].startswith("Simplified Chinese")
        assert source_json["target_language"].startswith("English")
        assert source_json["title"] == "原始标题"
        assert source_json["content"] == SOURCE_CONTENT
        assert "sk-test-secret" not in json.dumps(payload, ensure_ascii=False)

        audit = (
            (
                await db_session.execute(
                    select(models.AuditLog).where(models.AuditLog.action == "ai_translation.generate")
                )
            )
            .scalars()
            .one()
        )
        metadata = json.loads(audit.metadata_json)
        assert metadata["source_post_id"] == source.id
        assert metadata["draft_post_id"] == draft.id
        assert metadata["target_language"] == "en"
        assert metadata["model"] == "test-model"
        assert "sk-test-secret" not in audit.metadata_json

    async def test_disabled_and_unauthenticated_fail_before_any_provider_call(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_completion()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        monkeypatch.setattr(settings, "ai_translation_enabled", False)
        response = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert response.status_code == 404
        assert called is False

        _configure(monkeypatch)
        unauth = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
        )
        assert unauth.status_code == 401
        assert called is False

    @pytest.mark.parametrize(
        "overrides,status_code,detail",
        [
            ({"ai_translation_api_key": None}, 503, "not configured"),
            ({"ai_translation_model": ""}, 503, "not configured"),
            ({"ai_translation_api_url": "http://api.example.test/v1"}, 503, "https URL"),
            ({"ai_translation_api_format": "unknown"}, 503, "AI_TRANSLATION_API_FORMAT"),
            ({"ai_translation_max_input_chars": 0}, 503, "input limit"),
            ({"ai_translation_max_output_tokens": 0}, 503, "output limit"),
        ],
    )
    async def test_invalid_provider_configuration_returns_503(
        self, client, db_session, auth_headers, monkeypatch, overrides, status_code, detail
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, **overrides)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_completion()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        response = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert response.status_code == status_code
        assert detail in response.json()["error"]["message"]
        assert called is False

    async def test_validates_source_language_and_input_limit_before_calling_provider(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch)

        def fake_post_json(*_args, **_kwargs):
            raise AssertionError("provider must not be called")

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        same_language = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "zh"},
            headers=auth_headers,
        )
        assert same_language.status_code == 422
        assert "different content language" in same_language.json()["error"]["message"]

        missing = await client.post(
            AI_DRAFT.format(post_id=999_999),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert missing.status_code == 422
        assert "Source post not found" in missing.json()["error"]["message"]

        _configure(monkeypatch, ai_translation_max_input_chars=10)
        too_long = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert too_long.status_code == 422
        assert "input limit" in too_long.json()["error"]["message"]

    async def test_provider_failure_or_bad_response_creates_no_draft(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch)

        def fail(*_args, **_kwargs):
            raise ai_service.AITranslationError("AI provider request failed", status_code=502)

        monkeypatch.setattr(ai_service, "_post_json", fail)
        failed = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert failed.status_code == 502
        assert "request failed" in failed.json()["error"]["message"]

        monkeypatch.setattr(
            ai_service,
            "_post_json",
            lambda *_args, **_kwargs: {"choices": [{"message": {"content": "not json"}}]},
        )
        invalid = await client.post(
            AI_DRAFT.format(post_id=source.id),
            json={"language": "en"},
            headers=auth_headers,
        )
        assert invalid.status_code == 502
        assert "invalid response" in invalid.json()["error"]["message"]

        all_posts = (await db_session.execute(select(models.Post))).scalars().all()
        assert [post.id for post in all_posts] == [source.id]


def _provider_summary(excerpt: str = "Suggested summary") -> dict:
    return {"choices": [{"message": {"content": json.dumps({"excerpt": excerpt}, ensure_ascii=False)}}]}


class TestSummary:
    def test_parses_fenced_json_and_truncates_excerpt(self):
        long = _provider_summary("  " + "摘" * 600 + "  ")
        long["choices"][0]["message"]["content"] = "```json\n" + long["choices"][0]["message"]["content"] + "\n```"
        excerpt = ai_service.parse_summary_response(long)
        assert len(excerpt) == ai_service.MAX_EXCERPT_LENGTH
        assert excerpt == "摘" * 500

    @pytest.mark.parametrize(
        "api_format,response",
        [
            (
                "responses",
                {
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps({"excerpt": "Responses summary"}),
                                }
                            ],
                        }
                    ]
                },
            ),
            (
                "anthropic-messages",
                {"content": [{"type": "text", "text": json.dumps({"excerpt": "Anthropic summary"})}]},
            ),
        ],
    )
    def test_parses_responses_and_anthropic_shapes(self, api_format, response):
        assert ai_service.parse_summary_response(response, api_format).endswith("summary")

    @pytest.mark.parametrize(
        "response",
        [
            {},
            {"choices": []},
            {"choices": [{"message": {"content": "not json"}}]},
            {"choices": [{"message": {"content": "[]"}}]},
            {"choices": [{"message": {"content": json.dumps({"excerpt": ""})}}]},
            {"choices": [{"message": {"content": json.dumps({"excerpt": 5})}}]},
        ],
    )
    def test_rejects_malformed_summary_responses(self, response):
        with pytest.raises(ai_service.AITranslationError) as exc:
            ai_service.parse_summary_response(response)
        assert exc.value.status_code == 502
        assert "invalid response" in exc.value.detail

    @pytest.mark.parametrize(
        "api_format,expected_keys,response",
        [
            (
                "chat-completions",
                {"model", "messages", "temperature", "max_tokens"},
                _provider_summary(),
            ),
            (
                "responses",
                {"model", "input", "max_output_tokens"},
                {"output_text": json.dumps({"excerpt": "Responses summary"})},
            ),
            (
                "anthropic-messages",
                {"model", "max_tokens", "temperature", "system", "messages"},
                {"content": [{"type": "text", "text": json.dumps({"excerpt": "Anthropic summary"})}]},
            ),
        ],
    )
    async def test_builds_provider_payloads_and_uses_summary_prompt(
        self, db_session, monkeypatch, api_format, expected_keys, response
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_summary_enabled=True, ai_translation_api_format=api_format)
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout, received_format="chat-completions"):
            calls.append(
                {
                    "url": url,
                    "payload": payload,
                    "api_key": api_key,
                    "timeout": timeout,
                    "format": received_format,
                }
            )
            return response

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        excerpt = await ai_service.generate_summary_draft(source)
        assert excerpt
        assert len(calls) == 1
        payload = calls[0]["payload"]
        assert isinstance(payload, dict)
        assert set(payload) == expected_keys
        if api_format == "chat-completions":
            messages = payload["messages"]
            assert isinstance(messages, list)
            assert messages[0]["content"] == ai_service._SUMMARY_SYSTEM_PROMPT
            source_json = json.loads(messages[1]["content"])
            assert source_json["language"].startswith("Simplified Chinese")
            assert source_json["title"] == source.title
            assert source_json["content"] == SOURCE_CONTENT
            assert "excerpt" not in source_json
        elif api_format == "responses":
            assert payload["input"][0]["content"] == ai_service._SUMMARY_SYSTEM_PROMPT
        else:
            assert payload["system"] == ai_service._SUMMARY_SYSTEM_PROMPT
            assert len(payload["messages"]) == 1
            assert json.loads(payload["messages"][0]["content"])["title"] == source.title

    async def test_endpoint_suggests_excerpt_without_mutating_or_creating_posts(
        self, client, db_session, editor_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_summary_enabled=True)
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout):
            calls.append(
                {
                    "url": url,
                    "payload": payload,
                    "api_key": api_key,
                    "timeout": timeout,
                }
            )
            return _provider_summary("  Suggested excerpt  ")

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        response = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=editor_headers,
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"excerpt": "Suggested excerpt"}

        refreshed = (await db_session.execute(select(models.Post).where(models.Post.id == source.id))).scalars().one()
        assert refreshed.title == source.title
        assert refreshed.excerpt == "原始摘要"
        assert refreshed.content == SOURCE_CONTENT
        all_posts = (await db_session.execute(select(models.Post))).scalars().all()
        assert [post.id for post in all_posts] == [source.id]

        assert len(calls) == 1
        assert calls[0]["api_key"] == "sk-test-secret"
        payload = calls[0]["payload"]
        assert isinstance(payload, dict)
        assert payload["model"] == "test-model"
        assert "sk-test-secret" not in json.dumps(payload, ensure_ascii=False)

        audit = (
            (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "ai_summary.generate")))
            .scalars()
            .one()
        )
        metadata = json.loads(audit.metadata_json)
        assert metadata == {"post_id": source.id, "language": "zh", "model": "test-model"}
        assert "sk-test-secret" not in audit.metadata_json

    async def test_disabled_unauthenticated_and_missing_source_fail_before_provider(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_summary()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        monkeypatch.setattr(settings, "ai_summary_enabled", False)
        disabled = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=auth_headers,
        )
        assert disabled.status_code == 404
        assert called is False

        _configure(monkeypatch, ai_summary_enabled=True)
        unauth = await client.post(AI_SUMMARY.format(post_id=source.id))
        assert unauth.status_code == 401
        assert called is False

        missing = await client.post(
            AI_SUMMARY.format(post_id=999_999),
            headers=auth_headers,
        )
        assert missing.status_code == 422
        assert "Source post not found" in missing.json()["error"]["message"]
        assert called is False

    async def test_requires_provider_config_and_validates_input(self, client, db_session, auth_headers, monkeypatch):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_summary_enabled=True, ai_translation_api_key=None)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_summary()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        unconfigured = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=auth_headers,
        )
        assert unconfigured.status_code == 503
        assert "not configured" in unconfigured.json()["error"]["message"]
        assert called is False

        _configure(monkeypatch, ai_summary_enabled=True, ai_translation_max_input_chars=10)
        too_long = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=auth_headers,
        )
        assert too_long.status_code == 422
        assert "input limit" in too_long.json()["error"]["message"]
        assert called is False

        _configure(monkeypatch, ai_summary_enabled=True)
        empty = models.Post(
            title="Empty",
            slug="empty-summary",
            language="en",
            content="   ",
            published=False,
        )
        db_session.add(empty)
        await db_session.flush()
        empty_response = await client.post(
            AI_SUMMARY.format(post_id=empty.id),
            headers=auth_headers,
        )
        assert empty_response.status_code == 422
        assert "no content" in empty_response.json()["error"]["message"]
        assert called is False

    async def test_provider_failure_or_invalid_response_creates_no_audit(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_summary_enabled=True)

        def fail(*_args, **_kwargs):
            raise ai_service.AITranslationError("AI provider request failed", status_code=502)

        monkeypatch.setattr(ai_service, "_post_json", fail)
        failed = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=auth_headers,
        )
        assert failed.status_code == 502
        assert "request failed" in failed.json()["error"]["message"]

        monkeypatch.setattr(
            ai_service,
            "_post_json",
            lambda *_args, **_kwargs: {"choices": [{"message": {"content": "not json"}}]},
        )
        invalid = await client.post(
            AI_SUMMARY.format(post_id=source.id),
            headers=auth_headers,
        )
        assert invalid.status_code == 502
        assert "invalid response" in invalid.json()["error"]["message"]

        audits = (
            (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "ai_summary.generate")))
            .scalars()
            .all()
        )
        assert audits == []


def _provider_review(
    summary: str = "Review summary",
    suggestions: list[dict[str, object]] | None = None,
) -> dict:
    items = suggestions
    if items is None:
        items = [
            {
                "category": "Clarity",
                "priority": "high",
                "issue": "The opening paragraph is dense",
                "suggestion": "Split it into shorter sentences",
            }
        ]
    return {
        "choices": [
            {"message": {"content": json.dumps({"summary": summary, "suggestions": items}, ensure_ascii=False)}}
        ]
    }


class TestReview:
    def test_parses_fenced_json_and_bounds_suggestions(self):
        items: list[dict[str, object]] = [
            {
                "category": "  " + "C" * 60 + "  ",
                "priority": " MEDIUM ",
                "issue": "  " + "I" * 600 + "  ",
                "suggestion": "  " + "S" * 1100 + "  ",
            }
            for _ in range(9)
        ]
        response = _provider_review(summary="  " + "S" * 600 + "  ", suggestions=items)
        response["choices"][0]["message"]["content"] = (
            "```json\n" + response["choices"][0]["message"]["content"] + "\n```"
        )
        review = ai_service.parse_review_response(response)
        assert len(review.summary) == ai_service.MAX_EXCERPT_LENGTH
        assert len(review.suggestions) == ai_service.MAX_REVIEW_SUGGESTIONS
        first = review.suggestions[0]
        assert first.priority == "medium"
        assert len(first.category) == ai_service.MAX_REVIEW_CATEGORY_LENGTH
        assert len(first.issue) == ai_service.MAX_REVIEW_ISSUE_LENGTH
        assert len(first.suggestion) == ai_service.MAX_REVIEW_SUGGESTION_LENGTH

    def test_allows_empty_suggestions_list(self):
        review = ai_service.parse_review_response(_provider_review("All good", []))
        assert review.summary == "All good"
        assert review.suggestions == []

    @pytest.mark.parametrize(
        "api_format,response",
        [
            (
                "responses",
                {"output_text": json.dumps({"summary": "Responses review", "suggestions": []})},
            ),
            (
                "anthropic-messages",
                {"content": [{"type": "text", "text": json.dumps({"summary": "Anthropic review", "suggestions": []})}]},
            ),
        ],
    )
    def test_parses_responses_and_anthropic_shapes(self, api_format, response):
        review = ai_service.parse_review_response(response, api_format)
        assert review.summary.endswith("review")

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"summary": "s", "suggestions": "not a list"},
            {"summary": "  ", "suggestions": []},
            {"summary": "s"},
            {"summary": "s", "suggestions": ["not a dict"]},
            {"summary": "s", "suggestions": [{"category": "c", "priority": "high", "issue": "i"}]},
            {"summary": "s", "suggestions": [{"category": "c", "priority": "urgent", "issue": "i", "suggestion": "s"}]},
            {"summary": "s", "suggestions": [{"category": " ", "priority": "low", "issue": "i", "suggestion": "s"}]},
            {"summary": "s", "suggestions": [{"category": "c", "priority": "low", "issue": " ", "suggestion": "s"}]},
            {"summary": "s", "suggestions": [{"category": "c", "priority": "low", "issue": "i", "suggestion": " "}]},
        ],
    )
    def test_rejects_malformed_review_payloads(self, payload):
        response = {"choices": [{"message": {"content": json.dumps(payload)}}]}
        with pytest.raises(ai_service.AITranslationError) as exc:
            ai_service.parse_review_response(response)
        assert exc.value.status_code == 502
        assert "invalid response" in exc.value.detail

    async def test_builds_review_prompt_and_payload(self, db_session, monkeypatch):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_review_enabled=True)
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout):
            calls.append({"url": url, "payload": payload, "api_key": api_key, "timeout": timeout})
            return _provider_review()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        review = await ai_service.generate_review_draft(source)
        assert review.suggestions[0].priority == "high"
        assert len(calls) == 1
        payload = calls[0]["payload"]
        assert isinstance(payload, dict)
        messages = payload["messages"]
        assert messages[0]["content"] == ai_service._REVIEW_SYSTEM_PROMPT
        source_json = json.loads(messages[1]["content"])
        assert source_json["language"].startswith("Simplified Chinese")
        assert source_json["title"] == source.title
        assert source_json["excerpt"] == "原始摘要"
        assert source_json["content"] == SOURCE_CONTENT
        assert "sk-test-secret" not in json.dumps(payload, ensure_ascii=False)

    async def test_endpoint_returns_suggestions_without_mutating_and_audits(
        self, client, db_session, editor_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_review_enabled=True)
        calls: list[dict[str, object]] = []

        def fake_post_json(url, payload, api_key, timeout):
            calls.append({"url": url, "payload": payload, "api_key": api_key, "timeout": timeout})
            return _provider_review(
                "Overall clear",
                [
                    {
                        "category": "Structure",
                        "priority": "medium",
                        "issue": "No section headings",
                        "suggestion": "Add headings for each topic",
                    },
                    {
                        "category": "Accessibility",
                        "priority": "low",
                        "issue": "Link text is generic",
                        "suggestion": "Describe the destination in link text",
                    },
                ],
            )

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        response = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=editor_headers,
        )
        assert response.status_code == 200, response.text
        assert response.json() == {
            "summary": "Overall clear",
            "suggestions": [
                {
                    "category": "Structure",
                    "priority": "medium",
                    "issue": "No section headings",
                    "suggestion": "Add headings for each topic",
                },
                {
                    "category": "Accessibility",
                    "priority": "low",
                    "issue": "Link text is generic",
                    "suggestion": "Describe the destination in link text",
                },
            ],
        }

        refreshed = (await db_session.execute(select(models.Post).where(models.Post.id == source.id))).scalars().one()
        assert refreshed.title == source.title
        assert refreshed.excerpt == "原始摘要"
        assert refreshed.content == SOURCE_CONTENT
        all_posts = (await db_session.execute(select(models.Post))).scalars().all()
        assert [post.id for post in all_posts] == [source.id]

        assert len(calls) == 1
        assert calls[0]["api_key"] == "sk-test-secret"
        payload = calls[0]["payload"]
        assert isinstance(payload, dict)
        assert payload["model"] == "test-model"
        assert "sk-test-secret" not in json.dumps(payload, ensure_ascii=False)

        audit = (
            (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "ai_review.generate")))
            .scalars()
            .one()
        )
        metadata = json.loads(audit.metadata_json)
        assert metadata == {
            "post_id": source.id,
            "language": "zh",
            "model": "test-model",
            "suggestion_count": 2,
        }
        assert "sk-test-secret" not in audit.metadata_json

    async def test_disabled_unauthenticated_and_missing_source_fail_before_provider(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_review()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        monkeypatch.setattr(settings, "ai_review_enabled", False)
        disabled = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=auth_headers,
        )
        assert disabled.status_code == 404
        assert called is False

        _configure(monkeypatch, ai_review_enabled=True)
        unauth = await client.post(AI_REVIEW.format(post_id=source.id))
        assert unauth.status_code == 401
        assert called is False

        missing = await client.post(
            AI_REVIEW.format(post_id=999_999),
            headers=auth_headers,
        )
        assert missing.status_code == 422
        assert "Source post not found" in missing.json()["error"]["message"]
        assert called is False

    async def test_validates_config_and_input_before_provider(self, client, db_session, auth_headers, monkeypatch):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_review_enabled=True, ai_translation_api_key=None)
        called = False

        def fake_post_json(*_args, **_kwargs):
            nonlocal called
            called = True
            return _provider_review()

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        unconfigured = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=auth_headers,
        )
        assert unconfigured.status_code == 503
        assert "not configured" in unconfigured.json()["error"]["message"]
        assert called is False

        _configure(monkeypatch, ai_review_enabled=True, ai_translation_max_input_chars=10)
        too_long = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=auth_headers,
        )
        assert too_long.status_code == 422
        assert "input limit" in too_long.json()["error"]["message"]
        assert called is False

        _configure(monkeypatch, ai_review_enabled=True)
        empty = models.Post(
            title="Empty",
            slug="empty-review",
            language="en",
            content="   ",
            published=False,
        )
        db_session.add(empty)
        await db_session.flush()
        empty_response = await client.post(
            AI_REVIEW.format(post_id=empty.id),
            headers=auth_headers,
        )
        assert empty_response.status_code == 422
        assert "no content" in empty_response.json()["error"]["message"]
        assert called is False

    async def test_provider_failure_or_invalid_response_creates_no_audit(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(monkeypatch, ai_review_enabled=True)

        def fail(*_args, **_kwargs):
            raise ai_service.AITranslationError("AI provider request failed", status_code=502)

        monkeypatch.setattr(ai_service, "_post_json", fail)
        failed = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=auth_headers,
        )
        assert failed.status_code == 502
        assert "request failed" in failed.json()["error"]["message"]

        monkeypatch.setattr(
            ai_service,
            "_post_json",
            lambda *_args, **_kwargs: {"choices": [{"message": {"content": "not json"}}]},
        )
        invalid = await client.post(
            AI_REVIEW.format(post_id=source.id),
            headers=auth_headers,
        )
        assert invalid.status_code == 502
        assert "invalid response" in invalid.json()["error"]["message"]

        audits = (
            (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "ai_review.generate")))
            .scalars()
            .all()
        )
        assert audits == []


class TestQuota:
    async def test_daily_quota_is_shared_across_features_before_provider_call(
        self, client, db_session, auth_headers, monkeypatch
    ):
        source = await _add_source(db_session)
        _configure(
            monkeypatch,
            ai_summary_enabled=True,
            ai_translation_enabled=True,
            ai_daily_request_limit=1,
        )
        ai_quota._LOCAL.clear()
        ai_quota._DEAD_UNTIL = 0.0
        ai_quota._REPORTED = False
        monkeypatch.setattr(ai_quota, "get_client", lambda: None)
        calls: list[str] = []

        def fake_post_json(url, _payload, _api_key, _timeout):
            calls.append(url)
            return _provider_summary("Quota suggestion")

        monkeypatch.setattr(ai_service, "_post_json", fake_post_json)
        try:
            first = await client.post(
                AI_SUMMARY.format(post_id=source.id),
                headers=auth_headers,
            )
            assert first.status_code == 200, first.text
            blocked = await client.post(
                AI_DRAFT.format(post_id=source.id),
                json={"language": "en"},
                headers=auth_headers,
            )
            assert blocked.status_code == 429
            assert "daily request limit" in blocked.json()["error"]["message"]
            assert len(calls) == 1
            all_posts = (await db_session.execute(select(models.Post))).scalars().all()
            assert [post.id for post in all_posts] == [source.id]
        finally:
            ai_quota._LOCAL.clear()
            ai_quota._DEAD_UNTIL = 0.0
            ai_quota._REPORTED = False
