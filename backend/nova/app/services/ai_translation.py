"""Default-off AI translation draft generation through a remote model API.

The operator configures an OpenAI-compatible chat-completions endpoint
(``AI_TRANSLATION_API_URL``), API key, and model. Generation is triggered only
by an explicit admin click, sends only the source post's title/excerpt/content,
and creates an unpublished draft for human review in the normal editor. The
provider key is never logged or stored; upstream responses are parsed as a
strict JSON object and bounded before becoming draft content.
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
from app.config import SUPPORTED_CONTENT_LANGUAGES, settings
from app.middleware import get_logger

logger = get_logger(__name__)

MAX_TITLE_LENGTH = 200
MAX_EXCERPT_LENGTH = 500
MAX_CONTENT_LENGTH = 200_000
MAX_RESPONSE_BYTES = 2_000_000
USER_AGENT = "X-Blog-AI-Translation/0.1"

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


def parse_provider_response(data: object) -> AITranslationDraft:
    """Extract the assistant JSON draft from an OpenAI-compatible response."""
    if not isinstance(data, dict):
        raise _invalid_response()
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
    return _parse_draft_content(content)


def _post_json(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> object:
    """POST JSON to the configured model endpoint (runs in a worker thread)."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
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


def _normalize_api_url(api_url: str) -> str:
    """Validate the configured endpoint and normalize base URLs to chat/completions."""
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
    path = parsed.path.rstrip("/")
    if not path.endswith("/chat/completions"):
        path = f"{path}/chat/completions" if path else "/chat/completions"
    return urlunsplit((scheme, parsed.netloc, path, parsed.query, ""))


def _resolve_config() -> tuple[str, str, str, float, int]:
    if not settings.ai_translation_enabled:
        raise AITranslationError("AI translation is disabled", status_code=404)
    api_url = (settings.ai_translation_api_url or "").strip()
    api_key = (settings.ai_translation_api_key or "").strip()
    model = (settings.ai_translation_model or "").strip()
    if not api_url or not api_key or not model:
        raise AITranslationError("AI translation is not configured", status_code=503)
    api_url = _normalize_api_url(api_url)
    timeout = settings.ai_translation_timeout_seconds
    if not isinstance(timeout, int | float) or timeout <= 0:
        timeout = 60.0
    timeout = min(float(timeout), 180.0)
    max_chars = settings.ai_translation_max_input_chars
    if not isinstance(max_chars, int) or max_chars <= 0:
        raise AITranslationError("AI translation input limit is misconfigured", status_code=503)
    return api_url, api_key, model, timeout, max_chars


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


async def generate_translation_draft(
    post: models.Post,
    target_language: str,
) -> AITranslationDraft:
    """Call the configured remote model API and return an unpublished draft payload."""
    api_url, api_key, model, timeout, max_chars = _resolve_config()
    if target_language not in SUPPORTED_CONTENT_LANGUAGES:
        raise AITranslationError("Unsupported target language", status_code=422)
    if target_language == post.language:
        raise AITranslationError(
            "A translation must use a different content language than its source",
            status_code=422,
        )
    title = post.title or ""
    excerpt = post.excerpt or ""
    content = post.content or ""
    if not content.strip():
        raise AITranslationError("Source post has no content to translate", status_code=422)
    if len(title) + len(excerpt) + len(content) > max_chars:
        raise AITranslationError(
            f"Post content exceeds the AI translation input limit ({max_chars} characters)",
            status_code=422,
        )
    payload = {
        "model": model,
        "messages": build_messages(post, target_language),
        "temperature": 0.2,
    }
    data = await asyncio.to_thread(_post_json, api_url, payload, api_key, timeout)
    return parse_provider_response(data)
