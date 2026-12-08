"""Rebuild the optional CJK search-bigram sidecar for existing posts.

The search router treats posts without sidecar rows as unindexed candidates,
so this is safe to run while the app is serving. It is still a full refresh:
every post's rows are replaced in the same transaction as that post's update.

Run after applying migrations, against the application database:

    DATABASE_URL=postgresql://user:pass@host:5432/xblog \\
        uv run python scripts/backfill_search_bigrams.py
"""

import asyncio
import os
import sys

from sqlalchemy import select

sys.path.insert(0, ".")

# Keep the script self-contained; it never reads an ambient test URL.
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "search-bigram-backfill")

from app import auth, models  # noqa: E402,F401
from app.database import AsyncSessionLocal  # noqa: E402
from app.search_index import replace_post_search_bigrams  # noqa: E402

BATCH_SIZE = 100


async def main() -> None:
    written = 0
    last_id = 0
    async with AsyncSessionLocal() as db:
        while True:
            rows = (
                (
                    await db.execute(
                        select(models.Post).where(models.Post.id > last_id).order_by(models.Post.id).limit(BATCH_SIZE)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                break
            for post in rows:
                await replace_post_search_bigrams(db, post)
                written += 1
                last_id = post.id
            await db.commit()
            print(f"indexed {written} posts", flush=True)
        state = await db.get(models.SearchIndexState, 1)
        if state is None:
            db.add(models.SearchIndexState(id=1, ready=True))
        else:
            state.ready = True
        await db.commit()
    print(f"indexed {written} posts total", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
