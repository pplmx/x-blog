"""Media-library data access: reference scans, metadata and audit mutations.

The upload router keeps filesystem/Pillow work and HTTP validation; post/page
reference scans and ``media_metadata`` reads/writes live here so the router
stays a thin shell.
"""

from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.infra import shared_cache
from app.media.media_paths import UPLOAD_URL_RE, upload_reference_key, upload_reference_key_from_url
from app.services import audit as audit_service

__all__ = [
    "batch_delete_uploaded_metadata",
    "cleanup_uploaded_metadata",
    "collect_upload_references",
    "delete_uploaded_metadata",
    "get_metadata",
    "get_upload_references",
    "list_metadata_by_urls",
    "referenced_upload_urls",
    "referencing_posts",
    "referencing_posts_batch",
    "update_metadata",
]


async def collect_upload_references(db: AsyncSession) -> dict[str, list[tuple[int, str]]]:
    """Map `/static/uploads/...` URL -> [(content id, title)] for every post,
    static page, or comment whose content embeds that URL.

    One pass over the posts table plus one over pages and comments (substring
    scan of the stored markdown), so a media query never turns into an N+1
    walk over the uploads directory. The scan is over the exact upload URL
    form, so a post counts as referencing an image whether it appears inline
    (content) or as the cover; pages/comments count through their content.
    """
    result = await db.execute(select(models.Post.id, models.Post.title, models.Post.content, models.Post.cover_image))
    refs: dict[str, list[tuple[int, str]]] = {}
    for post_id, title, content, cover_image in result.all():
        joined = " ".join(text for text in (content, cover_image) if text)
        for url in UPLOAD_URL_RE.findall(joined):
            refs.setdefault(upload_reference_key(*url), []).append((post_id, title))
    page_rows = await db.execute(select(models.Page.id, models.Page.title, models.Page.content))
    for page_id, title, content in page_rows.all():
        for url in UPLOAD_URL_RE.findall(content or ""):
            refs.setdefault(upload_reference_key(*url), []).append((page_id, title))
    comment_rows = await db.execute(
        select(models.Comment.id, models.Comment.post_id, models.Comment.nickname, models.Comment.content)
    )
    for comment_id, post_id, nickname, content in comment_rows.all():
        for url in UPLOAD_URL_RE.findall(content or ""):
            refs.setdefault(upload_reference_key(*url), []).append(
                (comment_id, f"Comment by {nickname or 'guest'} on post #{post_id}")
            )
    template_rows = await db.execute(select(models.PostTemplate.id, models.PostTemplate.name, models.PostTemplate.body))
    for template_id, name, body in template_rows.all():
        for url in UPLOAD_URL_RE.findall(body or ""):
            refs.setdefault(upload_reference_key(*url), []).append((template_id, f"Template: {name}"))
    post_revision_rows = await db.execute(
        select(
            models.PostRevision.id,
            models.PostRevision.title,
            models.PostRevision.content,
            models.PostRevision.cover_image,
        )
    )
    for revision_id, title, content, cover_image in post_revision_rows.all():
        joined = " ".join(text for text in (content, cover_image) if text)
        for url in UPLOAD_URL_RE.findall(joined):
            refs.setdefault(upload_reference_key(*url), []).append((revision_id, f"Post revision: {title}"))
    page_revision_rows = await db.execute(
        select(models.PageRevision.id, models.PageRevision.title, models.PageRevision.content)
    )
    for revision_id, title, content in page_revision_rows.all():
        for url in UPLOAD_URL_RE.findall(content or ""):
            refs.setdefault(upload_reference_key(*url), []).append((revision_id, f"Page revision: {title}"))
    return refs


async def get_upload_references(db: AsyncSession) -> dict[str, list[tuple[int, str]]]:
    """Cached media-library reference map.

    The listing used to run the full collect_upload_references scan — a regex
    pass streaming every post's stored markdown — for EACH list render, filename
    search, and page turn. The map is stable between post writes, so serve it
    from a short-TTL cache: 30s as a safety net, and every post write already
    clears it via clear_posts_list_cache (content/cover_image are its sources).
    Display-only decoration — the delete/batch-delete guards probe the DB live
    through referencing_posts, so a transiently stale badge can never bypass
    the reference check. The cached value is read-only to callers (built once,
    consumed via .get), so sharing the dict across requests is safe.
    """
    token = await shared_cache.version("upload_refs")
    cached = await shared_cache.get("upload_refs", "all")
    if cached is not None:
        return cached
    refs = await collect_upload_references(db)
    await shared_cache.set_value("upload_refs", "all", refs, expected_version=token)
    return refs


async def referencing_posts(db: AsyncSession, url: str) -> list[tuple[int, str]]:
    """Posts or static pages whose content/cover embeds ``url`` (targeted, bounded).

    The delete guards used to share the media-listing scan
    (``collect_upload_references``) — a regex pass over EVERY post's stored
    markdown, run just to check one file (single delete) or a handful (batch).
    On a big content table each delete action paid the same O(total content)
    cost as the whole listing. A delete only cares about its own URL(s), so a
    targeted contains() probe streams just the matching rows instead of
    loading every body into Python. Every caller validates the URL against the
    exact upload shape (4-digit year / zero-padded month / uuid.ext), so it
    cannot contain LIKE wildcards and needs no escaping.
    """
    probe = upload_reference_key_from_url(url)
    post_rows = await db.execute(
        select(models.Post.id, models.Post.title).filter(
            or_(
                models.Post.content.contains(probe),
                models.Post.cover_image.contains(probe),
            )
        )
    )
    page_rows = await db.execute(select(models.Page.id, models.Page.title).filter(models.Page.content.contains(probe)))
    comment_rows = await db.execute(
        select(models.Comment.id, models.Comment.post_id, models.Comment.nickname).filter(
            models.Comment.content.contains(probe)
        )
    )
    template_rows = await db.execute(
        select(models.PostTemplate.id, models.PostTemplate.name).filter(models.PostTemplate.body.contains(probe))
    )
    post_revision_rows = await db.execute(
        select(models.PostRevision.id, models.PostRevision.title).filter(
            or_(
                models.PostRevision.content.contains(probe),
                models.PostRevision.cover_image.contains(probe),
            )
        )
    )
    page_revision_rows = await db.execute(
        select(models.PageRevision.id, models.PageRevision.title).filter(models.PageRevision.content.contains(probe))
    )
    return (
        [(post_id, title) for post_id, title in post_rows.all()]
        + [(page_id, title) for page_id, title in page_rows.all()]
        + [
            (comment_id, f"Comment by {nickname or 'guest'} on post #{post_id}")
            for comment_id, post_id, nickname in comment_rows.all()
        ]
        + [(template_id, f"Template: {name}") for template_id, name in template_rows.all()]
        + [(revision_id, f"Post revision: {title}") for revision_id, title in post_revision_rows.all()]
        + [(revision_id, f"Page revision: {title}") for revision_id, title in page_revision_rows.all()]
    )


async def referencing_posts_batch(db: AsyncSession, urls: list[str]) -> dict[str, list[tuple[int, str]]]:
    """One targeted query per table for a bounded batch of upload URLs (no per-URL N+1)."""
    if not urls:
        return {}
    probes = {url: upload_reference_key_from_url(url) for url in urls}
    probe_values = list(dict.fromkeys(probes.values()))
    conditions = [
        or_(models.Post.content.contains(probe), models.Post.cover_image.contains(probe)) for probe in probe_values
    ]
    result = await db.execute(
        select(models.Post.id, models.Post.title, models.Post.content, models.Post.cover_image).where(or_(*conditions))
    )
    referenced: dict[str, list[tuple[int, str]]] = {}
    for post_id, title, content, cover_image in result.all():
        joined = " ".join(text for text in (content, cover_image) if text)
        for url, probe in probes.items():
            if probe in joined:
                referenced.setdefault(url, []).append((post_id, title))
    page_conditions = [models.Page.content.contains(probe) for probe in probe_values]
    page_result = await db.execute(
        select(models.Page.id, models.Page.title, models.Page.content).where(or_(*page_conditions))
    )
    for page_id, title, content in page_result.all():
        for url, probe in probes.items():
            if probe in (content or ""):
                referenced.setdefault(url, []).append((page_id, title))
    comment_conditions = [models.Comment.content.contains(probe) for probe in probe_values]
    comment_result = await db.execute(
        select(
            models.Comment.id,
            models.Comment.post_id,
            models.Comment.nickname,
            models.Comment.content,
        ).where(or_(*comment_conditions))
    )
    for comment_id, post_id, nickname, content in comment_result.all():
        for url, probe in probes.items():
            if probe in (content or ""):
                referenced.setdefault(url, []).append(
                    (comment_id, f"Comment by {nickname or 'guest'} on post #{post_id}")
                )
    template_conditions = [models.PostTemplate.body.contains(probe) for probe in probe_values]
    template_result = await db.execute(
        select(models.PostTemplate.id, models.PostTemplate.name, models.PostTemplate.body).where(
            or_(*template_conditions)
        )
    )
    for template_id, name, body in template_result.all():
        for url, probe in probes.items():
            if probe in (body or ""):
                referenced.setdefault(url, []).append((template_id, f"Template: {name}"))
    post_revision_conditions = [
        or_(
            models.PostRevision.content.contains(probe),
            models.PostRevision.cover_image.contains(probe),
        )
        for probe in probe_values
    ]
    post_revision_result = await db.execute(
        select(
            models.PostRevision.id,
            models.PostRevision.title,
            models.PostRevision.content,
            models.PostRevision.cover_image,
        ).where(or_(*post_revision_conditions))
    )
    for revision_id, title, content, cover_image in post_revision_result.all():
        joined = " ".join(text for text in (content, cover_image) if text)
        for url, probe in probes.items():
            if probe in joined:
                referenced.setdefault(url, []).append((revision_id, f"Post revision: {title}"))
    page_revision_conditions = [models.PageRevision.content.contains(probe) for probe in probe_values]
    page_revision_result = await db.execute(
        select(models.PageRevision.id, models.PageRevision.title, models.PageRevision.content).where(
            or_(*page_revision_conditions)
        )
    )
    for revision_id, title, content in page_revision_result.all():
        for url, probe in probes.items():
            if probe in (content or ""):
                referenced.setdefault(url, []).append((revision_id, f"Page revision: {title}"))
    return referenced


async def referenced_upload_urls(db: AsyncSession) -> set[str]:
    """Every upload URL referenced by post content/cover or page content.

    Cleanup uses the same reference sources as the content-health audit so a
    page-embedded image is never swept up as unreferenced.
    """
    referenced: set[str] = set()
    post_rows = (await db.execute(select(models.Post.content, models.Post.cover_image))).all()
    for content, cover_image in post_rows:
        joined = " ".join(text for text in (content, cover_image) if text)
        for year, month, filename in UPLOAD_URL_RE.findall(joined):
            referenced.add(upload_reference_key(year, month, filename))
    page_rows = (await db.execute(select(models.Page.content))).all()
    for (content,) in page_rows:
        if not content:
            continue
        for year, month, filename in UPLOAD_URL_RE.findall(content):
            referenced.add(upload_reference_key(year, month, filename))
    comment_rows = (await db.execute(select(models.Comment.content))).all()
    for (content,) in comment_rows:
        if not content:
            continue
        for year, month, filename in UPLOAD_URL_RE.findall(content):
            referenced.add(upload_reference_key(year, month, filename))
    template_rows = (await db.execute(select(models.PostTemplate.body))).all()
    for (body,) in template_rows:
        if not body:
            continue
        for year, month, filename in UPLOAD_URL_RE.findall(body):
            referenced.add(upload_reference_key(year, month, filename))
    post_revision_rows = (await db.execute(select(models.PostRevision.content, models.PostRevision.cover_image))).all()
    for content, cover_image in post_revision_rows:
        joined = " ".join(text for text in (content, cover_image) if text)
        for year, month, filename in UPLOAD_URL_RE.findall(joined):
            referenced.add(upload_reference_key(year, month, filename))
    page_revision_rows = (await db.execute(select(models.PageRevision.content))).all()
    for (content,) in page_revision_rows:
        if not content:
            continue
        for year, month, filename in UPLOAD_URL_RE.findall(content):
            referenced.add(upload_reference_key(year, month, filename))
    return referenced


async def list_metadata_by_urls(db: AsyncSession, urls: list[str]) -> dict[str, tuple[str, str]]:
    if not urls:
        return {}
    result = await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url.in_(urls)))
    return {row.url: (row.alt_text, row.caption) for row in result.scalars()}


async def get_metadata(db: AsyncSession, url: str) -> tuple[str, str]:
    """Stored (alt_text, caption) for one upload URL, empty when absent."""
    row = (await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url == url))).scalars().first()
    if row is None:
        return "", ""
    return row.alt_text, row.caption


async def update_metadata(
    db: AsyncSession,
    url: str,
    *,
    fields_set: set[str],
    alt_text: str | None,
    caption: str | None,
) -> tuple[str, str]:
    """Apply a partial metadata update and return the stored values.

    Omitted fields keep their stored value; trimmed empty text clears a field.
    A row with both fields blank is removed so the table only holds metadata.
    """
    row = (await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url == url))).scalars().first()
    if not fields_set:
        if row is None:
            return "", ""
        return row.alt_text, row.caption
    new_alt_text = row.alt_text if row is not None else ""
    new_caption = row.caption if row is not None else ""
    if "alt_text" in fields_set:
        new_alt_text = alt_text or ""
    if "caption" in fields_set:
        new_caption = caption or ""
    if not new_alt_text and not new_caption:
        if row is not None:
            await db.delete(row)
            await db.commit()
        return "", ""
    if row is None:
        db.add(models.MediaMetadata(url=url, alt_text=new_alt_text, caption=new_caption))
    else:
        row.alt_text = new_alt_text
        row.caption = new_caption
    await db.commit()
    return new_alt_text, new_caption


async def delete_uploaded_metadata(
    db: AsyncSession,
    *,
    url: str,
    current_user: auth.User | None,
    year: str,
    month: str,
    filename: str,
) -> None:
    await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url == url))
    await db.commit()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_MEDIA_DELETE,
        url,
        {"year": year, "month": month, "filename": filename},
    )


async def batch_delete_uploaded_metadata(
    db: AsyncSession,
    *,
    urls: list[str],
    deleted_urls: list[str],
    current_user: auth.User | None,
) -> None:
    await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url.in_(urls)))
    if deleted_urls:
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_MEDIA_BATCH_DELETE,
            ", ".join(deleted_urls),
            {"deleted": len(deleted_urls), "urls": deleted_urls},
            commit=False,
        )
    await db.commit()


async def cleanup_uploaded_metadata(
    db: AsyncSession,
    *,
    deleted_urls: list[str],
    summary: str,
    current_user: auth.User | None,
) -> None:
    if deleted_urls:
        await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url.in_(deleted_urls)))
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_MEDIA_CLEANUP,
        summary or "no unreferenced media files",
        {"deleted": len(deleted_urls), "urls": deleted_urls},
        commit=False,
    )
    await db.commit()
