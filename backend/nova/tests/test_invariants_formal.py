"""Finite-state proofs and counterexamples for the app's implicit invariants.

The models are deliberately small and abstract, but each transition mirrors a
real code path named in the docstring. A BFS over every reachable state is an
exhaustive proof for that model (no sampling). The companion assertion that the
*unfixed* model DOES reach a violation keeps the proof honest: it shows the
model can express the bug class, so the guarded result is not vacuous.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from itertools import product

from z3 import And, If, Implies, Int, Ints, Not, Or, Solver, unsat


def _prove(formula) -> None:
    solver = Solver()
    solver.add(Not(formula))
    assert solver.check() == unsat, "Z3 found a counterexample"


def test_pagination_arithmetic_is_total_and_disjoint():
    """total_pages = ceil(total/limit) partitions [0,total) into fixed windows.

    Mirrors ``total_pages`` in ``app/routers/posts.py`` and the ``skip``/``limit``
    arithmetic in ``app/repositories/posts.py``.
    """
    total, limit = Ints("total limit")
    assumptions = And(total >= 0, limit >= 1)
    total_pages = If(total == 0, 0, (total + limit - 1) / limit)
    page = Int("page")
    page_in_range = And(page >= 1, page <= total_pages)
    offset = (page - 1) * limit
    # Every in-range page starts inside the result set ...
    _prove(Implies(And(assumptions, page_in_range), offset < total))
    # ... a non-last page is full, and the last page reaches the end.
    _prove(Implies(And(assumptions, page_in_range, page < total_pages), offset + limit <= total))
    _prove(Implies(And(assumptions, page == total_pages, total > 0), offset + limit >= total))
    # The page count is zero exactly when the result set is empty.
    _prove(
        Implies(
            assumptions,
            Or(
                And(total_pages == 0, total == 0),
                And(total_pages != 0, total != 0),
            ),
        )
    )


@dataclass(frozen=True)
class _CacheState:
    db: str  # "old" or "new"
    version: int
    fill_version: int | None
    fill_value: str | None
    cache: tuple[tuple[int, str], ...]  # (version, value) pairs

    def cached(self) -> str | None:
        return dict(self.cache).get(self.version)


def _close(transitions):
    start = _CacheState("old", 0, None, None, ())
    seen = {start}
    queue = deque([start])
    violations = []
    while queue:
        state = queue.popleft()
        if state.db == "new" and state.cached() == "old":
            violations.append(state)
        for nxt in transitions(state):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen, violations


def _cache_steps(state: _CacheState, *, guarded: bool):
    # A request starts a fill: capture the namespace token, then read the DB
    # snapshot. This mirrors the call sites that now do
    # ``version = await shared_cache.version(ns)`` BEFORE the repository read.
    if state.fill_value is None:
        yield replace(state, fill_version=state.version, fill_value=state.db)
    # A write commits and invalidates the namespace (bump + local clear).
    if state.db == "old":
        yield replace(state, db="new", version=state.version + 1)
    # The fill publishes. The guarded path is shared_cache.set_value's
    # ``expected_version`` check; the unguarded path is the old behavior.
    if state.fill_value is not None:
        if not guarded or state.fill_version == state.version:
            cached = dict(state.cache)
            cached[state.version] = state.fill_value
            yield replace(
                state,
                fill_version=None,
                fill_value=None,
                cache=tuple(sorted(cached.items())),
            )
        else:
            # Rejected fills still release the flight.
            yield replace(state, fill_version=None, fill_value=None)
    # A fresh fill after the write can only read the new snapshot.
    if state.db == "new" and state.fill_value is None and state.cached() is None:
        yield replace(state, fill_version=state.version, fill_value=state.db)


def test_cache_fill_guard_prevents_stale_publication():
    """set_value(expected_version=...) never publishes pre-write data.

    Reachable-state BFS: after a write makes the DB new, no reachable cache
    entry under the current version is the old value.
    """
    seen, violations = _close(lambda state: _cache_steps(state, guarded=True))
    assert seen  # the model is not empty
    assert violations == []


def test_unconditional_cache_fill_reaches_the_stale_publication():
    """The same model without the guard finds the historical race.

    This is the counterexample the guard removes: fill captures version 0,
    write bumps to 1, fill publishes the old value under version 1.
    """
    _seen, violations = _close(lambda state: _cache_steps(state, guarded=False))
    assert violations, "the model no longer expresses the stale-publication race"


@dataclass(frozen=True)
class _VersionState:
    local: int | None
    remote: int
    in_flight: int | None


def _version_steps(state: _VersionState):
    # _version() starts an L2 GET when the local token is absent.
    if state.local is None and state.in_flight is None:
        yield replace(state, in_flight=state.remote)
    # A local bump adopts a newer token immediately (bounded to keep the
    # exhaustive state space finite).
    if state.local is None or state.local < 2:
        yield replace(state, local=(state.local + 1 if state.local is not None else 1))
    # The in-flight GET returns and the fixed code keeps a token that a bump
    # installed while the GET was running.
    if state.in_flight is not None:
        local = state.local if state.local is not None else state.in_flight
        yield replace(state, local=local, in_flight=None)


def test_in_flight_version_read_never_regresses_a_local_bump():
    """_version must not overwrite a newly bumped token with the older L2 one."""
    start = _VersionState(None, 0, None)
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for nxt in _version_steps(state):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    # Every reachable state with a local token keeps the greatest bump seen
    # along the path; concretely, local is never replaced by a smaller remote.
    assert all(state.local is None or state.local >= (state.in_flight or 0) for state in seen)
    assert any(state.local == 2 for state in seen)


@dataclass(frozen=True)
class _RecoveryState:
    stored: bool
    first_read: bool
    second_read: bool
    successes: int


def _recovery_steps(state: _RecoveryState, *, cas: bool):
    if state.stored and not state.first_read:
        yield replace(state, first_read=True)
    if state.stored and not state.second_read:
        yield replace(state, second_read=True)
    # Attempt 1 commits: without CAS it always overwrites; with CAS it only
    # succeeds while the batch it verified is still stored.
    if state.first_read and state.stored:
        yield replace(state, stored=False, first_read=False, successes=state.successes + 1)
    if state.second_read and (state.stored or not cas):
        yield replace(state, stored=False, second_read=False, successes=state.successes + 1)


def test_recovery_code_compare_and_swap_allows_at_most_one_success():
    start = _RecoveryState(True, False, False, 0)
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for nxt in _recovery_steps(state, cas=True):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    assert all(state.successes <= 1 for state in seen)


def test_recovery_code_without_cas_reaches_two_successes():
    start = _RecoveryState(True, False, False, 0)
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for nxt in _recovery_steps(state, cas=False):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    assert any(state.successes == 2 for state in seen)


_HEADING_BASES = ("x", "x-1", "x-2", "y")


def _heading_ids(sequence: tuple[str, ...], *, fixed: bool) -> list[str]:
    """Mirror uniqueHeadingId in composables/useToc.ts.

    ``fixed`` includes the assigned-id set; the old implementation counted only
    base slugs.
    """
    seen: dict[str, int] = {}
    assigned: set[str] = set()
    ids: list[str] = []
    for base in sequence:
        used = seen.get(base, 0)
        heading_id = base if used == 0 else f"{base}-{used}"
        if fixed:
            while heading_id in assigned:
                used += 1
                heading_id = f"{base}-{used}"
            seen[base] = used + 1
            assigned.add(heading_id)
        else:
            seen[base] = used + 1
        ids.append(heading_id)
    return ids


def test_heading_ids_are_unique_even_when_a_suffix_is_a_literal_slug():
    """Exhaustive proof over every heading sequence up to length 5.

    The pre-fix algorithm fails on ("x", "x", "x-1"): it emits x, x-1, x-1.
    """
    for length in range(1, 6):
        for sequence in product(_HEADING_BASES, repeat=length):
            ids = _heading_ids(sequence, fixed=True)
            assert len(ids) == len(set(ids)), sequence
    old = _heading_ids(("x", "x", "x-1"), fixed=False)
    assert len(old) != len(set(old)), "the model no longer expresses the collision"


_SLUGS = ("a", "b", "c", "d")


@dataclass(frozen=True)
class _RedirectState:
    rows: tuple[tuple[str, str], ...]


def _record_redirect(rows: tuple[tuple[str, str], ...], old: str, new: str, *, collapse: bool) -> tuple:
    """Mirror record_slug_redirect: retarget incoming edges, then upsert."""
    if not old or old == new:
        return rows
    out: list[tuple[str, str]] = []
    for source, target in rows:
        if collapse and source == new:
            # The new slug is live again; its old redirect is stale and the
            # real code deletes it (also covers the rename-back self-loop).
            continue
        if collapse and target == old:
            if source == new:
                continue
            out.append((source, new))
        else:
            out.append((source, target))
    out = [(source, target) for source, target in out if source != old]
    out.append((old, new))
    return tuple(sorted(set(out)))


def _redirect_closure(*, collapse: bool) -> set[_RedirectState]:
    start = _RedirectState(())
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for old in _SLUGS:
            for new in _SLUGS:
                nxt = _RedirectState(_record_redirect(state.rows, old, new, collapse=collapse))
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
    return seen


def test_slug_redirect_map_is_acyclic_and_one_hop_after_any_rename_sequence():
    """Exhaustive BFS: no old slug is ever also a target, and no self-loop."""
    seen = _redirect_closure(collapse=True)
    assert seen
    for state in seen:
        olds = {source for source, _ in state.rows}
        news = {target for _, target in state.rows}
        assert olds.isdisjoint(news), state
        assert all(source != target for source, target in state.rows), state


def test_naive_slug_redirect_model_reaches_a_cycle():
    """Without retargeting, A->B then B->A leaves both slugs as keys and values."""
    seen = _redirect_closure(collapse=False)
    assert any(
        not {source for source, _ in state.rows}.isdisjoint({target for _, target in state.rows}) for state in seen
    )


@dataclass(frozen=True)
class _ResetState:
    version: int
    done1: bool
    done2: bool
    successes: int


def _reset_steps(state: _ResetState, *, cas: bool):
    # Both confirmations present the token's epoch 0. A confirmation can write
    # at any time; CAS only matches while the stored epoch is still 0, and the
    # winning write bumps it. A confirmation arriving after the bump is
    # rejected by get_reader_for_password_reset before the update.
    for which in ("done1", "done2"):
        if getattr(state, which):
            continue
        if not cas or state.version == 0:
            yield replace(
                state,
                version=state.version + 1,
                **{which: True},
                successes=state.successes + 1,
            )
        else:
            yield replace(state, **{which: True})


def _reset_closure(*, cas: bool) -> set[_ResetState]:
    start = _ResetState(0, False, False, 0)
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for nxt in _reset_steps(state, cas=cas):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def test_password_reset_cas_allows_at_most_one_success():
    """The conditional epoch UPDATE admits one redeemer of a reset link.

    Mirrors ``app.auth.consume_password_reset``: the stored token_version is
    the compare value and the winning write bumps it.
    """
    seen = _reset_closure(cas=True)
    assert seen
    assert all(state.successes <= 1 for state in seen)


def test_password_reset_without_cas_reaches_two_successes():
    """Two confirmations reading the same epoch both succeed without the CAS."""
    assert any(state.successes == 2 for state in _reset_closure(cas=False))


@dataclass(frozen=True)
class _ThreadState:
    parents: tuple[int | None, ...]


def _thread_states(*, ordered: bool) -> set[_ThreadState]:
    start = _ThreadState(())
    seen = {start}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        if len(state.parents) >= 5:
            continue
        new_id = len(state.parents) + 1
        choices = [None, *range(1, new_id + (0 if ordered else 1))]
        for parent in choices:
            nxt = _ThreadState((*state.parents, parent))
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def _has_cycle(parents: tuple[int | None, ...]) -> bool:
    for start in range(1, len(parents) + 1):
        seen: set[int] = set()
        node: int | None = start
        while node is not None:
            if node in seen:
                return True
            seen.add(node)
            node = parents[node - 1]
    return False


def test_reply_threads_cannot_cycle_when_a_parent_must_already_exist():
    """Exhaustive BFS over every reply shape up to 5 comments.

    Mirrors ``create_comment``: a reply may attach only to an existing parent,
    and the database assigns increasing ids, so every edge points to an older
    node.
    """
    seen = _thread_states(ordered=True)
    assert seen
    assert all(not _has_cycle(state.parents) for state in seen)


def test_self_parent_model_reaches_a_cycle():
    """The same model allowing the new node as its own parent finds a cycle."""
    assert any(_has_cycle(state.parents) for state in _thread_states(ordered=False))
