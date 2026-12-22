"""Admin translation-health report tests.

Covers missing language counterparts (including unpaired posts reviewed as
singleton groups), visibility/status mismatch between paired posts, the
inclusive drift threshold, clean-pair exclusion, coverage counts, and the
existing create-translation action path.

All queries are SQLAlchemy-portable and classification happens in Python, so
this module runs unchanged under both SQLite and PostgreSQL (the parity suite
re-runs it with ``TEST_DATABASE_URL``).
"""

from datetime import timedelta

from app import models
from app.repositories._base import utc_now_naive
from app.services.translations import TRANSLATION_DRIFT_HOURS

HEALTH = "/api/admin/translations/health"


def _group_key(n: int) -> str:
    return f"{n:032x}"


async def _add_post(
    db_session,
    *,
    slug: str,
    language: str = "zh",
    published: bool = False,
    group_key: str | None = None,
    updated_at=None,
    publish_at=None,
    title: str | None = None,
):
    now = utc_now_naive()
    post = models.Post(
        title=title or f"Title {slug}",
        slug=slug,
        language=language,
        translation_group_key=group_key,
        content=f"# {slug}",
        published=published,
        pinned=False,
        comments_enabled=True,
        publish_at=publish_at,
        created_at=updated_at or now,
        updated_at=updated_at or now,
    )
    db_session.add(post)
    await db_session.flush()
    return post


def _finding_for(report: dict, slug: str) -> dict:
    return next(finding for finding in report["findings"] if any(post["slug"] == slug for post in finding["posts"]))


class TestAuth:
    async def test_requires_admin(self, client):
        assert (await client.get(HEALTH)).status_code == 401

    async def test_editor_is_allowed(self, client, editor_headers):
        response = await client.get(HEALTH, headers=editor_headers)
        assert response.status_code == 200
        assert response.json()["findings"] == []


class TestMissingCounterpart:
    async def test_unpaired_posts_are_separate_singleton_groups(self, client, auth_headers, db_session):
        zh = await _add_post(db_session, slug="solo-zh", language="zh", published=True)
        en = await _add_post(db_session, slug="solo-en", language="en", published=False)

        response = await client.get(HEALTH, headers=auth_headers)
        assert response.status_code == 200
        report = response.json()

        assert report["findings"] == [
            {
                "group_key": None,
                "issues": ["missing_counterpart"],
                "missing_languages": ["en"],
                "drift_seconds": None,
                "posts": [
                    {
                        "id": zh.id,
                        "title": "Title solo-zh",
                        "slug": "solo-zh",
                        "language": "zh",
                        "status": "published",
                        "published": True,
                        "publish_at": None,
                        "created_at": zh.created_at.isoformat(),
                        "updated_at": zh.updated_at.isoformat(),
                        "editor_path": f"/admin/posts/{zh.id}",
                    }
                ],
            },
            {
                "group_key": None,
                "issues": ["missing_counterpart"],
                "missing_languages": ["zh"],
                "drift_seconds": None,
                "posts": [
                    {
                        "id": en.id,
                        "title": "Title solo-en",
                        "slug": "solo-en",
                        "language": "en",
                        "status": "draft",
                        "published": False,
                        "publish_at": None,
                        "created_at": en.created_at.isoformat(),
                        "updated_at": en.updated_at.isoformat(),
                        "editor_path": f"/admin/posts/{en.id}",
                    }
                ],
            },
        ]
        assert report["coverage"] == {
            "total_groups": 2,
            "total_posts": 2,
            "complete_groups": 0,
            "healthy_groups": 0,
            "flagged_groups": 2,
            "missing_counterpart_groups": 2,
            "visibility_mismatch_groups": 0,
            "drift_groups": 0,
        }

    async def test_single_language_group_key_is_missing_counterpart(self, client, auth_headers, db_session):
        key = _group_key(1)
        zh = await _add_post(db_session, slug="singleton-zh", language="zh", group_key=key)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        finding = report["findings"][0]
        assert finding["group_key"] == key
        assert finding["issues"] == ["missing_counterpart"]
        assert finding["missing_languages"] == ["en"]
        assert [post["id"] for post in finding["posts"]] == [zh.id]


class TestVisibilityMismatch:
    async def test_published_paired_with_draft_is_flagged(self, client, auth_headers, db_session):
        key = _group_key(2)
        now = utc_now_naive()
        zh = await _add_post(
            db_session, slug="mismatch-zh", language="zh", published=True, group_key=key, updated_at=now
        )
        en = await _add_post(
            db_session, slug="mismatch-en", language="en", published=False, group_key=key, updated_at=now
        )

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["findings"] == [
            {
                "group_key": key,
                "issues": ["visibility_mismatch"],
                "missing_languages": [],
                "drift_seconds": 0,
                "posts": [
                    {
                        "id": en.id,
                        "title": "Title mismatch-en",
                        "slug": "mismatch-en",
                        "language": "en",
                        "status": "draft",
                        "published": False,
                        "publish_at": None,
                        "created_at": now.isoformat(),
                        "updated_at": now.isoformat(),
                        "editor_path": f"/admin/posts/{en.id}",
                    },
                    {
                        "id": zh.id,
                        "title": "Title mismatch-zh",
                        "slug": "mismatch-zh",
                        "language": "zh",
                        "status": "published",
                        "published": True,
                        "publish_at": None,
                        "created_at": now.isoformat(),
                        "updated_at": now.isoformat(),
                        "editor_path": f"/admin/posts/{zh.id}",
                    },
                ],
            }
        ]
        assert report["coverage"]["complete_groups"] == 1
        assert report["coverage"]["visibility_mismatch_groups"] == 1
        assert report["coverage"]["flagged_groups"] == 1

    async def test_published_paired_with_scheduled_is_flagged(self, client, auth_headers, db_session):
        key = _group_key(3)
        now = utc_now_naive()
        future = now + timedelta(days=2)
        await _add_post(db_session, slug="sched-zh", language="zh", published=True, group_key=key, updated_at=now)
        await _add_post(
            db_session,
            slug="sched-en",
            language="en",
            published=True,
            group_key=key,
            updated_at=now,
            publish_at=future,
        )

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        finding = _finding_for(report, "sched-zh")
        assert finding["issues"] == ["visibility_mismatch"]
        statuses = {post["language"]: post["status"] for post in finding["posts"]}
        assert statuses == {"zh": "published", "en": "scheduled"}


class TestDriftThreshold:
    async def test_exactly_threshold_hours_is_drift(self, client, auth_headers, db_session):
        key = _group_key(4)
        updated = utc_now_naive() - timedelta(hours=TRANSLATION_DRIFT_HOURS)
        now = utc_now_naive()
        en = await _add_post(
            db_session, slug="drift-en", language="en", published=True, group_key=key, updated_at=updated
        )
        zh = await _add_post(db_session, slug="drift-zh", language="zh", published=True, group_key=key, updated_at=now)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        finding = _finding_for(report, "drift-zh")
        assert finding["group_key"] == key
        assert finding["issues"] == ["drift"]
        assert finding["missing_languages"] == []
        assert finding["drift_seconds"] == TRANSLATION_DRIFT_HOURS * 3600
        assert [post["id"] for post in finding["posts"]] == [en.id, zh.id]
        assert report["drift_threshold_hours"] == TRANSLATION_DRIFT_HOURS
        assert report["coverage"]["drift_groups"] == 1

    async def test_just_below_threshold_is_clean(self, client, auth_headers, db_session):
        key = _group_key(5)
        now = utc_now_naive()
        older = now - timedelta(hours=TRANSLATION_DRIFT_HOURS) + timedelta(seconds=1)
        await _add_post(db_session, slug="ok-en", language="en", published=True, group_key=key, updated_at=older)
        await _add_post(db_session, slug="ok-zh", language="zh", published=True, group_key=key, updated_at=now)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["findings"] == []
        assert report["coverage"]["healthy_groups"] == 1
        assert report["coverage"]["flagged_groups"] == 0
        assert report["coverage"]["drift_groups"] == 0

    async def test_missing_updated_at_does_not_flag_drift(self, client, auth_headers, db_session):
        key = _group_key(6)
        now = utc_now_naive()
        zh = await _add_post(db_session, slug="nots-zh", language="zh", published=True, group_key=key, updated_at=now)
        en = await _add_post(db_session, slug="nots-en", language="en", published=True, group_key=key, updated_at=now)
        en.updated_at = None

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["findings"] == []
        assert report["coverage"]["healthy_groups"] == 1
        assert zh.id != en.id


class TestCleanPairsAndCoverage:
    async def test_clean_published_pair_is_excluded_but_counted(self, client, auth_headers, db_session):
        key = _group_key(7)
        now = utc_now_naive()
        await _add_post(
            db_session,
            slug="clean-en",
            language="en",
            published=True,
            group_key=key,
            updated_at=now - timedelta(hours=1),
        )
        await _add_post(db_session, slug="clean-zh", language="zh", published=True, group_key=key, updated_at=now)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["findings"] == []
        assert report["coverage"] == {
            "total_groups": 1,
            "total_posts": 2,
            "complete_groups": 1,
            "healthy_groups": 1,
            "flagged_groups": 0,
            "missing_counterpart_groups": 0,
            "visibility_mismatch_groups": 0,
            "drift_groups": 0,
        }

    async def test_clean_draft_pair_is_excluded(self, client, auth_headers, db_session):
        key = _group_key(8)
        now = utc_now_naive()
        await _add_post(db_session, slug="draft-en", language="en", published=False, group_key=key, updated_at=now)
        await _add_post(db_session, slug="draft-zh", language="zh", published=False, group_key=key, updated_at=now)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["findings"] == []
        assert report["coverage"]["healthy_groups"] == 1

    async def test_mixed_report_coverage_counts(self, client, auth_headers, db_session):
        now = utc_now_naive()
        # clean pair
        clean = _group_key(9)
        await _add_post(db_session, slug="mix-clean-en", language="en", published=True, group_key=clean, updated_at=now)
        await _add_post(db_session, slug="mix-clean-zh", language="zh", published=True, group_key=clean, updated_at=now)
        # drift + mismatch pair
        bad = _group_key(10)
        await _add_post(
            db_session,
            slug="mix-bad-en",
            language="en",
            published=False,
            group_key=bad,
            updated_at=now - timedelta(hours=TRANSLATION_DRIFT_HOURS + 1),
        )
        await _add_post(db_session, slug="mix-bad-zh", language="zh", published=True, group_key=bad, updated_at=now)
        # unpaired singleton
        await _add_post(db_session, slug="mix-solo", language="zh", published=False, updated_at=now)

        report = (await client.get(HEALTH, headers=auth_headers)).json()

        assert report["coverage"] == {
            "total_groups": 3,
            "total_posts": 5,
            "complete_groups": 2,
            "healthy_groups": 1,
            "flagged_groups": 2,
            "missing_counterpart_groups": 1,
            "visibility_mismatch_groups": 1,
            "drift_groups": 1,
        }
        bad_finding = _finding_for(report, "mix-bad-zh")
        assert bad_finding["issues"] == ["visibility_mismatch", "drift"]


class TestExistingActionPath:
    async def test_create_missing_translation_uses_existing_endpoint(self, client, auth_headers, db_session):
        source = await _add_post(db_session, slug="action-zh", language="zh", published=True)

        report = (await client.get(HEALTH, headers=auth_headers)).json()
        finding = _finding_for(report, "action-zh")
        assert finding["issues"] == ["missing_counterpart"]
        assert finding["missing_languages"] == ["en"]

        created = await client.post(
            f"/api/admin/posts/{source.id}/translations/new",
            json={"language": finding["missing_languages"][0]},
            headers={**auth_headers, "Content-Type": "application/json"},
        )
        assert created.status_code == 201, created.json()
        assert created.json()["language"] == "en"

        after = (await client.get(HEALTH, headers=auth_headers)).json()
        after_finding = _finding_for(after, "action-zh")
        assert after_finding["issues"] == ["visibility_mismatch"]
        assert after_finding["missing_languages"] == []
        assert after_finding["group_key"]
        statuses = {post["language"]: post["status"] for post in after_finding["posts"]}
        assert statuses == {"en": "draft", "zh": "published"}
