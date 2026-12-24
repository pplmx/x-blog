"""Domain routes for the reader_engagement module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas
from app.core.config import ContentLanguage
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_EXPORT, RATE_LIMIT_WRITE
from app.routers._routing import reader_limit
from app.routers.reader_schemas import (
    AddBookmarkResponse,
    AssignFolder,
    AssignFolderResponse,
    BookmarkDone,
    BookmarkDoneResponse,
    BookmarkFolderItem,
    BookmarkFolderListResponse,
    BookmarkFolderResponse,
    BookmarkItem,
    BookmarkListResponse,
    DataExportResponse,
    FolderCreate,
    FolderRename,
    FolderVisibility,
    SavedSearchCreate,
    SavedSearchItem,
    SavedSearchListResponse,
    SavedSearchNotifyUpdate,
    SeriesProgressResponse,
    SubscribedThreadItem,
    SubscribedThreadListResponse,
)
from app.schemas import (
    IdInt,
    PageInt,
)
from app.services import reader as reader_service

router = APIRouter(tags=["reader"])


def _saved_search_item(row: models.ReaderSavedSearch) -> SavedSearchItem:
    return SavedSearchItem(
        id=row.id,
        name=row.name,
        q=row.q,
        category=row.category,
        tag=row.tag,
        series=row.series,
        author_id=row.author_id,
        language=row.language,
        sort=row.sort,
        date_from=row.date_from,
        date_to=row.date_to,
        notify=row.notify,
        created_at=row.created_at,
    )


@router.get("/me/bookmarks", response_model=BookmarkListResponse)
async def list_bookmarks(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    folder_id: Annotated[IdInt | None, Query(description="filter to this folder")] = None,
    done: Annotated[bool | None, Query(description="filter to Done (true) or To-read (false)")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """List the reader's bookmarked posts (publicly-visible only), paginated.

    Non-public posts (draft/scheduled/unpublished) are excluded — a bookmark
    list is a read path and must not leak post existence/visibility changes.
    Newest bookmark first (the natural "recently saved" ordering). Optional
    ``folder_id`` filters to that folder and ``done`` to
    the To-read/Done queue state. Bounded paging
    (page/limit, max 100) keeps setup/merge calls from loading every row
    ; clients that need the full set page through ``total_pages``.
    """
    rows, total = await reader_service.list_reader_bookmarks(
        db, current_reader.id, folder_id=folder_id, done=done, page=page, limit=limit
    )
    return BookmarkListResponse(
        items=[BookmarkItem.from_post(p, fid, fname, d) for p, fid, fname, d in rows],
        **pagination_dict(total, page, limit),
    )


@router.get("/me/post-subscriptions", response_model=SubscribedThreadListResponse)
async def list_my_post_subscriptions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """The comment threads the reader follows (publicly-visible posts only), paginated.

    Same non-leak invariant as the bookmark list: a followed post that became
    a draft/scheduled no longer appears, while the follow row is kept (the
    reader unsubscribes from the post page). Newest follow first. Bounded
    paging like the bookmark list.
    """
    posts, total = await reader_service.list_reader_comment_subscriptions(db, current_reader.id, page=page, limit=limit)
    return SubscribedThreadListResponse(
        items=[SubscribedThreadItem.from_post(p) for p in posts],
        **pagination_dict(total, page, limit),
    )


@router.put("/me/bookmarks/{post_id}", response_model=AddBookmarkResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def add_bookmark(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Bookmark a public post. Idempotent: 201 on first save, 200 on re-save
    (already_existed=True) so a merge/re-login client can re-put the same set
    without errors or duplicates.

    Drafts/scheduled/unknown posts are uniformly 404 — no draft-existence
    oracle (same guard as the public comment-create path).
    """
    post = await reader_service.get_public_post(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    bookmark, created = await reader_service.add_reader_bookmark(db, current_reader.id, post.id)
    response.status_code = 201 if created else 200
    return AddBookmarkResponse(post_id=bookmark.post_id, already_existed=not created)


@router.delete("/me/bookmarks", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_bookmarks(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete every bookmark the reader has saved, cloud side included.

    The reader /bookmarks page offers "Clear all": the client clears its
    localStorage mirror AND this endpoint so a signed-in reader's clear
    actually sticks across devices (previously only local storage was wiped
    and the next cloud merge resurrected the list). Idempotent 204 even when
    there was nothing to clear."""

    await reader_service.clear_reader_bookmarks(db, current_reader.id)
    return None


@router.delete("/me/bookmarks/{post_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_bookmark(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a bookmark. Idempotent: deleting a non-existent bookmark is a
    204 no-op (merge-friendly)."""
    await reader_service.remove_reader_bookmark(db, current_reader.id, post_id)
    return None


# ---------------------------------------------------------------------------
# Cloud-synced likes
# ---------------------------------------------------------------------------


@router.get("/me/likes", response_model=schemas.PostListResponse)
async def list_my_likes(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    q: Annotated[schemas.NonNulStr | None, Query(max_length=200, description="title/excerpt keyword filter")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """A signed-in reader's liked posts (publicly-visible only), paginated.

    The "posts I liked" surface the local client marker could never show:
    bookmarks list what a reader saved to read, history lists what they read,
    and now likes list what they appreciated. Same non-leak invariant as the
    bookmark list — a liked post that became a draft/scheduled no longer
    appears here (the like row is kept). Newest like first. Bounded paging.
    ``q`` (optional) filters to liked posts matching title/excerpt
    (escape-aware, recall-search like history).
    """
    posts, total = await reader_service.list_reader_post_likes(db, current_reader.id, page=page, limit=limit, q=q)
    return schemas.PostListResponse.model_validate(
        {
            "items": [schemas.PostList.model_validate(p) for p in posts],
            "pagination": pagination_dict(total, page, limit),
        }
    )


@router.post("/me/likes/{post_id}", response_model=AddBookmarkResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def like_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Like a public post as a signed-in reader. Idempotent like a bookmark:
    201 on first like (and the public counter is bumped exactly once), 200 on
    re-like with already_existed=True (no double-count) — so a merge/re-login
    client can re-send the whole local marker set without inflating counts.

    Drafts/scheduled/unknown posts are uniformly 404 (no draft-existence
    oracle, same guard as bookmark/comment-create paths).
    """
    post = await reader_service.get_public_post(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    like, created = await reader_service.add_reader_post_like(db, current_reader.id, post.id)
    # The counter bump is INSIDE add_reader_post_like's transaction:
    # row + badge commit together, so a crash between them can't leave a liked
    # post with an unbumped count. Do not bump again here — that would double it.
    response.status_code = 201 if created else 200
    return AddBookmarkResponse(post_id=like.post_id, already_existed=not created)


@router.delete("/me/likes/{post_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unlike_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove the reader's like of a post. Idempotent 204 like bookmark remove,
    but only decrements the public counter when a like was actually removed
    (an unlike of a never-liked post doesn't tear the count below its true
    aggregate)."""
    # The counter decrement is INSIDE remove_reader_post_like's transaction
    #: row delete + badge decrement commit together, so a crash can't
    # leave an unliked post still counting the reader. Do not decrement here.
    await reader_service.remove_reader_post_like(db, current_reader.id, post_id)
    return None


# Bookmark folders / collections
# ---------------------------------------------------------------------------


@router.get("/me/bookmarks/folders", response_model=BookmarkFolderListResponse)
async def list_bookmark_folders(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List the reader's bookmark folders with their saved-post counts."""
    folders = await reader_service.list_reader_bookmark_folders(db, current_reader.id)
    return BookmarkFolderListResponse(
        items=[BookmarkFolderItem(id=f.id, name=f.name, count=c, is_public=f.is_public) for f, c in folders],
        total=len(folders),
    )


@router.post("/me/bookmarks/folders", response_model=BookmarkFolderResponse, status_code=201)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_bookmark_folder(
    request: Request,  # noqa: ARG001
    body: FolderCreate,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a bookmark folder. Idempotent: a same-named folder already
    existing returns 200 with created=False semantics (no error)."""
    folder, created = await reader_service.create_bookmark_folder(db, current_reader.id, body.name)
    response.status_code = 201 if created else 200
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.patch("/me/bookmarks/folders/{folder_id}", response_model=BookmarkFolderResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def rename_bookmark_folder(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    body: FolderRename,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rename a folder. 404 if it doesn't belong to the reader; 409 if the new
    name collides with another of the reader's folders."""
    folder = await reader_service.rename_bookmark_folder(db, current_reader.id, folder_id, body.name)
    if not folder:
        # Distinguish not-found vs duplicate-name.
        existing = await reader_service.get_bookmark_folder(db, current_reader.id, folder_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Folder not found")
        raise HTTPException(status_code=409, detail="Folder name already exists")
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.patch("/me/bookmarks/folders/{folder_id}/visibility", response_model=BookmarkFolderResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_bookmark_folder_visibility(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    body: FolderVisibility,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Publish or unpublish a folder as a read-only public reading list."""
    folder = await reader_service.set_bookmark_folder_visibility(db, current_reader.id, folder_id, body.is_public)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.delete("/me/bookmarks/folders/{folder_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_bookmark_folder(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a folder (its bookmarks become uncategorized). Idempotent 204."""
    await reader_service.delete_bookmark_folder(db, current_reader.id, folder_id)
    return None


@router.get("/me/saved-searches", response_model=SavedSearchListResponse)
async def list_saved_searches(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List the signed-in reader's saved post-search filters."""
    rows = await reader_service.list_reader_saved_searches(db, current_reader.id)
    return SavedSearchListResponse(items=[_saved_search_item(row) for row in rows], total=len(rows))


@router.post("/me/saved-searches", response_model=SavedSearchItem, status_code=201)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_saved_search(
    request: Request,  # noqa: ARG001
    body: SavedSearchCreate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Save the current search filters; duplicate names and the cap are 409."""
    row, created = await reader_service.create_reader_saved_search(db, current_reader.id, body.model_dump())
    if row is None:
        raise HTTPException(status_code=409, detail="Saved search limit reached")
    if not created:
        raise HTTPException(status_code=409, detail="Saved search name already exists")
    return _saved_search_item(row)


@router.patch("/me/saved-searches/{search_id}", response_model=SavedSearchItem)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_saved_search(
    request: Request,  # noqa: ARG001
    search_id: IdInt,
    body: SavedSearchNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post alerts for one saved search."""
    row = await reader_service.set_reader_saved_search_notify(db, current_reader.id, search_id, body.notify)
    if not row:
        raise HTTPException(status_code=404, detail="Saved search not found")
    return _saved_search_item(row)


@router.delete("/me/saved-searches/{search_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_saved_search(
    request: Request,  # noqa: ARG001
    search_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one saved search (idempotent 204)."""
    await reader_service.delete_reader_saved_search(db, current_reader.id, search_id)
    return None


@router.patch("/me/bookmarks/{post_id}/folder", response_model=AssignFolderResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def assign_bookmark_folder(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: AssignFolder,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """File a bookmarked post into a folder (or clear with folder_id=None).

    404 if the post isn't bookmarked by the reader or the folder isn't theirs.
    """
    bookmark = await reader_service.set_bookmark_folder(db, current_reader.id, post_id, body.folder_id)
    if not bookmark:
        raise HTTPException(status_code=404, detail="Bookmark or folder not found")
    return AssignFolderResponse(post_id=bookmark.post_id, folder_id=bookmark.folder_id)


@router.patch("/me/bookmarks/{post_id}/done", response_model=BookmarkDoneResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_bookmark_done(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: BookmarkDone,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Move a saved post between To-read and Done.

    The /bookmarks page marks a saved post Done when it's read (pruning the
    To-read queue) and back To-read otherwise. Idempotent; 404 if the post
    isn't bookmarked by this reader.
    """
    bookmark = await reader_service.set_reader_bookmark_done(db, current_reader.id, post_id, body.done)
    if not bookmark:
        raise HTTPException(status_code=404, detail="Bookmark not found")
    return BookmarkDoneResponse(post_id=bookmark.post_id, done=bookmark.done)


@router.get("/me/series/{slug}/progress", response_model=SeriesProgressResponse)
async def series_reading_progress(
    slug: str,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's reading progress through a series, from their history.

    Reads are posts present in the reader's reading_history among the series'
    ordered publicly-visible posts. 404 if the series slug is unknown.
    """
    series = await reader_service.get_series_by_slug(db, slug)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    prog = await reader_service.reader_series_progress(db, current_reader.id, series)
    return SeriesProgressResponse(
        series_slug=series.slug,
        series_title=series.title,
        **prog,
    )


@router.get("/me/export", response_model=DataExportResponse)
@reader_limit(f"{RATE_LIMIT_EXPORT}/minute")
async def export_my_data(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Return the caller's portable data bundle (account, bookmarks, comments,
    history). Auth-scoped — only the signed-in reader's own data.

    Rate-limited like the other export/backup surfaces (RATE_LIMIT_EXPORT):
    the bundle assembles every comment + history row, so an unthrottled reader
    token could otherwise serialize large payloads on demand (security review).
    """
    return DataExportResponse(**await reader_service.export_reader_data(db, current_reader.id))


@router.get("/me/recommendations", response_model=list[schemas.PostList])
async def my_recommendations(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
):
    """Personalized post recommendations for the signed-in reader."""
    recommended = await reader_service.recommend_posts(db, current_reader.id, limit=limit)
    return [schemas.PostList.model_validate(p) for p in recommended]


@router.get("/me/follows-feed", response_model=schemas.FollowsFeedResponse)
async def my_follows_feed(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    language: ContentLanguage | None = None,
):
    """Recent public updates from every follow axis (posts + reader comments).

    Paginated post feed for the home section and /follows page, plus a bounded
    reader-updates strip on page 1. ``is_new`` flags compare each item against
    ``new_since`` (the reader's previous visit cursor), which the caller
    advances via ``POST /me/follows-feed/seen`` after displaying a snapshot.
    """
    # Fire the scheduled-post publish-time fan-out: this is
    # the follower's OWN aggregation surface — the most likely place they
    # notice a crossed scheduled post — so it must trigger the same exactly-
    # once announce as the other public surfaces. Cheap
    # indexed no-op when nothing crossed; the durable stamp prevents duplicates.
    await reader_service.maybe_notify_due_scheduled_posts(db)
    new_since = current_reader.follows_seen_at
    posts, total = await reader_service.follows_feed_posts(
        db,
        current_reader.id,
        limit=limit,
        offset=(page - 1) * limit,
        language=language,
    )
    items: list[schemas.FollowsFeedItem] = []
    for post in posts:
        item = schemas.FollowsFeedItem.model_validate(post)
        item.is_new = new_since is not None and reader_service.effective_publish_ts(post) > new_since
        items.append(item)

    reader_updates: list[schemas.FollowedReaderUpdate] = []
    if page == 1:
        comments = await reader_service.follows_reader_updates(db, current_reader.id, limit=5, language=language)
        for comment in comments:
            reader = comment.reader
            reader_updates.append(
                schemas.FollowedReaderUpdate(
                    comment_id=comment.id,
                    post_id=comment.post_id,
                    post_slug=comment.post.slug if comment.post else "",
                    post_title=comment.post.title if comment.post else "",
                    reader_id=comment.reader_id,
                    display_name=reader.display_name if reader else None,
                    content_excerpt=(comment.content or "").strip()[:200],
                    created_at=comment.created_at,
                    is_new=bool(
                        new_since is not None and comment.created_at is not None and comment.created_at > new_since
                    ),
                )
            )
    return schemas.FollowsFeedResponse(
        items=items,
        pagination=schemas.PaginationMeta(**pagination_dict(total, page, limit)),
        new_since=new_since,
        reader_updates=reader_updates,
    )


@router.post("/me/follows-feed/seen", response_model=schemas.FollowsFeedSeenResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_my_follows_feed_seen(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Advance the signed-in reader's follows-feed visited cursor."""
    seen_at = await reader_service.mark_follows_feed_seen(db, current_reader.id)
    return schemas.FollowsFeedSeenResponse(seen_at=seen_at)
