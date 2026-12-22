"""Public translation completeness and AI-assistance transparency tests."""

from __future__ import annotations

from sqlalchemy import select

from app import models
from app.schemas import PostCreate
from app.services.posts import create_post


class TestTranslationTransparency:
    async def test_grouped_post_reports_missing_language_until_peer_publishes(self, client, db_session):
        source = await create_post(
            db_session,
            PostCreate(
                title="中文原文",
                slug="transparency-zh",
                content="中文正文",
                language="zh",
                published=True,
            ),
        )
        await create_post(
            db_session,
            PostCreate(
                title="English translation",
                slug="transparency-en",
                content="English body",
                language="en",
                published=False,
                translation_of_id=source.id,
            ),
            ai_assisted=True,
        )

        pending = (await client.get("/api/posts/transparency-zh")).json()
        assert pending["ai_assisted"] is False
        assert pending["translations"] == []
        assert pending["missing_translation_languages"] == ["en"]

        peer = (
            (await db_session.execute(select(models.Post).where(models.Post.slug == "transparency-en"))).scalars().one()
        )
        assert peer.ai_assisted is True
        peer.published = True
        await db_session.commit()

        published = (await client.get("/api/posts/transparency-zh")).json()
        assert published["missing_translation_languages"] == []
        assert published["translations"] == [
            {
                "language": "en",
                "slug": "transparency-en",
                "title": "English translation",
                "ai_assisted": True,
            }
        ]
        pair = (await client.get("/api/posts/transparency-zh/translation")).json()
        assert pair["post"]["ai_assisted"] is True
        assert pair["post"]["language"] == "en"

        back = (await client.get("/api/posts/transparency-en")).json()
        assert back["ai_assisted"] is True
        assert back["missing_translation_languages"] == []
        assert back["translations"][0]["language"] == "zh"

    async def test_standalone_post_has_no_missing_language_notice(self, client, db_session):
        await create_post(
            db_session,
            PostCreate(
                title="Standalone",
                slug="transparency-standalone",
                content="Body",
                language="zh",
                published=True,
            ),
        )
        data = (await client.get("/api/posts/transparency-standalone")).json()
        assert data["ai_assisted"] is False
        assert data["translations"] == []
        assert data["missing_translation_languages"] == []
