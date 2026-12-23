"""Property tests for invariants that earlier bug fixes established.

Each property generalizes a class of past defects instead of pinning one
example: public visibility never leaks, pagination is a partition, an exact
CJK two-character term equals substring containment, LIKE metacharacters are
literal, feed HTML is inert, and a trusted-proxy client key is canonical.
"""

from __future__ import annotations

import csv
import io
import ipaddress
import uuid
from datetime import timedelta
from html.parser import HTMLParser
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import delete, select
from starlette.requests import Request

from app import auth, models
from app.infra import rate_limit
from app.infra.limiter import _xff_client, client_rate_key
from app.repositories._base import utc_now_naive
from app.repositories.bookmarks import add_reader_post_like
from app.repositories.comments import (
    approve_comment,
    claim_comment_notification,
    create_comment,
    flag_comment,
    like_comment,
)
from app.repositories.posts import get_posts, record_slug_redirect, resolve_slug_redirect
from app.repositories.reading_history import import_reader_history
from app.repositories.search import search_posts
from app.routers.export import _csv_safe
from app.routers.rss import (
    _feed_content_html,
    generate_comments_atom_feed,
    generate_comments_rss_feed,
    generate_rss_feed,
)
from app.schemas import CommentCreate, PostCreate
from app.services.posts import create_post, delete_post

CJK = "评论缓存系统设计索引数据库并发性能"
PROP = settings(
    max_examples=12,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


def _slug() -> str:
    return f"prop-{uuid.uuid4().hex[:16]}"


async def _make_post(db, content: str, *, published: bool, publish_at=None) -> models.Post:
    post = await create_post(
        db,
        PostCreate(title="性质标题", slug=_slug(), content=content, published=False),
    )
    post.published = published
    post.publish_at = publish_at
    await db.commit()
    return post


def _text(post: models.Post) -> str:
    return " ".join((post.title or "", post.excerpt or "", post.content or ""))


async def _drop(db, posts: list[models.Post]) -> None:
    for post in posts:
        await delete_post(db, post.id)


async def _ready(db) -> None:
    if await db.get(models.SearchIndexState, 1) is None:
        db.add(models.SearchIndexState(id=1, ready=True))
        await db.commit()


@PROP
@given(
    docs=st.lists(
        st.tuples(st.text(alphabet=CJK, min_size=1, max_size=18), st.booleans(), st.booleans()),
        min_size=1,
        max_size=4,
    ),
    term=st.text(alphabet=CJK, min_size=2, max_size=2),
)
async def test_exact_two_character_cjk_search_equals_substring(db_session, docs, term):
    """The ready bigram sidecar must equal ``term in title/excerpt/content``.

    This is the exactness premise the router relies on; a bug in bigram
    extraction or the public predicate would surface as a false positive or a
    missing row here, not just in a hand-picked example.
    """
    await _ready(db_session)
    now = utc_now_naive()
    posts: list[models.Post] = []
    try:
        for content, published, future in docs:
            posts.append(
                await _make_post(
                    db_session,
                    content,
                    published=published,
                    publish_at=now + timedelta(days=1) if future else now - timedelta(days=1),
                )
            )
        expected = {post.id for post in posts if post.published and post.publish_at <= now and term in _text(post)}
        found, total = await search_posts(db_session, term, limit=100)
        assert {post.id for post in found} == expected
        assert total == len(expected)
    finally:
        await _drop(db_session, posts)


@PROP
@given(
    docs=st.lists(
        st.tuples(st.text(alphabet=CJK, min_size=1, max_size=20), st.booleans()),
        min_size=1,
        max_size=4,
    ),
    first=st.text(alphabet=CJK, min_size=2, max_size=2),
    second=st.text(alphabet=CJK, min_size=2, max_size=2),
)
async def test_exact_multi_term_search_is_the_intersection(db_session, docs, first, second):
    """``a b`` is exactly the intersection of the two exact single-term sets."""
    await _ready(db_session)
    now = utc_now_naive()
    posts: list[models.Post] = []
    try:
        for content, published in docs:
            posts.append(await _make_post(db_session, content, published=published, publish_at=now - timedelta(days=1)))
        visible = {post.id: _text(post) for post in posts if post.published}
        expected = {pid for pid, text in visible.items() if first in text and second in text}
        found, total = await search_posts(db_session, f"{first} {second}", limit=100)
        assert {post.id for post in found} == expected
        assert total == len(expected)
    finally:
        await _drop(db_session, posts)


@PROP
@given(
    flags=st.lists(st.booleans(), min_size=1, max_size=6),
    limit=st.integers(min_value=1, max_value=4),
)
async def test_pagination_is_a_stable_partition(db_session, flags, limit):
    """Concatenating every page reproduces the full ordered list once."""
    posts: list[models.Post] = []
    try:
        now = utc_now_naive()
        for index, published in enumerate(flags):
            posts.append(
                await _make_post(
                    db_session,
                    f"分页正文 {index}",
                    published=published,
                    publish_at=now - timedelta(minutes=index),
                )
            )
        everything, total = await get_posts(db_session, skip=0, limit=100)
        ordered = [post.id for post in everything]
        pages: list[int] = []
        total_pages = (total + limit - 1) // limit
        for current in range(1, total_pages + 1):
            items, page_total = await get_posts(db_session, skip=(current - 1) * limit, limit=limit)
            assert page_total == total
            pages.extend(post.id for post in items)
        assert pages == ordered

        # A page past the end is empty, never a repeat of the last page.
        beyond, _ = await get_posts(db_session, skip=total_pages * limit, limit=limit)
        assert beyond == []
    finally:
        await _drop(db_session, posts)


@PROP
@given(
    body=st.text(alphabet="%_\\ab", min_size=1, max_size=12),
    other=st.text(alphabet="%_\\ab", min_size=1, max_size=12),
    query=st.text(alphabet="%_\\ab", min_size=1, max_size=4),
)
async def test_like_metacharacters_match_literally(db_session, body, other, query):
    """``%``/``_``/``\\`` are data, not wildcards (the issue #20 class)."""
    first = await _make_post(db_session, body, published=True, publish_at=utc_now_naive() - timedelta(days=1))
    second = await _make_post(db_session, other, published=True, publish_at=utc_now_naive() - timedelta(days=1))
    try:
        found, total = await search_posts(db_session, query, limit=100)
        expected = {post.id for post in (first, second) if query in post.content}
        assert {post.id for post in found} == expected
        assert total == len(expected)
    finally:
        await _drop(db_session, [first, second])


class _Attrs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attrs: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        for name, value in attrs:
            self.attrs.append((tag, name, value or ""))

    handle_startendtag = handle_starttag


@given(
    payload=st.text(
        alphabet="<script>alert(1) & \"' onerror=javascript:data:vbscript:\n\t&#9;&#x6a;&colon;&Tab;&NewLine;",
        max_size=200,
    )
)
def test_feed_html_never_carries_active_content(payload):
    """Full-content feeds keep only inert tags/attributes (XSS regression class)."""
    rendered = _feed_content_html(payload)
    assert "<script" not in rendered.lower()
    parser = _Attrs()
    parser.feed(rendered)
    for tag, name, value in parser.attrs:
        assert tag.lower() != "script"
        assert not name.lower().startswith("on")
        if name.lower() in {"href", "src"}:
            assert not value.lower().startswith(("javascript:", "data:", "vbscript:"))


@pytest.mark.parametrize(
    "payload",
    [
        "<script><img src=x onerror=alert(1)></script>",
        "<style><img src=x onerror=alert(1)></style>",
        "<SCRIPT><IMG SRC=x ONERROR=alert(1)></SCRIPT >",
    ],
)
def test_feed_html_escapes_dropped_tag_cdata(payload):
    """Script/style CDATA bodies are text, never spliced back as live markup."""
    rendered = _feed_content_html(payload)
    assert "<script" not in rendered.lower()
    assert "<style" not in rendered.lower()
    assert "<img" not in rendered.lower()
    parser = _Attrs()
    parser.feed(rendered)
    assert not any(tag.lower() == "img" and name.lower().startswith("on") for tag, name, _value in parser.attrs)


def _request(peer: str, xff: str | None) -> Request:
    headers = [] if xff is None else [(b"x-forwarded-for", xff.encode())]
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(
    peer=st.sampled_from(["10.0.0.5", "127.0.0.1", "not-an-ip"]),
    xff=st.none() | st.text(alphabet="0123456789abcdef:.%,[] ", min_size=0, max_size=60),
    trusted=st.sampled_from(["", "*", "10.0.0.0/8", "127.0.0.1"]),
)
def test_client_rate_key_is_bounded_and_never_trusts_forged_xff(monkeypatch, peer, xff, trusted):
    """A key is the peer or a canonical IP literal — never a raw header."""
    monkeypatch.setenv("TRUSTED_PROXIES", trusted)
    key = client_rate_key(_request(peer, xff))
    assert key
    assert len(key) <= 45 or key == "not-an-ip"
    if key != peer and key != "unknown":
        # The only alternative to the peer is a canonicalized IP literal.
        assert str(ipaddress.ip_address(key)) == key
    if xff and not trusted:
        assert key == peer
    if xff:
        parsed = _xff_client(xff)
        if parsed is not None and trusted and peer != "not-an-ip":
            assert key == parsed


async def test_recovery_code_cas_is_at_most_once(db_session):
    """Two logins that verified the same code cannot both consume it."""
    from app import auth

    user = auth.User(username=f"cas-{uuid.uuid4().hex[:8]}", password=auth.get_password_hash("x"), is_superuser=True)
    display, hashes = auth.generate_recovery_codes()
    user.two_factor_secret = "JBSWY3DPEHPK3PXP"
    user.two_factor_recovery_hashes = hashes
    db_session.add(user)
    await db_session.commit()
    user_id = user.id

    valid, remaining = auth.verify_second_factor(user.two_factor_secret, hashes, display[0])
    assert valid and remaining is not None
    assert await auth.consume_recovery_code(db_session, auth.User, user_id, hashes, remaining) is True
    # The second writer verified the same old batch before the first CAS ran.
    assert await auth.consume_recovery_code(db_session, auth.User, user_id, hashes, remaining) is False

    await db_session.execute(delete(auth.User).where(auth.User.id == user_id))
    await db_session.commit()


@PROP
@given(attempts=st.integers(min_value=1, max_value=6))
async def test_password_reset_cas_admits_at_most_one_winner(db_session, attempts):
    """Concurrent confirmations of one reset link produce exactly one success."""
    reader = auth.ReaderAccount(email=f"reset-cas-{uuid.uuid4().hex[:12]}@example.com", password="x")
    db_session.add(reader)
    await db_session.commit()
    expected = reader.token_version or 0
    new_hash = auth.get_password_hash("newpass456")

    results = [await auth.consume_password_reset(db_session, reader.id, expected, new_hash) for _ in range(attempts)]
    await db_session.commit()
    assert sum(results) == 1


@PROP
@given(attempts=st.integers(min_value=1, max_value=5))
async def test_comment_notification_claim_admits_at_most_one_fanout(db_session, attempts):
    """A comment's approval fan-out stamp is claimed exactly once."""
    post = await _make_post(
        db_session,
        "通知正文",
        published=True,
        publish_at=utc_now_naive() - timedelta(days=1),
    )
    comment = await create_comment(
        db_session,
        post.id,
        CommentCreate(nickname="n", email="n@example.com", content="通知正文"),
        "127.0.0.1",
    )
    now = utc_now_naive()
    # A pending comment has no public notification to send.
    assert await claim_comment_notification(db_session, comment.id, now) is False
    comment.is_approved = True
    await db_session.commit()
    results = [await claim_comment_notification(db_session, comment.id, now) for _ in range(attempts)]
    await db_session.commit()
    assert sum(results) == 1


@PROP
@given(sources=st.lists(st.sampled_from(["a", "b", "c", "d"]), min_size=1, max_size=8))
async def test_comment_flag_idempotency_is_per_source(db_session, sources):
    """Repeated flags from one source are no-ops; distinct sources count once."""
    post = await _make_post(db_session, "举报正文", published=True, publish_at=utc_now_naive() - timedelta(days=1))
    comment = await create_comment(
        db_session,
        post.id,
        CommentCreate(nickname="n", email="n@example.com", content="举报正文"),
        "127.0.0.1",
    )
    seen: set[str] = set()
    for source in sources:
        created, total = await flag_comment(db_session, comment.id, source)
        assert created is (source not in seen)
        seen.add(source)
        assert total == len(seen)


@PROP
@given(sources=st.lists(st.sampled_from(["a", "b", "c", "d"]), min_size=1, max_size=8))
async def test_comment_like_idempotency_is_per_source(db_session, sources):
    """The comment like counter counts distinct sources, never clicks."""
    post = await _make_post(db_session, "点赞正文", published=True, publish_at=utc_now_naive() - timedelta(days=1))
    comment = await create_comment(
        db_session,
        post.id,
        CommentCreate(nickname="n", email="n@example.com", content="点赞正文"),
        "127.0.0.1",
    )
    seen: set[str] = set()
    for source in sources:
        created, updated = await like_comment(db_session, comment.id, source)
        assert created is (source not in seen)
        seen.add(source)
        assert updated is not None
        assert updated.likes == len(seen)


@PROP
@given(attempts=st.integers(min_value=1, max_value=5))
async def test_reader_post_like_idempotency_bumps_the_counter_once(db_session, attempts):
    """A repeated reader like is a no-op; the public badge moves exactly once."""
    reader = auth.ReaderAccount(email=f"like-{uuid.uuid4().hex[:12]}@example.com", password="x")
    db_session.add(reader)
    await db_session.commit()
    post = await _make_post(db_session, "点赞文章", published=True, publish_at=utc_now_naive() - timedelta(days=1))

    created = [await add_reader_post_like(db_session, reader.id, post.id) for _ in range(attempts)]
    await db_session.refresh(post)
    assert sum(flag for _like, flag in created) == 1
    assert (post.likes or 0) == 1


@PROP
@given(same_post=st.booleans(), parent_approved=st.booleans())
async def test_reply_requires_an_approved_parent_on_the_same_post(db_session, same_post, parent_approved):
    """A reply cannot attach to a pending parent or a parent on another post."""
    post_a = await _make_post(db_session, "树 A", published=True, publish_at=utc_now_naive() - timedelta(days=1))
    post_b = await _make_post(db_session, "树 B", published=True, publish_at=utc_now_naive() - timedelta(days=1))
    parent = await create_comment(
        db_session,
        post_a.id if same_post else post_b.id,
        CommentCreate(nickname="p", email="p@example.com", content="parent"),
        "127.0.0.1",
    )
    if parent_approved:
        assert await approve_comment(db_session, parent.id, approved=True) is not None

    try:
        reply = await create_comment(
            db_session,
            post_a.id,
            CommentCreate(nickname="r", email="r@example.com", content="reply", parent_id=parent.id),
            "127.0.0.1",
        )
    except ValueError:
        assert not same_post or not parent_approved
    else:
        assert reply.parent_id == parent.id
        assert same_post and parent_approved


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], deadline=None)
@given(amount=st.integers(min_value=1, max_value=20), calls=st.integers(min_value=1, max_value=60))
def test_local_rate_window_allows_at_most_amount(monkeypatch, amount, calls):
    """A fixed window admits at most ``amount`` requests for one key."""
    rate_limit._LOCAL.clear()
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: 1_000.0)
    key = f"prop-{uuid.uuid4().hex}"
    allowed = sum(rate_limit._local_hit("prop", key, amount, 60)[0] for _ in range(calls))
    assert allowed == min(calls, amount)
    rate_limit._LOCAL.clear()


@given(value=st.text(max_size=80))
def test_csv_formula_prefixes_are_neutralized(value):
    """A spreadsheet formula prefix is prefixed with a quote and survives CSV."""
    safe = _csv_safe(value)
    prefix = value.startswith(("=", "+", "-", "@", "\t", "\r"))
    assert safe == (f"'{value}" if prefix else value)
    buffer = io.StringIO()
    csv.writer(buffer).writerow([safe])
    assert next(csv.reader(io.StringIO(buffer.getvalue())))[0] == safe


@PROP
@given(
    flags=st.lists(st.booleans(), min_size=1, max_size=6),
    limit=st.integers(min_value=1, max_value=4),
)
async def test_pagination_is_stable_when_timestamps_tie(db_session, flags, limit):
    """Equal publish instants must not let the query plan reorder pages.

    The old bug repeated/skipped rows when two posts shared a timestamp; the
    ``id`` tiebreak in every order-by makes the concatenation a partition.
    """
    posts: list[models.Post] = []
    try:
        tied = utc_now_naive() - timedelta(days=1)
        for index, published in enumerate(flags):
            posts.append(await _make_post(db_session, f"并列分页 {index}", published=published, publish_at=tied))
        everything, total = await get_posts(db_session, skip=0, limit=100)
        ordered = [post.id for post in everything]
        pages: list[int] = []
        total_pages = (total + limit - 1) // limit
        for current in range(1, total_pages + 1):
            items, page_total = await get_posts(db_session, skip=(current - 1) * limit, limit=limit)
            assert page_total == total
            pages.extend(post.id for post in items)
        assert pages == ordered
        assert len(pages) == len(set(pages))
    finally:
        await _drop(db_session, posts)


@PROP
@given(
    renames=st.lists(
        st.tuples(
            st.sampled_from(["a", "b", "c", "d"]),
            st.sampled_from(["a", "b", "c", "d"]),
        ),
        min_size=0,
        max_size=12,
    )
)
async def test_slug_redirect_map_stays_acyclic_and_one_hop(db_session, renames):
    """After any rename sequence, every old slug resolves in one hop.

    The persisted map must never contain self-loops or chains: if ``x`` is a
    key and also a value, a browser could loop. ``record_slug_redirect``
    retargets incoming Edges and drops rename-back self-loops; this property
    exercises that algorithm over arbitrary sequences.
    """
    for old, new in renames:
        await record_slug_redirect(db_session, "post", old, new)
    rows = list(
        (await db_session.execute(select(models.SlugRedirect).where(models.SlugRedirect.kind == "post"))).scalars()
    )
    olds = {row.old_slug for row in rows}
    news = {row.new_slug for row in rows}
    assert olds.isdisjoint(news)
    for row in rows:
        assert row.old_slug != row.new_slug
        assert await resolve_slug_redirect(db_session, "post", row.old_slug) == row.new_slug


@PROP
@given(
    specs=st.lists(
        st.tuples(st.integers(min_value=0, max_value=3), st.integers(min_value=1, max_value=5_000)),
        max_size=8,
    )
)
async def test_history_import_is_idempotent_and_monotonic(db_session, specs):
    """Device-trail import folds duplicates, never moves a read backwards, and
    never leaks a non-public post. Replaying with older instants changes nothing."""
    reader = auth.ReaderAccount(email=f"prop-{uuid.uuid4().hex[:12]}@example.com", password="x")
    db_session.add(reader)
    await db_session.commit()

    now = utc_now_naive()
    public = [
        await _make_post(db_session, f"历史正文 {index}", published=True, publish_at=now - timedelta(days=1))
        for index in range(2)
    ]
    draft = await _make_post(db_session, "历史草稿", published=False)
    slugs = [post.slug for post in public] + [draft.slug, "missing-post"]
    items = [(slugs[index], now - timedelta(minutes=minutes)) for index, minutes in specs]

    await import_reader_history(db_session, reader.id, items)
    rows = list(
        (
            await db_session.execute(
                select(models.ReadingHistory, models.Post)
                .join(models.Post, models.ReadingHistory.post_id == models.Post.id)
                .where(models.ReadingHistory.reader_id == reader.id)
            )
        ).all()
    )
    by_slug = {post.slug: history.viewed_at for history, post in rows}
    expected_slugs = {slug for slug, _ in items if slug in {p.slug for p in public}}
    assert set(by_slug) == expected_slugs
    for slug in expected_slugs:
        instants = [instant for candidate, instant in items if candidate == slug]
        assert by_slug[slug] == max(instants)

    snapshot = dict(by_slug)
    await import_reader_history(db_session, reader.id, items)
    replay = {
        post.slug: history.viewed_at
        for history, post in (
            await db_session.execute(
                select(models.ReadingHistory, models.Post)
                .join(models.Post, models.ReadingHistory.post_id == models.Post.id)
                .where(models.ReadingHistory.reader_id == reader.id)
            )
        ).all()
    }
    assert replay == snapshot

    older = [(slug, now - timedelta(days=30)) for slug in expected_slugs]
    await import_reader_history(db_session, reader.id, older)
    after_older = {
        post.slug: history.viewed_at
        for history, post in (
            await db_session.execute(
                select(models.ReadingHistory, models.Post)
                .join(models.Post, models.ReadingHistory.post_id == models.Post.id)
                .where(models.ReadingHistory.reader_id == reader.id)
            )
        ).all()
    }
    for slug, viewed_at in snapshot.items():
        assert after_older[slug] >= viewed_at


def _feed_documents(title: str, content: str):
    """The three feed generators over one title/content pair."""
    now = utc_now_naive()
    post = SimpleNamespace(
        title=title,
        slug="feed-slug",
        content=content,
        excerpt=content,
        publish_at=now,
        created_at=now,
    )
    comment = SimpleNamespace(
        id=1,
        content=content,
        created_at=now,
        nickname="n",
        reader=None,
        post=SimpleNamespace(title=title, slug="feed-slug"),
    )
    return (
        generate_rss_feed([post], "https://example.com", title, content, full_content=True),
        generate_comments_rss_feed(
            [comment], "https://example.com", title, content, "https://example.com/comments.xml"
        ),
        generate_comments_atom_feed(
            [comment], "https://example.com", title, content, "https://example.com/comments.xml"
        ),
    )


@given(
    title=st.text(alphabet="ab<>]&;\x00\x01\x0b\x0c\x1f\ufffe\uffff", max_size=40),
    content=st.text(alphabet="ab<>]&;\x00\x01\x0b\x0c\x1f\ufffe\uffff", max_size=200),
)
def test_generated_feeds_are_well_formed_xml(title, content):
    """RSS/Atom must stay parseable for any accepted title/content bytes.

    XML 1.0 rejects most C0 controls and U+FFFE/U+FFFF; the old CDATA/escape
    path copied them through and one such post broke the whole feed.
    """
    for feed in _feed_documents(title, content):
        ElementTree.fromstring(feed)


def test_every_xml_forbidden_character_is_filtered():
    """Exhaustive over XML 1.0's forbidden character classes (no sampling)."""
    codes = [
        *range(0x00, 0x09),
        0x0B,
        0x0C,
        *range(0x0E, 0x20),
        0xD800,
        0xDFFF,
        0xFFFE,
        0xFFFF,
    ]
    for code in codes:
        char = chr(code)
        for feed in _feed_documents(f"title{char}", f"content{char}"):
            ElementTree.fromstring(feed)
