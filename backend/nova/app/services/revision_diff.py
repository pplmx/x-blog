"""Content diff for post revisions, built on the standard library's difflib.

The diff is line-oriented and deterministic: input newlines are normalized to
LF (CRLF and lone CR included), a missing trailing newline is equivalent to a
present one, and changes are grouped as unified-diff hunks with three lines of
context. Output is bounded so a very large body cannot produce an unbounded
payload: line count, per-line length, and total characters are capped and the
``truncated`` flag records whether anything was omitted or shortened.
"""

from __future__ import annotations

import difflib
from typing import Literal, TypedDict

DiffKind = Literal["context", "add", "remove"]

CONTEXT_LINES = 3
MAX_DIFF_LINES = 500
MAX_DIFF_LINE_CHARS = 2_000
MAX_DIFF_CHARS = 100_000


class DiffLine(TypedDict):
    kind: DiffKind
    old_line: int | None
    new_line: int | None
    text: str


class ContentDiff(TypedDict):
    added: int
    removed: int
    truncated: bool
    lines: list[DiffLine]


def _normalize_newlines(content: str) -> str:
    return content.replace("\r\n", "\n").replace("\r", "\n")


def _split_lines(content: str) -> list[str]:
    """Split on normalized LF only, treating a final newline as a terminator.

    ``splitlines()`` also breaks on vertical tab/form feed/Unicode separators,
    which would make CJK or control-character prose produce surprising line
    boundaries, so split explicitly on LF instead.
    """
    normalized = _normalize_newlines(content)
    if not normalized:
        return []
    lines = normalized.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _trim_line(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_DIFF_LINE_CHARS:
        return text, False
    return text[:MAX_DIFF_LINE_CHARS], True


def diff_counts(old_content: str, new_content: str) -> tuple[int, int]:
    """Return ``(added, removed)`` line counts without materializing lines."""
    old_lines = _split_lines(old_content)
    new_lines = _split_lines(new_content)
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added += j2 - j1
        if tag in ("delete", "replace"):
            removed += i2 - i1
    return added, removed


def diff_content(old_content: str, new_content: str) -> ContentDiff:
    """Compare ``old_content`` -> ``new_content`` as bounded structured lines.

    Line numbers are 1-based per side; ``old_line`` is None for additions and
    ``new_line`` is None for removals. Counts cover the full diff even when the
    emitted ``lines`` are truncated.
    """
    old_lines = _split_lines(old_content)
    new_lines = _split_lines(new_content)
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)

    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            added += j2 - j1
        if tag in ("delete", "replace"):
            removed += i2 - i1

    lines: list[DiffLine] = []
    truncated = False
    exhausted = False
    total_chars = 0

    def emit(kind: DiffKind, old_line: int | None, new_line: int | None, text: str) -> None:
        nonlocal truncated, exhausted, total_chars
        if exhausted:
            return
        if len(lines) >= MAX_DIFF_LINES:
            truncated = exhausted = True
            return
        text, line_trimmed = _trim_line(text)
        truncated = truncated or line_trimmed
        if total_chars + len(text) > MAX_DIFF_CHARS:
            truncated = exhausted = True
            return
        total_chars += len(text)
        lines.append({"kind": kind, "old_line": old_line, "new_line": new_line, "text": text})

    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for offset in range(i2 - i1):
                    emit("context", i1 + offset + 1, j1 + offset + 1, old_lines[i1 + offset])
            elif tag == "delete":
                for offset in range(i2 - i1):
                    emit("remove", i1 + offset + 1, None, old_lines[i1 + offset])
            elif tag == "insert":
                for offset in range(j2 - j1):
                    emit("add", None, j1 + offset + 1, new_lines[j1 + offset])
            else:  # replace
                for offset in range(i2 - i1):
                    emit("remove", i1 + offset + 1, None, old_lines[i1 + offset])
                for offset in range(j2 - j1):
                    emit("add", None, j1 + offset + 1, new_lines[j1 + offset])
            if exhausted:
                break
        if exhausted:
            break

    return {"added": added, "removed": removed, "truncated": truncated, "lines": lines}
