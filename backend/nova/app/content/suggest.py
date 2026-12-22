"""Pure fuzzy scoring/ranking for public search-term suggestions.

The public search is exact substring + tsvector, with no fuzzy layer; the
suggest endpoint scores a bounded vocabulary (see ``services.search``) with
plain Python edit distance. Edit distance works on code points, so a Chinese
one-character typo ("响应试" → "响应式") scores exactly like an ASCII one.

This module contains no I/O so thresholds and scoring are unit-testable
without a database.
"""

from __future__ import annotations

# Minimum normalized similarity for a candidate to be offered. 0.5 admits a
# single-edit miss even in a short CJK term (2-char "前段" → "前端" is 0.5),
# which is THE canonical Chinese typo; the distance-based short-string guard
# below keeps genuine noise ("ab" → "cd") out while this floor stays permissive.
# Random long strings sit well under it ("设计模式" vs "装饰模式" is 0.33).
SUGGEST_MIN_SCORE = 0.5
# Terms this short are guarded by ABSOLUTE edit distance (≤ 1), not just the
# ratio — a 1-edit neighbor at 2-3 code points is a loud signal, and a bare
# ratio would let 1-char queries spray suggestions everywhere.
SHORT_TERM_LEN = 3
# Upper bound on how many recent post titles enter the vocabulary. Titles are
# the largest source; 150 recent ones cover "I half-remember the title" far
# better than the marginal cost of scanning thousands.
VOCAB_TITLE_LIMIT = 150
# Published static pages are few, but keep the suggestion corpus bounded too.
VOCAB_PAGE_TITLE_LIMIT = 100
# Default/API cap for the number of suggestions returned per query.
SUGGEST_LIMIT = 4


def levenshtein(a: str, b: str) -> int:
    """Classic two-row DP edit distance over Python code points.

    Being code-point based it is CJK-correct for free: a substituted Chinese
    character is one edit, exactly like an ASCII one (no byte-length skew).
    """
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * lb
        for j, cb in enumerate(b, 1):
            cur[j] = min(
                prev[j] + 1,  # deletion
                cur[j - 1] + 1,  # insertion
                prev[j - 1] + (0 if ca == cb else 1),  # substitution
            )
        prev = cur
    return prev[lb]


def score_candidate(query: str, candidate: str) -> float:
    """Normalized similarity of a query against one vocabulary candidate.

    Returns a float in [0, 1]: 1 - edit_distance / max_len for the whole
    string, falling back to a term-coverage bonus when the query has multiple
    whitespace terms and the candidate is long (full-string distance dilutes
    fast on long titles even when every term matches). Ranking only — pass/fail
    lives in ``should_suggest``. Pure — no I/O — so thresholds are
    unit-testable without a database.
    """
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    full = 1.0 - levenshtein(q, c) / max(len(q), len(c))
    terms = q.split()
    if len(terms) > 1:
        hit = sum(1 for t in terms if t in c)
        term_ratio = hit / len(terms)
        full = max(full, term_ratio * 0.85)
    return full


def should_suggest(query: str, candidate: str, score: float) -> bool:
    """Whether ``score`` is strong enough to offer this candidate.

    Length-aware: a 1-edit miss in short terms is a strong signal even at a
    low ratio (the 2-char CJK typo "前段" → "前端"), so short strings demand
    an ABSOLUTE distance ≤ 1; longer strings just need the ratio floor. A
    one-character query is too ambiguous to ever suggest (avoids "a" →
    every-a-word spray).
    """
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return False
    if len(q) < 2 or len(c) < 2:
        return False
    if min(len(q), len(c)) <= SHORT_TERM_LEN:
        return levenshtein(q, c) <= 1 and score >= SUGGEST_MIN_SCORE
    return score >= SUGGEST_MIN_SCORE
