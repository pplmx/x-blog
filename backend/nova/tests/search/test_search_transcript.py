"""Audio transcript indexing and search snippets."""

from sqlalchemy import select

from app import models
from app.repositories.search import search_posts
from app.routers.search import _build_snippet, _fallback_snippet
from app.schemas import PostCreate, PostUpdate
from app.services.posts import create_post, update_post

AUDIO_URL = "/static/audio/2026/12/episode.mp3"


async def _create_audio_post(db_session, slug: str, transcript: str) -> models.Post:
    return await create_post(
        db_session,
        PostCreate(
            title="Audio episode",
            slug=slug,
            content="Article body without the spoken phrase",
            excerpt="Short summary",
            audio_url=AUDIO_URL,
            audio_transcript=transcript,
            published=True,
        ),
    )


class TestTranscriptSearch:
    async def test_cjk_and_ascii_queries_match_audio_transcript(self, db_session):
        post = await _create_audio_post(db_session, "audio-transcript-search", "这期节目聊分布式缓存")

        found, total = await search_posts(db_session, "分布式缓存")
        assert total == 1
        assert [item.id for item in found] == [post.id]

        english = await _create_audio_post(db_session, "audio-transcript-english", "Deep dive into mvcc snapshots")
        found, total = await search_posts(db_session, "mvcc snapshots")
        assert total == 1
        assert [item.id for item in found] == [english.id]

    async def test_transcript_bigrams_replace_on_update(self, db_session):
        post = await _create_audio_post(db_session, "audio-transcript-update", "旧的口播内容")

        async def bigrams() -> set[str]:
            rows = await db_session.execute(
                select(models.PostSearchBigram.bigram).where(models.PostSearchBigram.post_id == post.id)
            )
            return set(rows.scalars().all())

        assert "口播" in await bigrams()

        await update_post(db_session, post.id, PostUpdate(audio_transcript="新的口播内容"))

        updated = await bigrams()
        assert "口播" in updated
        assert "新的" in updated
        found, total = await search_posts(db_session, "新的口播")
        assert total == 1
        assert [item.id for item in found] == [post.id]

    async def test_snippet_uses_transcript_and_escapes_markup(self, db_session):
        post = await _create_audio_post(db_session, "audio-transcript-snippet", "<script>alert(1)</script> 口播关键词")

        snippet = await _build_snippet(post, "口播关键词", False, db_session)
        assert snippet is not None
        assert "<mark>口播关键词</mark>" in snippet
        assert "<script>" not in snippet

        fallback = _fallback_snippet(post, "口播关键词")
        assert "<mark>口播关键词</mark>" in fallback
        assert "<script>" not in fallback
