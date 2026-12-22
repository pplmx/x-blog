"""Public weekly newsletter archive tests."""

from __future__ import annotations

ARCHIVE = "/api/newsletter/archive"


async def _post(client, auth_headers, title, slug, *, published_at, language="zh", published=True):
    response = await client.post(
        "/api/posts",
        json={
            "title": title,
            "slug": slug,
            "content": f"Content for {title}",
            "excerpt": f"Excerpt for {title}",
            "published": published,
            "publish_at": published_at,
            "language": language,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


class TestNewsletterArchive:
    async def test_empty_archive_uses_shared_pagination_contract(self, client):
        response = await client.get(ARCHIVE)
        assert response.status_code == 200, response.text
        assert response.json() == {
            "issues": [],
            "pagination": {"total": 0, "page": 1, "limit": 10, "total_pages": 0},
        }

    async def test_groups_visible_posts_by_week_with_newest_first_and_pages(self, client, auth_headers, monkeypatch):
        monkeypatch.setenv("WEEKLY_DIGEST_TIMEZONE", "UTC")
        older = await _post(
            client,
            auth_headers,
            "Older Week",
            "archive-older",
            published_at="2026-11-03T10:00:00Z",
            language="zh",
        )
        newer = await _post(
            client,
            auth_headers,
            "Newer Week EN",
            "archive-newer",
            published_at="2026-11-11T10:00:00Z",
            language="en",
        )
        await _post(
            client,
            auth_headers,
            "Draft Hidden",
            "archive-draft",
            published_at="2026-11-12T10:00:00Z",
            published=False,
        )
        await _post(
            client,
            auth_headers,
            "Future Scheduled",
            "archive-future",
            published_at="2099-11-12T10:00:00Z",
        )

        page_one = (await client.get(ARCHIVE, params={"limit": 1})).json()
        assert page_one["pagination"] == {"total": 2, "page": 1, "limit": 1, "total_pages": 2}
        assert len(page_one["issues"]) == 1
        issue = page_one["issues"][0]
        assert issue["week_start"] == "2026-11-09"
        assert issue["week_end"] == "2026-11-15"
        assert [item["slug"] for item in issue["posts"]] == [newer["slug"]]
        assert issue["posts"][0]["excerpt"] == "Excerpt for Newer Week EN"
        assert issue["posts"][0]["language"] == "en"

        page_two = (await client.get(ARCHIVE, params={"limit": 1, "page": 2})).json()
        old_issue = page_two["issues"][0]
        assert old_issue["week_start"] == "2026-11-02"
        assert [item["slug"] for item in old_issue["posts"]] == [older["slug"]]

        filtered = (await client.get(ARCHIVE, params={"language": "en"})).json()
        assert filtered["pagination"]["total"] == 1
        assert filtered["issues"][0]["week_start"] == "2026-11-09"

        assert (await client.get(ARCHIVE, params={"limit": 0})).status_code == 422

    async def test_week_boundary_uses_site_digest_timezone(self, client, auth_headers, monkeypatch):
        # Sunday 20:00 UTC is Monday 04:00 in Asia/Shanghai → next week's issue.
        await _post(
            client,
            auth_headers,
            "Sunday UTC",
            "archive-boundary",
            published_at="2026-11-08T20:00:00Z",
        )
        monkeypatch.setenv("WEEKLY_DIGEST_TIMEZONE", "Asia/Shanghai")
        shanghai = (await client.get(ARCHIVE)).json()
        assert shanghai["issues"][0]["week_start"] == "2026-11-09"

        monkeypatch.setenv("WEEKLY_DIGEST_TIMEZONE", "UTC")
        utc = (await client.get(ARCHIVE)).json()
        assert utc["issues"][0]["week_start"] == "2026-11-02"
