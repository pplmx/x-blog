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
os.environ.setdefault("JWT_SECRET_KEY", "x-blog-local-tool-secret-32-bytes-min")

from app import auth, models  # noqa: F401
from app.content.search_index import replace_post_search_bigrams
from app.core.database import AsyncSessionLocal

BATCH_SIZE = 100


async def main() -> None:
    written = 0
    last_id = 0
    async with AsyncSessionLocal() as db:
        while True:
            rows = (
                (
                    await db.execute(
                        select(models.Post)
                        # Serialize against a concurrent post edit so this refresh
                        # cannot overwrite newer bigrams with the pre-edit row.
                        .where(models.Post.id > last_id)
                        .with_for_update()
                        .order_by(models.Post.id)
                        .limit(BATCH_SIZE)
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
