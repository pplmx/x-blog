"""Comment quote excerpt contract tests."""

from uuid import uuid4


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _create_post(client, auth_headers, *, published=True):
    slug = f"quote-{uuid4().hex[:10]}"
    resp = await client.post(
        "/api/posts",
        json={"title": "Quoted post", "slug": slug, "content": "body", "published": published},
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _comment(client, post_id, payload, headers=None):
    return await client.post(f"/api/comments/post/{post_id}", json=payload, headers=headers)


async def test_comment_quote_is_trimmed_bounded_and_public(client, auth_headers):
    post = await _create_post(client, auth_headers)
    raw_quote = "  quoted <script>alert(1)</script>  "
    created = await _comment(
        client,
        post["id"],
        {
            "nickname": "Guest",
            "email": "quote@example.com",
            "content": "my reply",
            "quote": raw_quote,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["quote"] == raw_quote.strip()
    assert body["quote"] == "quoted <script>alert(1)</script>"

    # Quote is bounded to match the VARCHAR column.
    too_long = await _comment(
        client,
        post["id"],
        {
            "nickname": "Guest",
            "email": "quote@example.com",
            "content": "long quote",
            "quote": "x" * 301,
        },
    )
    assert too_long.status_code == 422

    # Whitespace-only quotes normalize to None rather than a blank quote block.
    blank = await _comment(
        client,
        post["id"],
        {
            "nickname": "Guest",
            "email": "quote@example.com",
            "content": "blank quote",
            "quote": "   ",
        },
    )
    assert blank.status_code == 201
    assert blank.json()["quote"] is None


async def test_reply_with_quote_keeps_moderation_and_parent_rules(client, auth_headers):
    post = await _create_post(client, auth_headers)

    async def comment(payload):
        resp = await _comment(
            client,
            post["id"],
            {"nickname": "Guest", "email": "reply-quote@example.com", **payload},
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    parent = await comment({"content": "original discussion point"})
    # Replying to a pending parent is still rejected, quote or not.
    blocked = await _comment(
        client,
        post["id"],
        {
            "nickname": "Guest",
            "email": "reply-quote@example.com",
            "content": "too early",
            "parent_id": parent["id"],
            "quote": parent["content"],
        },
    )
    assert blocked.status_code == 400

    approved_parent = await client.patch(
        f"/api/comments/{parent['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved_parent.status_code == 200
    reply = await comment(
        {
            "content": "quoted answer",
            "parent_id": parent["id"],
            "quote": parent["content"],
        }
    )
    assert reply["is_approved"] is False
    assert reply["parent_id"] == parent["id"]
    assert reply["quote"] == "original discussion point"

    # Pending replies stay out of the public list until approved.
    before = (await client.get(f"/api/comments/post/{post['id']}")).json()
    assert all(item["id"] != reply["id"] for item in before["items"])
    approved_reply = await client.patch(
        f"/api/comments/{reply['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved_reply.status_code == 200
    after = (await client.get(f"/api/comments/post/{post['id']}")).json()
    visible = next(item for item in after["items"] if item["id"] == reply["id"])
    assert visible["quote"] == "original discussion point"


async def test_quote_is_included_in_reader_export(client, db_session):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    post = await create_post(
        db_session,
        PostCreate(title="Export quote", slug=f"export-quote-{uuid4().hex[:8]}", content="x", published=True),
    )
    reg = await client.post(
        "/api/reader/register",
        json={"email": "quote-export@example.com", "password": "readerpass123"},
    )
    token = reg.json()["access_token"]
    created = await _comment(
        client,
        post.id,
        {"nickname": "x", "email": "", "content": "exported quote", "quote": "a quoted line"},
        headers=_auth(token),
    )
    assert created.status_code == 201, created.text
    exported = await client.get("/api/reader/me/export", headers=_auth(token))
    assert exported.status_code == 200
    assert exported.json()["comments"][0]["quote"] == "a quoted line"
