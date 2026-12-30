"""Pure normalization and matching helpers for the comment spam blocklist.

Rules are stored in normalized form (``keyword`` -> NFKC/casefolded with
collapsed whitespace; ``domain`` -> lowercase ASCII IDNA hostname) so duplicate
detection is case-insensitive and matching is deterministic. Public comment
content is normalized the same way before checking.

Keyword rules are case-insensitive substrings of the normalized content.
Domain rules match a hostname token (optionally a subdomain) inside plain text
or URLs, with host-label boundaries so ``spam.example`` never matches
``notspam.example`` or ``spam.example.evil`` while still matching
``https://spam.example:8080/path`` and ``user@spam.example``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

RULE_KINDS = ("keyword", "domain")
MAX_KEYWORD_LENGTH = 100
MAX_DOMAIN_LENGTH = 253
MAX_RULE_COUNT = 200
# Raw request/snapshot guard before normalization; normalized values have the
# tighter per-kind bounds above.
MAX_RULE_INPUT_LENGTH = 300

_LABEL_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\Z")
_WHITESPACE_PATTERN = re.compile(r"\s+")


def _has_control_character(value: str) -> bool:
    return any(unicodedata.category(ch) == "Cc" for ch in value)


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return _WHITESPACE_PATTERN.sub(" ", normalized).strip()


def normalize_block_rule_value(kind: str, value: object) -> str:
    """Validate and canonicalize a blocklist rule value.

    Raises ``ValueError`` for an unknown kind, empty/oversized value, NUL or
    other control characters, or a malformed domain. Callers map that to 422.
    """
    if kind not in RULE_KINDS:
        raise ValueError(f"kind must be one of {list(RULE_KINDS)}")
    if not isinstance(value, str):
        raise ValueError("value must be a string")
    if len(value) > MAX_RULE_INPUT_LENGTH:
        raise ValueError(f"value must be at most {MAX_RULE_INPUT_LENGTH} characters")
    if _has_control_character(value):
        raise ValueError("value must not contain control characters")

    if kind == "keyword":
        normalized = _normalize_text(value)
        if not normalized:
            raise ValueError("keyword must not be empty")
        if len(normalized) > MAX_KEYWORD_LENGTH:
            raise ValueError(f"keyword must be at most {MAX_KEYWORD_LENGTH} characters after normalization")
        return normalized

    raw = unicodedata.normalize("NFKC", value).strip().casefold()
    if not raw:
        raise ValueError("domain must not be empty")
    if any(ch.isspace() for ch in raw):
        raise ValueError("domain must not contain whitespace")
    if raw.endswith("."):
        raw = raw[:-1]
    if not raw:
        raise ValueError("domain must not be empty")
    if any(sep in raw for sep in ("://", "/", ":", "@", "?", "#", "\\")):
        raise ValueError("domain must be a hostname without scheme, port, or path")
    try:
        ascii_domain = raw.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("domain must be a valid domain name") from exc
    if len(ascii_domain) > MAX_DOMAIN_LENGTH:
        raise ValueError(f"domain must be at most {MAX_DOMAIN_LENGTH} characters")
    labels = ascii_domain.split(".")
    if len(labels) < 2:
        raise ValueError("domain must include at least two labels")
    for label in labels:
        if not 1 <= len(label) <= 63 or _LABEL_PATTERN.fullmatch(label) is None:
            raise ValueError("domain must be a valid domain name")
    if labels[-1].isdigit():
        raise ValueError("domain must have a non-numeric top-level domain")
    return ascii_domain


_HOST_LABEL = r"[^\W_](?:(?:[^\W_]|-)*[^\W_])?"


@lru_cache(maxsize=512)
def _domain_pattern(domain: str) -> re.Pattern[str]:
    # Optional leading subdomain labels: match `sub.spam.example` for rule
    # `spam.example` without letting `notspam.example` or `spam.example.evil`
    # match. Ports/paths/schemes are outside the host token and therefore fine.
    escaped = re.escape(domain)
    return re.compile(rf"(?<![\w-])(?:{_HOST_LABEL}\.)*{escaped}(?![\w-]|\.{_HOST_LABEL})")


@lru_cache(maxsize=512)
def _domain_variants(domain: str) -> tuple[str, ...]:
    """Match both the stored ASCII IDNA rule and its Unicode spelling."""
    variants = [domain]
    try:
        decoded = domain.encode("ascii").decode("idna")
    except UnicodeError:
        decoded = ""
    if decoded:
        normalized = _normalize_text(decoded)
        if normalized and normalized not in variants:
            variants.append(normalized)
    return tuple(variants)


def content_matches_rules(rules: Iterable[tuple[str, str]], content: str) -> bool:
    """Return True when ``content`` matches any normalized ``(kind, value)`` rule."""
    if not content:
        return False
    normalized_content = _normalize_text(content)
    if not normalized_content:
        return False
    for kind, value in rules:
        if kind == "keyword" and value and value in normalized_content:
            return True
        if (
            kind == "domain"
            and value
            and any(
                _domain_pattern(variant).search(normalized_content) is not None for variant in _domain_variants(value)
            )
        ):
            return True
    return False
