"""Admin content health audit tests.

Covers every issue class, clean/empty content, caps + deterministic ordering,
admin-only access (including editor tier and rejected reader tokens), and that
draft findings never leak through public read endpoints. Runs on SQLite and
PostgreSQL through the shared test engine.
"""

from datetime import timedelta
from pathlib import Path

from app import models
from app.repositories._base import utc_now_naive
from app.routers import upload as upload_module

HEALTH = "/api/admin/content-health"
VALID_UPLOAD = "/static/uploads/2026/01/00000000-0000-0000-0000-000000000001.png"
MISSING_UPLOAD = "/static/uploads/2026/01/00000000-0000-0000-0000-000000000002.png"
COVER_MISSING_UPLOAD = "/static/uploads/2026/01/00000000-0000-0000-0000-000000000003.png"
UNREFERENCED_UPLOAD = "/static/uploads/2026/01/00000000-0000-0000-0000-000000000004.png"


def _write_upload(url: str) -> Path:
    relative = url.removeprefix("/static/uploads/")
    path = Path(upload_module.STATIC_DIR) / "uploads" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def _empty_report_payload() -> dict:
    return {
        "summary": {
            "broken_links": 0,
            "missing_media": 0,
            "missing_alt_text": 0,
            "unreferenced_uploads": 0,
            "stale_drafts": 0,
            "stale_page_drafts": 0,
            "invalid_redirects": 0,
            "total": 0,
        },
        "broken_links": [],
        "missing_media": [],
        "missing_alt_text": [],
        "unreferenced_uploads": [],
        "stale_drafts": [],
        "stale_page_drafts": [],
        "invalid_redirects": [],
    }


class TestAuthAndPublicLeak:
    async def test_requires_admin_auth(self, client):
        assert (await client.get(HEALTH)).status_code == 401

    async def test_reader_token_rejected(self, client):
        from app.auth import create_reader_token

        response = await client.get(
            HEALTH,
            headers={"Authorization": f"Bearer {create_reader_token({'sub': 1})}"},
        )
        assert response.status_code == 401

    async def test_editor_admin_allowed(self, client, editor_headers):
        response = await client.get(HEALTH, headers=editor_headers)
        assert response.status_code == 200

    async def test_public_routes_do_not_leak_draft_findings(self, client, auth_headers, db_session):
        draft = models.Post(
            title="Secret Draft",
            slug="secret-draft",
            content="[missing](/posts/private-target)",
            published=False,
        )
        hidden_page = models.Page(
            slug="secret-page",
            title="Hidden Page",
            content="[missing](/posts/nope)",
            published=False,
        )
        db_session.add_all([draft, hidden_page])
        await db_session.commit()

        admin = await client.get(HEALTH, headers=auth_headers)
        assert admin.status_code == 200
        data = admin.json()
        assert data["summary"]["broken_links"] == 2
        assert {item["source_title"] for item in data["broken_links"]} == {"Secret Draft", "Hidden Page"}

        # Public surfaces never expose the draft page/post or the audit payload.
        posts = await client.get("/api/posts")
        assert posts.status_code == 200
        assert "Secret Draft" not in posts.text
        assert (await client.get("/api/posts/secret-draft")).status_code == 404
        pages = await client.get("/api/pages")
        assert pages.status_code == 200
        assert "Hidden Page" not in pages.text
        assert (await client.get("/api/pages/secret-page")).status_code == 404
        assert (await client.get("/api/content-health")).status_code == 404


class TestCleanContent:
    async def test_clean_content_yields_empty_report(self, client, auth_headers, db_session, isolated_upload_dir):
        _write_upload(VALID_UPLOAD)
        post = models.Post(
            title="Target",
            slug="target",
            content=f"![diagram]({VALID_UPLOAD})",
            published=True,
        )
        page = models.Page(slug="about", title="About", content="[home](/posts/target)", published=True)
        series = models.Series(title="S", slug="s")
        db_session.add_all([post, page, series])
        await db_session.commit()
        post.content += " [page](/pages/about) [series](/series/s) [ext](https://example.com/posts/x) [frag](#top)"
        post.content += "\n\n```md\n[broken](/posts/nope) ![](/fake.png)\n```\n\n`[inline](/posts/nope)`"
        await db_session.commit()

        response = await client.get(HEALTH, headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        for key, value in _empty_report_payload()["summary"].items():
            assert data["summary"][key] == value
        for key, value in _empty_report_payload().items():
            if key != "summary":
                assert data[key] == value
        assert data["limits"] == {"finding_limit": 50, "stale_draft_days": 30}


class TestBrokenInternalLinks:
    async def test_all_link_forms_and_reasons(self, client, auth_headers, db_session):
        live_post = models.Post(title="Live", slug="live-post", content="ok", published=True)
        draft_post = models.Post(title="Draft", slug="draft-post", content="ok", published=False)
        live_page = models.Page(slug="live-page", title="Live Page", content="ok", published=True)
        hidden_page = models.Page(slug="hidden-page", title="Hidden Page", content="ok", published=False)
        series = models.Series(title="Series", slug="live-series")
        db_session.add_all([live_post, draft_post, live_page, hidden_page, series])
        await db_session.commit()

        source = models.Post(
            title="Source",
            slug="source",
            content=(
                "[live post](/posts/live-post) "
                f"[id post](/posts/{live_post.id}) "
                "[live page](/pages/live-page/) "
                "[live series](/series/live-series) "
                "[missing post](/posts/missing-post) "
                "[draft post](/posts/draft-post) "
                f"[draft post id](/posts/{draft_post.id}) "
                "[missing page](/pages/missing-page) "
                "[hidden page](/pages/hidden-page) "
                "[missing series](/series/missing-series) "
                "[same origin](http://localhost:3000/posts/absolute-missing) "
                "[external](https://other.example/posts/absolute-missing) "
                "[relative](posts/relative-missing) "
                "[fragment](/posts/live-post#section) "
                "[query](/pages/live-page?x=1)"
            ),
            published=True,
        )
        page_source = models.Page(
            slug="page-source",
            title="Page Source",
            content='[ref][r]\n\n[r]: /posts/ref-missing "title"',
            published=True,
        )
        db_session.add_all([source, page_source])
        await db_session.commit()

        response = await client.get(HEALTH, headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        broken = data["broken_links"]
        assert data["summary"]["broken_links"] == len(broken) == 9
        by_target = {item["target"]: item for item in broken if item["source_kind"] == "post"}
        assert by_target["/posts/missing-post"]["reason"] == "missing"
        assert by_target["/posts/draft-post"]["reason"] == "unpublished"
        # Public post URLs are slug-only; numeric ids are not valid targets.
        assert by_target[f"/posts/{live_post.id}"]["reason"] == "missing"
        assert by_target[f"/posts/{draft_post.id}"]["reason"] == "missing"
        assert by_target["/pages/missing-page"]["reason"] == "missing"
        assert by_target["/pages/hidden-page"]["reason"] == "unpublished"
        assert by_target["/series/missing-series"]["reason"] == "missing"
        assert by_target["/posts/absolute-missing"]["reason"] == "missing"
        # Valid live targets, query/fragment variants, external and relative
        # links never appear as findings.
        assert not any(
            item["target"].startswith(("/posts/live-post", "/pages/live-page", "/series/live-series"))
            for item in broken
        )
        page_finding = next(item for item in broken if item["source_kind"] == "page")
        assert page_finding["source_slug"] == "page-source"
        assert page_finding["target"] == "/posts/ref-missing"
        assert page_finding["reason"] == "missing"
        # Deterministic ordering by (source_kind, source_id, target).
        assert broken == sorted(broken, key=lambda item: (item["source_kind"], item["source_id"], item["target"]))

    async def test_link_to_old_slug_follows_valid_redirect(self, client, auth_headers, db_session):
        target = models.Post(title="Target", slug="new-post", content="ok", published=True)
        db_session.add(target)
        db_session.add(models.SlugRedirect(kind="post", old_slug="old-post", new_slug="new-post"))
        db_session.add(models.SlugRedirect(kind="post", old_slug="old-draft", new_slug="draft-post"))
        db_session.add(models.Post(title="Draft", slug="draft-post", content="ok", published=False))
        source = models.Post(
            title="Source",
            slug="source",
            content="[old](/posts/old-post) [old draft](/posts/old-draft)",
            published=True,
        )
        db_session.add(source)
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        assert data["summary"]["broken_links"] == 1
        assert data["broken_links"][0]["target"] == "/posts/old-draft"
        assert data["broken_links"][0]["reason"] == "unpublished"


class TestMediaAndAltText:
    async def test_missing_media_missing_alt_and_unreferenced(
        self, client, auth_headers, db_session, isolated_upload_dir
    ):
        _write_upload(VALID_UPLOAD)
        _write_upload(UNREFERENCED_UPLOAD)
        # Generated derivatives and hidden temp files sit beside originals but
        # are not uploads themselves and must not appear as unreferenced.
        _write_upload("/static/uploads/2026/01/00000000-0000-0000-0000-000000000001-w480.webp")
        _write_upload("/static/uploads/2026/01/.upload.tmp")
        post = models.Post(
            title="Post",
            slug="post",
            content=f"![ok]({VALID_UPLOAD}) ![](/external/no-alt.png) ![](/external/no-alt.png) ![ ]({MISSING_UPLOAD})",
            cover_image=COVER_MISSING_UPLOAD,
            published=True,
        )
        page = models.Page(
            slug="page",
            title="Page",
            content=f"![page alt]({VALID_UPLOAD}) ![]({MISSING_UPLOAD})",
            published=True,
        )
        db_session.add_all([post, page])
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        assert data["summary"]["missing_media"] == 3
        media_items = data["missing_media"]
        assert {(item["source_kind"], item["url"]) for item in media_items} == {
            ("post", MISSING_UPLOAD),
            ("post", COVER_MISSING_UPLOAD),
            ("page", MISSING_UPLOAD),
        }
        assert data["summary"]["missing_alt_text"] == 3
        alt_items = data["missing_alt_text"]
        assert {(item["source_kind"], item["src"]) for item in alt_items} == {
            ("post", "/external/no-alt.png"),
            ("post", MISSING_UPLOAD),
            ("page", MISSING_UPLOAD),
        }
        assert data["summary"]["unreferenced_uploads"] == 1
        assert data["unreferenced_uploads"] == [
            {"url": UNREFERENCED_UPLOAD, "filename": "00000000-0000-0000-0000-000000000004.png"}
        ]


class TestCommentUploadReferences:
    async def test_comment_embedded_upload_is_not_reported_unreferenced(
        self, client, auth_headers, db_session, isolated_upload_dir
    ):
        _write_upload(VALID_UPLOAD)
        post = models.Post(title="Post", slug="comment-upload-post", content="body", published=True)
        db_session.add(post)
        await db_session.flush()
        db_session.add(
            models.Comment(
                post_id=post.id,
                nickname="Commenter",
                email="c@example.com",
                content=f"![comment image]({VALID_UPLOAD})",
                is_approved=True,
            )
        )
        await db_session.commit()
        data = (await client.get(HEALTH, headers=auth_headers)).json()
        assert data["summary"]["unreferenced_uploads"] == 0


class TestTemplateUploadReferences:
    async def test_template_embedded_upload_is_not_reported_unreferenced(
        self, client, auth_headers, db_session, isolated_upload_dir
    ):
        _write_upload(VALID_UPLOAD)
        db_session.add(models.PostTemplate(name="With image", body=f"![template image]({VALID_UPLOAD})"))
        await db_session.commit()
        data = (await client.get(HEALTH, headers=auth_headers)).json()
        assert data["summary"]["unreferenced_uploads"] == 0


class TestStaleDrafts:
    async def test_threshold_and_ordering(self, client, auth_headers, db_session):
        now = utc_now_naive()
        old_1 = now - timedelta(days=45)
        old_2 = now - timedelta(days=31)
        recent = now - timedelta(days=5)
        drafts = [
            models.Post(title="Old 1", slug="old-1", content="", published=False, created_at=old_1, updated_at=old_2),
            models.Post(title="Old 2", slug="old-2", content="", published=False, created_at=old_1),
            models.Post(
                title="Recent", slug="recent", content="", published=False, created_at=recent, updated_at=recent
            ),
            models.Post(
                title="Published", slug="published", content="", published=True, created_at=old_1, updated_at=old_1
            ),
            models.Post(
                title="Scheduled",
                slug="scheduled",
                content="",
                published=True,
                publish_at=now + timedelta(days=2),
                created_at=old_1,
                updated_at=old_1,
            ),
        ]
        db_session.add_all(drafts)
        await db_session.commit()
        await db_session.execute(
            models.Post.__table__.update().where(models.Post.__table__.c.slug == "old-2").values(updated_at=None)
        )
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        stale = data["stale_drafts"]
        assert data["summary"]["stale_drafts"] == 2
        assert [item["slug"] for item in stale] == ["old-2", "old-1"]
        assert stale[0]["age_days"] >= 44
        assert stale[1]["age_days"] >= 30
        assert data["limits"]["stale_draft_days"] == 30

    async def test_stale_page_drafts_threshold_and_ordering(
        self, client, auth_headers, db_session, isolated_upload_dir
    ):
        now = utc_now_naive()
        old_1 = now - timedelta(days=50)
        old_2 = now - timedelta(days=32)
        recent = now - timedelta(days=3)
        pages = [
            models.Page(
                title="Old Page",
                slug="old-page",
                content="",
                published=False,
                created_at=old_1,
                updated_at=old_2,
            ),
            models.Page(
                title="Older Page",
                slug="older-page",
                content="",
                published=False,
                created_at=old_1,
            ),
            models.Page(
                title="Recent Page",
                slug="recent-page",
                content="",
                published=False,
                created_at=recent,
                updated_at=recent,
            ),
            models.Page(
                title="Published Page",
                slug="published-page",
                content="",
                published=True,
                created_at=old_1,
                updated_at=old_1,
            ),
        ]
        db_session.add_all(pages)
        await db_session.commit()
        await db_session.execute(
            models.Page.__table__.update().where(models.Page.__table__.c.slug == "older-page").values(updated_at=None)
        )
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        stale = data["stale_page_drafts"]
        assert data["summary"]["stale_page_drafts"] == 2
        assert [item["slug"] for item in stale] == ["older-page", "old-page"]
        assert stale[0]["age_days"] >= 49
        assert stale[1]["age_days"] >= 31
        assert data["summary"]["total"] == data["summary"]["stale_page_drafts"] == 2


class TestInvalidRedirects:
    async def test_redirect_failure_modes(self, client, auth_headers, db_session):
        published_post = models.Post(title="Live", slug="live-post", content="", published=True)
        draft_post = models.Post(title="Draft", slug="draft-post", content="", published=False)
        live_page = models.Page(slug="live-page", title="Live Page", content="", published=False)
        shadowed_page = models.Page(slug="shadowed-old", title="Shadowed", content="", published=True)
        series = models.Series(title="Series", slug="live-series")
        db_session.add_all([published_post, draft_post, live_page, shadowed_page, series])
        await db_session.commit()
        rows = [
            models.SlugRedirect(kind="post", old_slug="good-old", new_slug="live-post"),
            models.SlugRedirect(kind="post", old_slug="missing-old", new_slug="ghost"),
            models.SlugRedirect(kind="post", old_slug="draft-old", new_slug="draft-post"),
            models.SlugRedirect(kind="post", old_slug="chain-old", new_slug="missing-old"),
            models.SlugRedirect(kind="series", old_slug="self-loop", new_slug="self-loop"),
            models.SlugRedirect(kind="page", old_slug="shadowed-old", new_slug="live-page"),
        ]
        db_session.add_all(rows)
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        invalid = data["invalid_redirects"]
        assert data["summary"]["invalid_redirects"] == len(invalid) == 5
        by_old = {item["old_slug"]: item for item in invalid}
        assert "good-old" not in by_old
        assert by_old["missing-old"]["reason"] == "target_missing"
        assert by_old["missing-old"]["target"] == "/posts/ghost"
        assert by_old["draft-old"]["reason"] == "target_unpublished"
        assert by_old["draft-old"]["target_id"] == draft_post.id
        assert by_old["chain-old"]["reason"] == "chain"
        assert by_old["self-loop"]["reason"] == "self_loop"
        assert by_old["self-loop"]["target"] == "/series/self-loop"
        assert by_old["shadowed-old"]["reason"] == "shadowed"
        assert invalid == sorted(invalid, key=lambda item: (item["kind"], item["old_slug"], item["id"]))


class TestCapsAndLimits:
    async def test_limit_query_and_summary_counts(self, client, auth_headers, db_session):
        content = " ".join(f"[broken](/posts/missing-{index:02d})" for index in range(6))
        db_session.add(models.Post(title="Many", slug="many", content=content, published=True))
        await db_session.commit()

        data = (await client.get(f"{HEALTH}?limit=2", headers=auth_headers)).json()
        assert data["summary"]["broken_links"] == 6
        assert data["limits"]["finding_limit"] == 2
        assert len(data["broken_links"]) == 2
        assert [item["target"] for item in data["broken_links"]] == [
            "/posts/missing-00",
            "/posts/missing-01",
        ]

        assert (await client.get(f"{HEALTH}?limit=0", headers=auth_headers)).status_code == 422
        assert (await client.get(f"{HEALTH}?limit=101", headers=auth_headers)).status_code == 422

    async def test_default_cap_bounds_findings(self, client, auth_headers, db_session):
        content = " ".join(f"[broken](/posts/missing-{index:02d})" for index in range(60))
        db_session.add(models.Post(title="Many", slug="many", content=content, published=True))
        await db_session.commit()

        data = (await client.get(HEALTH, headers=auth_headers)).json()
        assert data["summary"]["broken_links"] == 60
        assert len(data["broken_links"]) == 50


class TestDeterministicResponse:
    async def test_repeated_scans_are_identical(self, client, auth_headers, db_session):
        db_session.add(models.Post(title="Draft", slug="draft", content="[x](/posts/a) [y](/posts/b)", published=False))
        await db_session.commit()
        first = (await client.get(HEALTH, headers=auth_headers)).json()
        second = (await client.get(HEALTH, headers=auth_headers)).json()
        assert first == second
