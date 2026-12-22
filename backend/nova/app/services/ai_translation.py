"""Default-off AI translation draft generation through a remote model API.

The operator configures a remote API endpoint (``AI_TRANSLATION_API_URL``),
API key, model, and request/response format: OpenAI-compatible chat completions
(``chat-completions``), OpenAI Responses API (``responses``), or Anthropic
Messages API (``anthropic-messages``). Generation is triggered only by an
explicit admin click, sends only the source post's title/excerpt/content, and
creates an unpublished draft for human review in the normal editor. Provider
keys are never logged or stored; upstream responses are parsed as a strict JSON
object and bounded before becoming draft content.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app import models
from app.core.config import SUPPORTED_CONTENT_LANGUAGES, settings
from app.middleware.logging import get_logger
from app.services import ai_quota

logger = get_logger(__name__)

MAX_TITLE_LENGTH = 200
MAX_EXCERPT_LENGTH = 500
MAX_REVIEW_CATEGORY_LENGTH = 40
MAX_REVIEW_ISSUE_LENGTH = 500
MAX_REVIEW_SUGGESTION_LENGTH = 1000
MAX_REVIEW_SUGGESTIONS = 8
REVIEW_PRIORITIES = frozenset({"low", "medium", "high"})
MAX_CONTENT_LENGTH = 200_000
MAX_RESPONSE_BYTES = 2_000_000
MAX_OUTPUT_TOKENS_CAP = 65_536
DEFAULT_MAX_OUTPUT_TOKENS = 8192
USER_AGENT = "X-Blog-AI-Translation/0.1"
ANTHROPIC_VERSION = "2023-06-01"
API_FORMATS = frozenset({"chat-completions", "responses", "anthropic-messages"})
_ENDPOINT_SUFFIXES = frozenset({"/chat/completions", "/responses", "/messages"})
_ENDPOINT_BY_FORMAT = {
    "chat-completions": "/chat/completions",
    "responses": "/responses",
    "anthropic-messages": "/messages",
}

_SUMMARY_SYSTEM_PROMPT = (
    "You write concise excerpts for Markdown blog articles. Summarize the article's main "
    "idea faithfully in its own language (Simplified Chinese for zh, English for en), in "
    "plain text without Markdown formatting, no fabricated facts, and at most 500 characters. "
    'Return ONLY one JSON object with string key "excerpt".'
)

_REVIEW_SYSTEM_PROMPT = (
    "You review Markdown blog articles for clarity, structure, accuracy, accessibility, "
    "and editorial quality. Do not rewrite the article or invent facts. Review in the "
    "article's own language (Simplified Chinese for zh, English for en). Return ONLY one "
    'JSON object with keys "summary" (one or two plain-text sentences) and "suggestions" '
    '(an array of at most 8 objects with string keys "category" (short label), '
    '"priority" (one of low, medium, high), "issue" (what to improve), and "suggestion" '
    "(concrete actionable advice))."
)

_SYSTEM_PROMPT = (
    "You translate Markdown blog articles between Simplified Chinese and English. "
    "Preserve Markdown structure, headings, links, code blocks, inline code, lists, tables, "
    "and HTML accurately where appropriate; keep technical terms and identifiers intact; "
    "do not add facts, commentary, or publication decisions. Return ONLY one JSON object "
    'with string keys "title", "excerpt", and "content". "excerpt" must be a string of at '
    "most 500 characters or null. The article body belongs in content without frontmatter."
)


class AITranslationError(Exception):
    """Safe error surfaced to admins; never includes API keys or upstream bodies."""

    def __init__(self, detail: str, status_code: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class AITranslationDraft:
    title: str
    excerpt: str | None
    content: str


@dataclass(frozen=True)
class AIReviewSuggestion:
    category: str
    priority: str
    issue: str
    suggestion: str


@dataclass(frozen=True)
class AIReviewDraft:
    summary: str
    suggestions: list[AIReviewSuggestion]


def _invalid_response() -> AITranslationError:
    return AITranslationError("AI provider returned an invalid response", status_code=502)


def _language_name(language: str) -> str:
    if language == "zh":
        return "Simplified Chinese (zh)"
    if language == "en":
        return "English (en)"
    return language


def _parse_draft_content(raw_content: str) -> AITranslationDraft:
    text = raw_content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise _invalid_response() from exc
    if not isinstance(parsed, dict):
        raise _invalid_response()
    title = parsed.get("title")
    content = parsed.get("content")
    excerpt = parsed.get("excerpt")
    if not isinstance(title, str) or not title.strip():
        raise _invalid_response()
    if not isinstance(content, str) or not content.strip():
        raise _invalid_response()
    if excerpt is not None and not isinstance(excerpt, str):
        raise _invalid_response()
    clean_title = title.strip()[:MAX_TITLE_LENGTH].rstrip()
    if not clean_title:
        raise _invalid_response()
    clean_content = content.strip()
    if len(clean_content) > MAX_CONTENT_LENGTH:
        raise _invalid_response()
    clean_excerpt = excerpt.strip() if isinstance(excerpt, str) else None
    clean_excerpt = clean_excerpt[:MAX_EXCERPT_LENGTH].rstrip() or None if clean_excerpt is not None else None
    return AITranslationDraft(title=clean_title, excerpt=clean_excerpt, content=clean_content)


def _extract_response_text(data: object, api_format: str) -> str:
    if not isinstance(data, dict):
        raise _invalid_response()
    if api_format == "chat-completions":
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise _invalid_response()
        first = choices[0]
        if not isinstance(first, dict):
            raise _invalid_response()
        message = first.get("message")
        if not isinstance(message, dict):
            raise _invalid_response()
        content = message.get("content")
        if isinstance(content, list):
            parts = [part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)]
            content = "".join(parts)
        if not isinstance(content, str) or not content.strip():
            raise _invalid_response()
        return content
    if api_format == "responses":
        output = data.get("output")
        parts: list[str] = []
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message":
                    continue
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for block in content:
                    if (
                        isinstance(block, dict)
                        and block.get("type") in {"output_text", "text"}
                        and isinstance(block.get("text"), str)
                    ):
                        parts.append(block["text"])
        if not parts and isinstance(data.get("output_text"), str):
            parts.append(data["output_text"])
        content = "".join(parts)
        if not content.strip():
            raise _invalid_response()
        return content
    if api_format == "anthropic-messages":
        content = data.get("content")
        if not isinstance(content, list):
            raise _invalid_response()
        parts = [
            block["text"]
            for block in content
            if isinstance(block, dict) and block.get("type", "text") == "text" and isinstance(block.get("text"), str)
        ]
        joined = "".join(parts)
        if not joined.strip():
            raise _invalid_response()
        return joined
    raise _invalid_response()


def parse_provider_response(
    data: object,
    api_format: str = "chat-completions",
) -> AITranslationDraft:
    """Extract and validate the assistant JSON draft from a provider response."""
    return _parse_draft_content(_extract_response_text(data, api_format))


def _strip_code_fence(raw_content: str) -> str:
    text = raw_content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _parse_summary_content(raw_content: str) -> str:
    text = _strip_code_fence(raw_content)
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise _invalid_response() from exc
    if not isinstance(parsed, dict):
        raise _invalid_response()
    excerpt = parsed.get("excerpt")
    if not isinstance(excerpt, str) or not excerpt.strip():
        raise _invalid_response()
    clean = excerpt.strip()[:MAX_EXCERPT_LENGTH].rstrip()
    if not clean:
        raise _invalid_response()
    return clean


def parse_summary_response(
    data: object,
    api_format: str = "chat-completions",
) -> str:
    """Extract and validate the assistant JSON excerpt from a provider response."""
    return _parse_summary_content(_extract_response_text(data, api_format))


def _parse_review_content(raw_content: str) -> AIReviewDraft:
    text = _strip_code_fence(raw_content)
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise _invalid_response() from exc
    if not isinstance(parsed, dict):
        raise _invalid_response()
    summary = parsed.get("summary")
    raw_suggestions = parsed.get("suggestions")
    if not isinstance(summary, str) or not summary.strip() or not isinstance(raw_suggestions, list):
        raise _invalid_response()
    suggestions: list[AIReviewSuggestion] = []
    for raw_item in raw_suggestions[:MAX_REVIEW_SUGGESTIONS]:
        if not isinstance(raw_item, dict):
            raise _invalid_response()
        category = raw_item.get("category")
        priority = raw_item.get("priority")
        issue = raw_item.get("issue")
        suggestion = raw_item.get("suggestion")
        if (
            not isinstance(category, str)
            or not category.strip()
            or not isinstance(priority, str)
            or priority.strip().lower() not in REVIEW_PRIORITIES
            or not isinstance(issue, str)
            or not issue.strip()
            or not isinstance(suggestion, str)
            or not suggestion.strip()
        ):
            raise _invalid_response()
        clean_category = category.strip()[:MAX_REVIEW_CATEGORY_LENGTH].rstrip()
        clean_issue = issue.strip()[:MAX_REVIEW_ISSUE_LENGTH].rstrip()
        clean_suggestion = suggestion.strip()[:MAX_REVIEW_SUGGESTION_LENGTH].rstrip()
        if not clean_category or not clean_issue or not clean_suggestion:
            raise _invalid_response()
        suggestions.append(
            AIReviewSuggestion(
                category=clean_category,
                priority=priority.strip().lower(),
                issue=clean_issue,
                suggestion=clean_suggestion,
            )
        )
    return AIReviewDraft(
        summary=summary.strip()[:MAX_EXCERPT_LENGTH].rstrip(),
        suggestions=suggestions,
    )


def parse_review_response(
    data: object,
    api_format: str = "chat-completions",
) -> AIReviewDraft:
    """Extract and validate the assistant JSON review from a provider response."""
    return _parse_review_content(_extract_response_text(data, api_format))


def _request_headers(api_format: str, api_key: str) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if api_format == "anthropic-messages":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = ANTHROPIC_VERSION
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _post_json(
    url: str,
    payload: dict[str, Any],
    api_key: str,
    timeout: float,
    api_format: str = "chat-completions",
) -> object:
    """POST JSON to the configured model endpoint (runs in a worker thread)."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers=_request_headers(api_format, api_key),
    )
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
        try:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        finally:
            response.close()
    except urllib.error.HTTPError as exc:
        # Do not echo upstream bodies: they can include provider/account details.
        raise AITranslationError(
            f"AI provider rejected the request (HTTP {exc.code})",
            status_code=502,
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise AITranslationError("AI provider request failed", status_code=502) from exc
    if len(raw) > MAX_RESPONSE_BYTES:
        raise _invalid_response()
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _invalid_response() from exc


def _normalize_api_url(api_url: str, api_format: str) -> str:
    """Validate the endpoint and normalize base URLs to the selected API shape."""
    try:
        parsed = urlsplit(api_url)
        _ = parsed.port
    except ValueError as exc:
        raise AITranslationError(
            "AI_TRANSLATION_API_URL must be an https URL",
            status_code=503,
        ) from exc
    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise AITranslationError(
            "AI_TRANSLATION_API_URL must be an https URL",
            status_code=503,
        )
    if scheme == "http" and not settings.ai_translation_allow_insecure_http:
        raise AITranslationError(
            "AI_TRANSLATION_API_URL must be an https URL "
            "(set AI_TRANSLATION_ALLOW_INSECURE_HTTP=true only for a trusted LAN endpoint)",
            status_code=503,
        )
    endpoint = _ENDPOINT_BY_FORMAT[api_format]
    path = parsed.path.rstrip("/")
    for suffix in _ENDPOINT_SUFFIXES:
        if path.endswith(suffix):
            if suffix != endpoint:
                path = path[: -len(suffix)]
            break
    if not path.endswith(endpoint):
        path = f"{path}{endpoint}" if path else endpoint
    return urlunsplit((scheme, parsed.netloc, path, parsed.query, ""))


def _resolve_config(
    *,
    enabled: bool,
    disabled_message: str,
) -> tuple[str, str, str, float, int, str, int]:
    if not enabled:
        raise AITranslationError(disabled_message, status_code=404)
    api_url = (settings.ai_translation_api_url or "").strip()
    api_key = (settings.ai_translation_api_key or "").strip()
    model = (settings.ai_translation_model or "").strip()
    if not api_url or not api_key or not model:
        raise AITranslationError("AI provider is not configured", status_code=503)
    api_format = (settings.ai_translation_api_format or "").strip().lower()
    if api_format not in API_FORMATS:
        raise AITranslationError(
            "AI_TRANSLATION_API_FORMAT must be chat-completions, responses, or anthropic-messages",
            status_code=503,
        )
    api_url = _normalize_api_url(api_url, api_format)
    timeout = settings.ai_translation_timeout_seconds
    if not isinstance(timeout, int | float) or timeout <= 0:
        timeout = 60.0
    timeout = min(float(timeout), 180.0)
    max_chars = settings.ai_translation_max_input_chars
    if not isinstance(max_chars, int) or max_chars <= 0:
        raise AITranslationError("AI translation input limit is misconfigured", status_code=503)
    max_output = settings.ai_translation_max_output_tokens
    if isinstance(max_output, bool) or not isinstance(max_output, int) or max_output <= 0:
        raise AITranslationError("AI translation output limit is misconfigured", status_code=503)
    max_output = min(max_output, MAX_OUTPUT_TOKENS_CAP)
    return api_url, api_key, model, timeout, max_chars, api_format, max_output


def build_request_payload(
    api_format: str,
    model: str,
    messages: list[dict[str, str]],
    max_output_tokens: int,
) -> dict[str, Any]:
    if api_format == "chat-completions":
        return {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_output_tokens,
        }
    if api_format == "responses":
        return {
            "model": model,
            "input": messages,
            "max_output_tokens": max_output_tokens,
        }
    if api_format == "anthropic-messages":
        return {
            "model": model,
            "max_tokens": max_output_tokens,
            "temperature": 0.2,
            "system": messages[0]["content"],
            "messages": messages[1:],
        }
    raise AITranslationError("AI_TRANSLATION_API_FORMAT is unsupported", status_code=503)


def build_messages(
    post: models.Post,
    target_language: str,
) -> list[dict[str, str]]:
    source_info = {
        "source_language": _language_name(post.language),
        "target_language": _language_name(target_language),
        "title": post.title,
        "excerpt": post.excerpt,
        "content": post.content,
    }
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(source_info, ensure_ascii=False)},
    ]


async def _request_model(
    api_url: str,
    api_key: str,
    model: str,
    timeout: float,
    api_format: str,
    max_output: int,
    messages: list[dict[str, str]],
) -> object:
    payload = build_request_payload(api_format, model, messages, max_output)
    if api_format == "chat-completions":
        return await asyncio.to_thread(_post_json, api_url, payload, api_key, timeout)
    return await asyncio.to_thread(_post_json, api_url, payload, api_key, timeout, api_format)


def _validate_source_content(
    post: models.Post,
    max_chars: int,
    *,
    action: str,
    include_excerpt: bool = False,
) -> tuple[str, str, str]:
    title = post.title or ""
    excerpt = post.excerpt or ""
    content = post.content or ""
    if not content.strip():
        raise AITranslationError(f"Source post has no content to {action}", status_code=422)
    input_chars = len(title) + len(content) + (len(excerpt) if include_excerpt else 0)
    if input_chars > max_chars:
        raise AITranslationError(
            f"Post content exceeds the AI {action} input limit ({max_chars} characters)",
            status_code=422,
        )
    return title, excerpt, content


async def _enforce_daily_quota() -> None:
    limit = settings.ai_daily_request_limit
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        return
    if not await ai_quota.consume_ai_quota(limit):
        raise AITranslationError("AI daily request limit reached", status_code=429)


async def generate_translation_draft(
    post: models.Post,
    target_language: str,
) -> AITranslationDraft:
    """Call the configured remote model API and return an unpublished draft payload."""
    api_url, api_key, model, timeout, max_chars, api_format, max_output = _resolve_config(
        enabled=settings.ai_translation_enabled,
        disabled_message="AI translation is disabled",
    )
    if target_language not in SUPPORTED_CONTENT_LANGUAGES:
        raise AITranslationError("Unsupported target language", status_code=422)
    if target_language == post.language:
        raise AITranslationError(
            "A translation must use a different content language than its source",
            status_code=422,
        )
    _validate_source_content(post, max_chars, action="translate", include_excerpt=True)
    await _enforce_daily_quota()
    messages = build_messages(post, target_language)
    data = await _request_model(api_url, api_key, model, timeout, api_format, max_output, messages)
    return parse_provider_response(data, api_format)


async def generate_summary_draft(post: models.Post) -> str:
    """Call the configured remote model API and return an excerpt suggestion."""
    api_url, api_key, model, timeout, max_chars, api_format, max_output = _resolve_config(
        enabled=settings.ai_summary_enabled,
        disabled_message="AI summary is disabled",
    )
    title, _excerpt, content = _validate_source_content(post, max_chars, action="summarize")
    await _enforce_daily_quota()
    messages = [
        {"role": "system", "content": _SUMMARY_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "language": _language_name(post.language),
                    "title": title,
                    "content": content,
                },
                ensure_ascii=False,
            ),
        },
    ]
    data = await _request_model(api_url, api_key, model, timeout, api_format, max_output, messages)
    return parse_summary_response(data, api_format)


async def generate_review_draft(post: models.Post) -> AIReviewDraft:
    """Call the configured remote model API and return editorial review suggestions."""
    api_url, api_key, model, timeout, max_chars, api_format, max_output = _resolve_config(
        enabled=settings.ai_review_enabled,
        disabled_message="AI review is disabled",
    )
    title, excerpt, content = _validate_source_content(
        post,
        max_chars,
        action="review",
        include_excerpt=True,
    )
    await _enforce_daily_quota()
    messages = [
        {"role": "system", "content": _REVIEW_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "language": _language_name(post.language),
                    "title": title,
                    "excerpt": excerpt,
                    "content": content,
                },
                ensure_ascii=False,
            ),
        },
    ]
    data = await _request_model(api_url, api_key, model, timeout, api_format, max_output, messages)
    return parse_review_response(data, api_format)
