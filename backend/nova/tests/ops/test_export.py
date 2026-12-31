"""Tests for export endpoints.

Covers admin-authorized CSV export plus a security regression test verifying that
the comment/PII export endpoints CANNOT be accessed unauthenticated (they expose
commenter email + ip_address, so they must require admin auth).
"""


class TestExportPostsCsv:
    async def test_export_posts_csv(self, client, auth_headers):
        response = await client.get("/api/export/posts.csv", headers=auth_headers)
        assert response.status_code == 200
        assert "text/csv" in response.headers["content-type"]
        assert "attachment" in response.headers["content-disposition"]
        assert "posts.csv" in response.headers["content-disposition"]

    async def test_export_posts_csv_has_headers(self, client, auth_headers):
        response = await client.get("/api/export/posts.csv", headers=auth_headers)
        assert response.status_code == 200
        lines = response.text.strip().split("\n")
        assert len(lines) >= 1  # At least header row
        headers = lines[0].split(",")
        assert len(headers) > 0

    async def test_export_posts_csv_is_deterministically_ordered(self, client, auth_headers, db_session):
        """The LIMIT-bound subset must be deterministic (id desc), not chosen by
        the query plan — past the cap the exported rows would otherwise be
        unreproducible and the remainder unreachable."""
        from app import models

        for i in range(5):
            db_session.add(
                models.Post(
                    title=f"Ordered Export {i + 1}",
                    slug=f"ordered-export-{i + 1}",
                    content="C",
                    published=True,
                )
            )
        await db_session.commit()

        # First data row (after the header) must be the highest id created last.
        rows = (await client.get("/api/export/posts.csv", headers=auth_headers)).text.strip().split("\n")
        assert len(rows) >= 6  # header + 5 ordered posts
        data = rows[1:]
        slugs = ["ordered-export-1", "ordered-export-2", "ordered-export-3", "ordered-export-4", "ordered-export-5"]
        indices = [next(i for i, r in enumerate(data) if s in r) for s in slugs]
        # id desc => post 5 (last created) comes first, post 1 last.
        assert indices == sorted(indices, reverse=True)

    async def test_export_posts_csv_requires_auth(self, client):
        """Export endpoints expose post data and must require admin auth."""
        response = await client.get("/api/export/posts.csv")
        assert response.status_code == 401

    async def test_export_posts_csv_uses_admin_style_filters(self, client, auth_headers, db_session):
        """status/date filters shape the exported row set."""
        from app import models

        published = models.Post(
            title="Published Export",
            slug="published-export",
            content="C",
            published=True,
            pinned=True,
        )
        draft = models.Post(title="Draft Export", slug="draft-export", content="C", published=False)
        db_session.add_all([published, draft])
        await db_session.commit()

        all_rows = (await client.get("/api/export/posts.csv", headers=auth_headers)).text.strip().split("\n")
        assert any("published-export" in r for r in all_rows)
        # status=None ("all") includes the draft too
        assert any("draft-export" in r for r in all_rows)

        draft_rows = (
            (await client.get("/api/export/posts.csv?status=draft", headers=auth_headers)).text.strip().split("\n")
        )
        assert any("draft-export" in r for r in draft_rows)
        assert not any("published-export" in r for r in draft_rows)

        published_rows = (
            (await client.get("/api/export/posts.csv?status=published", headers=auth_headers)).text.strip().split("\n")
        )
        assert any("published-export" in r for r in published_rows)
        assert not any("draft-export" in r for r in published_rows)

    async def test_export_posts_csv_includes_status_columns(self, client, auth_headers):
        """Posts CSV carries Status/Pinned/Publish At columns."""
        response = await client.get("/api/export/posts.csv", headers=auth_headers)
        headers = response.text.strip().split("\n")[0].split(",")
        assert "Status" in headers and "Pinned" in headers and "Publish At" in headers

    async def test_future_scheduled_post_labels_scheduled_and_filters_consistently(
        self, client, auth_headers, db_session
    ):
        """A published post whose publish_at is still in the future reads
        "scheduled" in the Status column (it is not live yet), and only such
        posts — never future-publish_at drafts — appear under status=scheduled
        ."""
        from datetime import timedelta

        from app import models
        from app.repositories._base import utc_now_naive

        future = utc_now_naive() + timedelta(days=2)
        db_session.add_all(
            [
                models.Post(title="Live", slug="live-export", content="C", published=True),
                models.Post(
                    title="Scheduled",
                    slug="scheduled-export",
                    content="C",
                    published=True,
                    publish_at=future,
                ),
                models.Post(
                    title="Sched Draft",
                    slug="sched-draft-export",
                    content="C",
                    published=False,
                    publish_at=future,
                ),
            ]
        )
        await db_session.commit()

        def find(all_rows, slug):
            return next(r for r in all_rows if slug in r)

        # Status is column index 8 (0-based) in the posts CSV header row.
        all_rows = (await client.get("/api/export/posts.csv", headers=auth_headers)).text.strip().split("\n")
        assert find(all_rows, "live-export").split(",")[8] == "published"
        assert find(all_rows, "scheduled-export").split(",")[8] == "scheduled"
        assert find(all_rows, "sched-draft-export").split(",")[8] == "draft"

        sched_rows = (
            (await client.get("/api/export/posts.csv?status=scheduled", headers=auth_headers)).text.strip().split("\n")
        )
        assert any("scheduled-export" in r for r in sched_rows)
        assert not any("sched-draft-export" in r for r in sched_rows)  # a draft never goes live
        assert not any("live-export" in r for r in sched_rows)

        published_rows = (
            (await client.get("/api/export/posts.csv?status=published", headers=auth_headers)).text.strip().split("\n")
        )
        assert any("live-export" in r for r in published_rows)
        assert not any("scheduled-export" in r for r in published_rows)
        assert not any("sched-draft-export" in r for r in published_rows)

        invalid = await client.get("/api/export/posts.csv?status=live", headers=auth_headers)
        assert invalid.status_code == 422


class TestExportCommentsCsv:
    async def test_export_comments_csv(self, client, auth_headers):
        response = await client.get("/api/export/comments.csv", headers=auth_headers)
        assert response.status_code == 200
        assert "text/csv" in response.headers["content-type"]
        assert "attachment" in response.headers["content-disposition"]
        assert "comments.csv" in response.headers["content-disposition"]

    async def test_export_comments_csv_has_headers(self, client, auth_headers):
        response = await client.get("/api/export/comments.csv", headers=auth_headers)
        assert response.status_code == 200
        lines = response.text.strip().split("\n")
        assert len(lines) >= 1  # At least header row

    async def test_export_comments_csv_requires_auth(self, client):
        """Comments CSV exposes PII (email + ip_address) and must NOT be public."""
        response = await client.get("/api/export/comments.csv")
        assert response.status_code == 401

    async def test_export_comments_csv_neutralizes_formula_injection(self, client, auth_headers):
        """Attacker-controlled comment fields must not become spreadsheet formulas."""
        create_post = await client.post(
            "/api/posts",
            json={
                "title": "CSV Test Post",
                "slug": "csv-test-post",
                "content": "Test content",
                "published": True,
            },
            headers=auth_headers,
        )
        post_id = create_post.json()["id"]
        await client.post(
            f"/api/comments/post/{post_id}",
            json={
                "nickname": "=cmd|' /C calc'!A0",
                # A formula-triggering address that still validates (rejects
                # garbage shapes, so use a valid-but-hostile one).
                "email": "=cmd@evil.example",
                "content": '=HYPERLINK("https://evil.example","click")',
            },
        )
        response = await client.get("/api/export/comments.csv", headers=auth_headers)
        assert response.status_code == 200
        body = response.text
        # Neutralized cells start with a single quote so Excel renders them as text
        assert "'=cmd|' /C calc'!A0" in body
        assert "'=cmd@evil.example" in body
        assert "'=HYPERLINK(" in body

    async def test_export_comments_csv_filters_by_status_and_has_status_column(self, client, auth_headers, db_session):
        """comments.csv supports is_approved filter + a Status column."""
        from datetime import UTC, datetime

        from app import models

        post = models.Post(title="Export Comments", slug="export-comments", content="C", published=True)
        db_session.add(post)
        await db_session.commit()
        approved = models.Comment(
            post_id=post.id,
            nickname="ApprovedCommenter",
            content="approved",
            is_approved=True,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        pending = models.Comment(
            post_id=post.id,
            nickname="PendingCommenter",
            content="pending",
            is_approved=False,
            created_at=datetime(2026, 2, 1, tzinfo=UTC),
        )
        db_session.add_all([approved, pending])
        await db_session.commit()

        all_rows = (await client.get("/api/export/comments.csv", headers=auth_headers)).text.strip().split("\n")
        assert all_rows[0].split(",")[-2] == "Status" or "Status" in all_rows[0]
        assert any("ApprovedCommenter" in r for r in all_rows)
        assert any("PendingCommenter" in r for r in all_rows)

        pending_rows = (
            (await client.get("/api/export/comments.csv?is_approved=false", headers=auth_headers))
            .text.strip()
            .split("\n")
        )
        assert any("PendingCommenter" in r for r in pending_rows)
        assert not any("ApprovedCommenter" in r for r in pending_rows)


class TestExportNewsletterCsv:
    async def test_export_newsletter_csv_requires_superuser(self, client, editor_headers):
        assert (await client.get("/api/export/newsletter.csv")).status_code == 401
        assert (await client.get("/api/export/newsletter.csv", headers=editor_headers)).status_code == 403

    async def test_export_newsletter_csv_filters_and_neutralizes_formulas(self, client, auth_headers, db_session):
        from datetime import UTC, datetime

        from app import models

        confirmed = models.NewsletterSubscriber(
            email="confirmed@example.com",
            token="confirm-token-secret",
            is_confirmed=True,
            digest_weekly=True,
            created_at=datetime(2026, 1, 2, tzinfo=UTC),
            confirmed_at=datetime(2026, 1, 2, 1, tzinfo=UTC),
        )
        pending = models.NewsletterSubscriber(
            email="pending@example.com",
            token="pending-token-secret",
            is_confirmed=False,
            created_at=datetime(2026, 1, 3, tzinfo=UTC),
        )
        hostile = models.NewsletterSubscriber(
            email="=cmd@evil.example",
            token="hostile-token-secret",
            is_confirmed=False,
            created_at=datetime(2026, 1, 4, tzinfo=UTC),
        )
        older = models.NewsletterSubscriber(
            email="older@example.com",
            token="older-token-secret",
            is_confirmed=True,
            created_at=datetime(2025, 12, 31, tzinfo=UTC),
            confirmed_at=datetime(2025, 12, 31, 1, tzinfo=UTC),
        )
        db_session.add_all([confirmed, pending, hostile, older])
        await db_session.commit()

        response = await client.get("/api/export/newsletter.csv", headers=auth_headers)
        assert response.status_code == 200, response.text
        assert "text/csv" in response.headers["content-type"]
        assert "attachment" in response.headers["content-disposition"]
        assert "newsletter.csv" in response.headers["content-disposition"]
        body = response.text
        assert "confirm-token-secret" not in body
        assert "pending-token-secret" not in body
        assert "'=cmd@evil.example" in body
        lines = body.splitlines()
        assert lines[0].split(",") == [
            "ID",
            "Email",
            "Status",
            "Digest Weekly",
            "Confirmed At",
            "Unsubscribed At",
            "Created At",
        ]
        emails = [line.split(",")[1].replace('"', "") for line in lines[1:]]
        assert emails == [
            "'=cmd@evil.example",
            "pending@example.com",
            "confirmed@example.com",
            "older@example.com",
        ]

        confirmed_rows = (
            await client.get("/api/export/newsletter.csv?status=confirmed", headers=auth_headers)
        ).text.splitlines()
        confirmed_emails = [line.split(",")[1] for line in confirmed_rows[1:]]
        assert confirmed_emails == ["confirmed@example.com", "older@example.com"]

        pending_rows = (
            await client.get("/api/export/newsletter.csv?status=pending", headers=auth_headers)
        ).text.splitlines()
        pending_emails = [line.split(",")[1].replace('"', "") for line in pending_rows[1:]]
        assert pending_emails == ["'=cmd@evil.example", "pending@example.com"]

        dated_rows = (
            await client.get(
                "/api/export/newsletter.csv?date_from=2026-01-03&date_to=2026-01-03",
                headers=auth_headers,
            )
        ).text.splitlines()
        dated_emails = [line.split(",")[1] for line in dated_rows[1:]]
        assert dated_emails == ["pending@example.com"]
        assert (
            await client.get("/api/export/newsletter.csv?status=unsubscribed", headers=auth_headers)
        ).status_code == 422

    async def test_unsubscribed_rows_are_reported_separately_from_pending(self, client, auth_headers, db_session):
        from datetime import UTC, datetime

        from app import models

        db_session.add_all(
            [
                models.NewsletterSubscriber(
                    email="cancelled-export@example.com",
                    token="cancelled-export-token",
                    is_confirmed=False,
                    unsubscribed_at=datetime(2026, 1, 2, tzinfo=UTC),
                    created_at=datetime(2026, 1, 2, tzinfo=UTC),
                ),
                models.NewsletterSubscriber(
                    email="pending-export@example.com",
                    token="pending-export-token",
                    is_confirmed=False,
                    created_at=datetime(2026, 1, 3, tzinfo=UTC),
                ),
            ]
        )
        await db_session.commit()

        pending = (await client.get("/api/export/newsletter.csv?status=pending", headers=auth_headers)).text
        assert "pending-export@example.com" in pending
        assert "cancelled-export@example.com" not in pending

        exported = (await client.get("/api/export/newsletter.csv", headers=auth_headers)).text
        cancelled_line = next(line for line in exported.splitlines() if "cancelled-export@example.com" in line)
        assert "unsubscribed" in cancelled_line


class TestExportDateOnlyInclusive:
    """A bare-date date_to must include the whole picked day in exports.

    <input type="date"> submits YYYY-MM-DD; parsed as midnight it dropped every
    row created later that day. The export dashboard uses date inputs for both
    posts and comments, so the to-bound must widen to end-of-day."""

    async def test_posts_csv_date_only_date_to_includes_same_day(self, client, auth_headers, db_session):
        from datetime import UTC, datetime

        from app import models

        post = models.Post(
            title="Today Export",
            slug="today-export",
            content="C",
            published=True,
            created_at=datetime.now(UTC).replace(microsecond=0),
        )
        db_session.add(post)
        await db_session.commit()

        day = post.created_at.strftime("%Y-%m-%d")
        rows = (await client.get(f"/api/export/posts.csv?date_to={day}", headers=auth_headers)).text.strip().split("\n")
        assert any("today-export" in r for r in rows)

    async def test_comments_csv_date_only_date_to_includes_same_day(self, client, auth_headers, db_session):
        from datetime import UTC, datetime

        from app import models

        post = models.Post(title="C", slug="c-date-exp", content="C", published=True)
        db_session.add(post)
        await db_session.commit()
        comment = models.Comment(
            post_id=post.id,
            nickname="TodayComment",
            content="x",
            created_at=datetime.now(UTC).replace(microsecond=0),
        )
        db_session.add(comment)
        await db_session.commit()

        day = comment.created_at.strftime("%Y-%m-%d")
        rows = (
            (await client.get(f"/api/export/comments.csv?date_to={day}", headers=auth_headers)).text.strip().split("\n")
        )
        assert any("TodayComment" in r for r in rows)

    async def test_malformed_bound_still_422(self, client, auth_headers):
        resp = await client.get("/api/export/posts.csv?date_to=not-a-date", headers=auth_headers)
        assert resp.status_code == 422

    async def test_export_posts_csv_streams_across_pages(self, client, auth_headers, db_session):
        """the id-keyset paging must cross the page
        boundary (EXPORT_PAGE_SIZE=500) and still return EVERY row in id-desc
        order — the streaming refactor must not drop or duplicate rows."""
        from app import models

        for i in range(503):
            db_session.add(
                models.Post(title=f"Page Post {i + 1}", slug=f"page-export-{i + 1}", content="C", published=True)
            )
        await db_session.commit()

        rows = (await client.get("/api/export/posts.csv", headers=auth_headers)).text.strip().split("\n")
        assert len(rows) == 503 + 1  # header + all 503 posts (no drops across pages)
        data = rows[1:]
        # id desc: the last created (slug page-export-503) is the first data row.
        assert data[0].split(",")[1] == "Page Post 503"
        assert data[-1].split(",")[1] == "Page Post 1"

    async def test_export_comments_csv_streams_via_yield_per(self, client, auth_headers, db_session):
        """the scalar comments query must stream via
        yield_per without missing rows across batches."""
        from app import models

        post = models.Post(title="C", slug="comment-page-export", content="C", published=True)
        db_session.add(post)
        await db_session.commit()
        for i in range(503):
            db_session.add(
                models.Comment(post_id=post.id, nickname=f"StreamComment {i + 1}", content="x", is_approved=True)
            )
        await db_session.commit()

        rows = (await client.get("/api/export/comments.csv", headers=auth_headers)).text.strip().split("\n")
        # Header + all 503 comments.
        assert len(rows) == 504, len(rows)
        # Columns: ID, Post ID, Nickname, ... — nickname is the 3rd column.
        nicknames = [r.split(",")[2].replace('"', "") for r in rows[1:]]
        assert "StreamComment 503" in nicknames and "StreamComment 1" in nicknames
        assert len(set(nicknames)) == 503
