"""Comment spam blocklist: admin CRUD, validation, matching, and moderation hold."""

import pytest
from sqlalchemy import select

from app import auth, models
from app.schemas import PostCreate
from app.services.posts import create_post

RULES_URL = "/api/admin/comment-block-rules"
SETTING_URL = "/api/admin/settings/auto_approve_reader_comments"


async def _post(db_session, slug="blocklist-post", published=True):
    return await create_post(
        db_session,
        PostCreate(title="Blocklist Post", slug=slug, content="# Hi", published=published),
    )


async def _reader_headers(client, email="blocklist-reader@example.com"):
    resp = await client.post(
        "/api/reader/register",
        json={"email": email, "password": "readerpass123", "display_name": "Blocklist Reader"},
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _enable_auto_approve(client, auth_headers):
    resp = await client.put(SETTING_URL, json={"value": "true"}, headers=auth_headers)
    assert resp.status_code == 200, resp.text


async def _add_rule(client, auth_headers, kind, value):
    resp = await client.post(RULES_URL, json={"kind": kind, "value": value}, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _comment(client, post_id, content, *, headers=None, status=201):
    payload = {"nickname": "Guest", "email": "guest@example.com", "content": content}
    resp = await client.post(f"/api/comments/post/{post_id}", json=payload, headers=headers)
    assert resp.status_code == status, resp.text
    return resp.json()


class TestAdminAuthz:
    async def test_anonymous_and_reader_rejected(self, client):
        assert (await client.get(RULES_URL)).status_code == 401
        assert (await client.post(RULES_URL, json={"kind": "keyword", "value": "spam"})).status_code == 401
        assert (await client.delete(f"{RULES_URL}/1")).status_code == 401

        reader_token = auth.create_reader_token({"sub": 1})
        reader_headers = {"Authorization": f"Bearer {reader_token}"}
        assert (await client.get(RULES_URL, headers=reader_headers)).status_code == 401
        assert (
            await client.post(RULES_URL, json={"kind": "keyword", "value": "spam"}, headers=reader_headers)
        ).status_code == 401

    async def test_editor_admin_can_manage_rules(self, client, editor_headers):
        resp = await client.post(RULES_URL, json={"kind": "keyword", "value": "editor-rule"}, headers=editor_headers)
        assert resp.status_code == 201, resp.text
        list_resp = await client.get(RULES_URL, headers=editor_headers)
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1


class TestCrud:
    async def test_list_add_get_delete(self, client, auth_headers):
        empty = await client.get(RULES_URL, headers=auth_headers)
        assert empty.status_code == 200
        assert empty.json() == {"items": [], "total": 0}

        keyword = await _add_rule(client, auth_headers, "keyword", "  BUY   NOW  ")
        assert keyword["kind"] == "keyword"
        assert keyword["value"] == "buy now"
        assert keyword["id"] > 0

        domain = await _add_rule(client, auth_headers, "domain", "Spam.Example.COM")
        assert domain["kind"] == "domain"
        assert domain["value"] == "spam.example.com"

        listed = (await client.get(RULES_URL, headers=auth_headers)).json()
        assert listed["total"] == 2
        assert {(r["kind"], r["value"]) for r in listed["items"]} == {
            ("keyword", "buy now"),
            ("domain", "spam.example.com"),
        }

        got = await client.get(f"{RULES_URL}/{keyword['id']}", headers=auth_headers)
        assert got.status_code == 200
        assert got.json()["value"] == "buy now"
        assert (await client.get(f"{RULES_URL}/999999", headers=auth_headers)).status_code == 404

        deleted = await client.delete(f"{RULES_URL}/{keyword['id']}", headers=auth_headers)
        assert deleted.status_code == 204
        assert (await client.get(f"{RULES_URL}/{keyword['id']}", headers=auth_headers)).status_code == 404
        assert (await client.delete(f"{RULES_URL}/{keyword['id']}", headers=auth_headers)).status_code == 404
        remaining = (await client.get(RULES_URL, headers=auth_headers)).json()
        assert [r["value"] for r in remaining["items"]] == ["spam.example.com"]

    async def test_same_value_allowed_for_different_kinds(self, client, auth_headers):
        await _add_rule(client, auth_headers, "keyword", "spam.example.com")
        await _add_rule(client, auth_headers, "domain", "spam.example.com")
        listed = (await client.get(RULES_URL, headers=auth_headers)).json()
        assert listed["total"] == 2

    async def test_case_insensitive_duplicate_rejected(self, client, auth_headers):
        await _add_rule(client, auth_headers, "keyword", "Buy Now")
        dup_keyword = await client.post(
            RULES_URL, json={"kind": "keyword", "value": "  BUY   NOW  "}, headers=auth_headers
        )
        assert dup_keyword.status_code == 409

        # NFKC + casefold also collapses full-width/homoglyph casing.
        await _add_rule(client, auth_headers, "keyword", "\uff21\uff22\uff23")
        assert (
            await client.post(RULES_URL, json={"kind": "keyword", "value": "abc"}, headers=auth_headers)
        ).status_code == 409

        await _add_rule(client, auth_headers, "domain", "Spam.Example.COM")
        dup_domain = await client.post(
            RULES_URL, json={"kind": "domain", "value": "SPAM.example.com"}, headers=auth_headers
        )
        assert dup_domain.status_code == 409

    async def test_max_rule_count_enforced(self, client, auth_headers, monkeypatch):
        from app.services import comment_blocklist

        monkeypatch.setattr(comment_blocklist, "MAX_RULE_COUNT", 2)
        await _add_rule(client, auth_headers, "keyword", "one")
        await _add_rule(client, auth_headers, "keyword", "two")
        over = await client.post(RULES_URL, json={"kind": "keyword", "value": "three"}, headers=auth_headers)
        assert over.status_code == 422
        assert "limit" in over.json()["error"]["message"].lower()


class TestValidation:
    @pytest.mark.parametrize(
        "body",
        [
            {"kind": "keyword", "value": ""},
            {"kind": "keyword", "value": "   "},
            {"kind": "keyword", "value": "bad\x00rule"},
            {"kind": "keyword", "value": "bad\nrule"},
            {"kind": "keyword", "value": "bad\trule"},
            {"kind": "keyword", "value": "bad\x7frule"},
            {"kind": "keyword", "value": "a" * 101},
            {"kind": "keyword", "value": "a" * 301},
            {"kind": "domain", "value": ""},
            {"kind": "domain", "value": "   "},
            {"kind": "domain", "value": "bad\x00.example.com"},
            {"kind": "domain", "value": "bad\n.example.com"},
            {"kind": "domain", "value": "localhost"},
            {"kind": "domain", "value": "http://spam.example.com"},
            {"kind": "domain", "value": "spam.example.com:8080"},
            {"kind": "domain", "value": "spam.example.com/path"},
            {"kind": "domain", "value": "spam..example.com"},
            {"kind": "domain", "value": "-spam.example.com"},
            {"kind": "domain", "value": "spam-.example.com"},
            {"kind": "domain", "value": "spam example.com"},
            {"kind": "domain", "value": "127.0.0.1"},
            {"kind": "domain", "value": "*.example.com"},
            {"kind": "domain", "value": "bad_label.example.com"},
            {"kind": "domain", "value": ("a" * 63 + ".") * 4 + "com"},
            {"kind": "regex", "value": "spam"},
        ],
    )
    async def test_invalid_rule_422(self, client, auth_headers, body):
        resp = await client.post(RULES_URL, json=body, headers=auth_headers)
        assert resp.status_code == 422, resp.text

    async def test_invalid_rule_not_persisted(self, client, auth_headers):
        await client.post(RULES_URL, json={"kind": "domain", "value": "not a domain"}, headers=auth_headers)
        listed = (await client.get(RULES_URL, headers=auth_headers)).json()
        assert listed == {"items": [], "total": 0}


class TestMatchingAndModerationHold:
    async def test_keyword_holds_verified_reader_even_with_auto_approve(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        await _add_rule(client, auth_headers, "keyword", "  Buy   Now ")
        post = await _post(db_session, slug="keyword-hold")
        reader = await _reader_headers(client, "keyword-hold@example.com")

        held = await _comment(client, post.id, "Please BUY\nNOW from us", headers=reader)
        assert held["is_approved"] is False
        assert not ({"matched_rule", "block_rule", "held_by_blocklist", "blocked"} & set(held))
        assert (await client.get(f"/api/comments/post/{post.id}")).json()["items"] == []

        clean = await _comment(client, post.id, "a clean comment", headers=reader)
        assert clean["is_approved"] is True

        queue = await client.get(
            "/api/admin/comments",
            params={"is_approved": False, "post_id": post.id},
            headers=auth_headers,
        )
        assert queue.status_code == 200
        queue_ids = {item["id"] for item in queue.json()["items"]}
        assert held["id"] in queue_ids
        assert queue.json()["pending_count"] >= 1

    async def test_keyword_substring_is_case_insensitive(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        await _add_rule(client, auth_headers, "keyword", "CaSiNo")
        post = await _post(db_session, slug="keyword-case")
        reader = await _reader_headers(client, "keyword-case@example.com")

        held = await _comment(client, post.id, "BEST casino deals inside", headers=reader)
        assert held["is_approved"] is False
        approved = await _comment(client, post.id, "a clean post", headers=reader)
        assert approved["is_approved"] is True

    async def test_unicode_domain_rule_matches_unicode_and_punycode(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        rule = await _add_rule(client, auth_headers, "domain", "例子.测试")
        assert rule["value"].startswith("xn--")
        post = await _post(db_session, slug="idn-domain-match")
        reader = await _reader_headers(client, "idn-domain@example.com")
        for index, content in enumerate(
            (
                "访问 https://例子.测试/优惠",
                "punycode https://xn--fsqu00a.xn--0zwm56d/x",
                "subdomain https://sub.例子.测试/x",
            )
        ):
            item = await _comment(client, post.id, f"{content} #{index}", headers=reader)
            assert item["is_approved"] is False, content
        clean = await _comment(client, post.id, "https://not例子.测试/clean", headers=reader)
        assert clean["is_approved"] is True

    async def test_domain_matching_urls_ports_and_boundaries(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        await _add_rule(client, auth_headers, "domain", "spam.example.com")
        await _add_rule(client, auth_headers, "domain", "evil.test")
        post = await _post(db_session, slug="domain-match")
        reader = await _reader_headers(client, "domain-match@example.com")

        matching = [
            "visit https://spam.example.com/promo",
            "HTTP://SPAM.EXAMPLE.COM:8080/x",
            "plain spam.example.com here",
            "write user@spam.example.com",
            "https://www.spam.example.com:443/a",
            "check //sub.spam.example.com",
            "see https://evil.test/path",
        ]
        for index, content in enumerate(matching):
            item = await _comment(client, post.id, f"{content} #{index}", headers=reader)
            assert item["is_approved"] is False, content

        nonmatching = [
            "visit https://notspam.example.com",
            "spam.example.com.evil.net",
            "spam.example.community",
            "spam.example.com-other",
            "unrelated.example.org",
            "https://spam.example.org:8080",
            "spam.example.com_test",
        ]
        for index, content in enumerate(nonmatching):
            item = await _comment(client, post.id, f"{content} #{index}", headers=reader)
            assert item["is_approved"] is True, content


class TestEditsAndBypass:
    async def test_reader_edit_matching_rule_is_held_regardless_of_auto_approve(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        await _add_rule(client, auth_headers, "keyword", "blockedword")
        await _add_rule(client, auth_headers, "domain", "spam.example.com")
        post = await _post(db_session, slug="edit-hold")
        reader = await _reader_headers(client, "edit-hold@example.com")

        created = await _comment(client, post.id, "clean start", headers=reader)
        assert created["is_approved"] is True

        editor = await client.patch(
            f"/api/reader/me/comments/{created['id']}",
            json={"content": "now with BLOCKEDWORD"},
            headers=reader,
        )
        assert editor.status_code == 200, editor.text
        edited = editor.json()
        assert edited["is_approved"] is False
        assert not ({"matched_rule", "block_rule", "held_by_blocklist", "blocked"} & set(edited))

        clean_again = await client.patch(
            f"/api/reader/me/comments/{created['id']}",
            json={"content": "clean again"},
            headers=reader,
        )
        assert clean_again.status_code == 200
        assert clean_again.json()["is_approved"] is True

        domain_edit = await client.patch(
            f"/api/reader/me/comments/{created['id']}",
            json={"content": "see https://spam.example.com:8080/x"},
            headers=reader,
        )
        assert domain_edit.status_code == 200
        assert domain_edit.json()["is_approved"] is False

    async def test_guest_edit_matching_rule_stays_pending(self, client, db_session, auth_headers):
        await _enable_auto_approve(client, auth_headers)
        await _add_rule(client, auth_headers, "keyword", "blockedword")
        post = await _post(db_session, slug="guest-edit-hold")
        resp = await client.post(
            f"/api/comments/post/{post.id}",
            json={
                "nickname": "Guest",
                "email": "guest-edit@example.com",
                "content": "clean guest comment",
                "reply_notify_email": True,
            },
        )
        assert resp.status_code == 201
        comment = (
            (await db_session.execute(select(models.Comment).where(models.Comment.id == resp.json()["id"])))
            .scalars()
            .one()
        )
        assert comment.reply_notify_token

        edited = await client.patch(
            "/api/comments/manage",
            json={"token": comment.reply_notify_token, "content": "now blockedword"},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["is_approved"] is False
        assert not ({"matched_rule", "block_rule", "held_by_blocklist", "blocked"} & set(edited.json()))

    async def test_admin_reply_bypasses_blocklist(self, client, db_session, auth_headers):
        await _add_rule(client, auth_headers, "keyword", "blockedword")
        await _add_rule(client, auth_headers, "domain", "spam.example.com")
        post = await _post(db_session, slug="admin-reply-bypass")
        parent = await _comment(client, post.id, "parent comment")
        approved = await client.patch(
            f"/api/comments/{parent['id']}/approve",
            json={"approved": True},
            headers=auth_headers,
        )
        assert approved.status_code == 200, approved.text

        reply = await client.post(
            f"/api/admin/comments/{parent['id']}/reply",
            json={"content": "blockedword https://spam.example.com"},
            headers=auth_headers,
        )
        assert reply.status_code == 201, reply.text
        data = reply.json()
        assert data["is_approved"] is True
        assert data["is_author_reply"] is True

    async def test_backup_import_bypasses_blocklist_and_rules_round_trip(self, client, db_session, auth_headers):
        await _add_rule(client, auth_headers, "keyword", "importedspam")
        await _add_rule(client, auth_headers, "domain", "spam.example.com")
        await _post(db_session, slug="import-bypass")

        snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        assert snapshot["comment_block_rules"] == [
            {"kind": "domain", "value": "spam.example.com"},
            {"kind": "keyword", "value": "importedspam"},
        ]

        # Remove the rules to prove restore re-creates them, then restore a
        # snapshot containing an approved comment whose text would be held on
        # the public create path.
        for rule in (await client.get(RULES_URL, headers=auth_headers)).json()["items"]:
            assert (await client.delete(f"{RULES_URL}/{rule['id']}", headers=auth_headers)).status_code == 204

        snapshot["posts"] = [
            {
                "slug": "imported-post",
                "title": "Imported",
                "content": "body",
                "published": True,
                "comments": [
                    {
                        "import_key": "imported-post#0",
                        "nickname": "Importer",
                        "email": "importer@example.com",
                        "content": "importedspam https://spam.example.com",
                        "is_approved": True,
                    }
                ],
            }
        ]
        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        counts = restored.json()
        assert counts["block_rules_restored"] == 2

        rules = (await client.get(RULES_URL, headers=auth_headers)).json()
        assert rules["total"] == 2
        restored_comment = (
            (
                await db_session.execute(
                    select(models.Comment)
                    .join(models.Post, models.Post.id == models.Comment.post_id)
                    .where(models.Post.slug == "imported-post")
                )
            )
            .scalars()
            .one()
        )
        assert restored_comment.is_approved is True

        # Re-import is idempotent for rules too (no duplicates).
        again = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert again.status_code == 200, again.text
        assert again.json()["block_rules_restored"] == 2
        assert (await client.get(RULES_URL, headers=auth_headers)).json()["total"] == 2
