# Media derivatives

Uploaded local raster images keep their canonical original at
`/static/uploads/YYYY/MM/<uuid>.<ext>` and gain width-bounded WebP and AVIF
derivatives stored beside it. Existing post/markdown references to the
original URL stay valid; the media API returns both the original dimensions
and the available derivative metadata.

## Storage and API contract

- **Originals** are unchanged: same upload URL, same extension, same bytes
  (the existing same-format ingest optimization still applies).
- **Derivative names** are deterministic and cannot collide with originals:
  `<uuid>-w<width>.<webp|avif>` (for example
  `0f7c...-w960.webp`). The original name contract is `<uuid>.<ext>`, so a
  derivative never matches an original filename.
- **Widths** are the fixed responsive targets `480`, `960`, and `1600`, limited
  to targets at or below the source width — images are never upscaled.
- **Animated images** (including animated GIF/WebP) and files whose
  derivatives fail to encode keep the working original and produce no
  corrupt/partial derivative files. Derivative writes are atomic; upload
  itself never fails because of derivative generation.
- **Deletion** (single and batch) removes the original and every derivative
  stored beside it. The existing 409 reference guard still blocks deleting an
  original embedded in a post's content/cover image or a static page's content;
  batch delete is fail-closed, so one referenced image rejects the whole batch before any file
  (original or derivative) is removed. The admin library's confirm messages
  state that originals and their variants are both removed.
- **API fields**: `POST /api/upload` returns `url`, `width`, `height`, and
  `derivatives`; each `UploadFileInfo` in `GET /api/upload/files` exposes the
  same `width`/`height` plus:
    - `size` — original file bytes; `total_size` — original + all its
      derivatives;
    - `derivatives` — one entry per stored variant with `url`, `format`
      (`webp`/`avif`), `width`, `height`, and `size`;
    - `available_widths` — sorted unique derivative widths (for example
      `[480, 960]`), and `available_formats` — sorted unique formats (`avif`,
      `webp`); both are empty when the original has no variants.
- **Library-wide storage**: `GET /api/upload/files` returns
  `total_storage_bytes`, the sum of every original plus its stored derivatives
  across the media library. It is independent of `q` and pagination. The
  listing walks only `static/uploads/YYYY/MM/` (never `static/avatars/` or
  malformed/unrelated directories), ignores hidden files and atomic-write temp
  files, never lists derivatives as separate items, and keeps the existing
  reference/`referenced` status from the cached post/page scan. The admin media
  page shows each item's original size, variant widths/formats and per-variant
  sizes, per-item total, and the library-wide total, with missing/unreadable
  metadata degrading to an em dash or "original only".
- **Metadata source**: dimensions, derivatives, and storage totals are derived
  from the files beside the original (no database migration).

## Rendered Markdown

Read payloads that carry Markdown bodies (`/api/posts/{slug}`,
`/api/pages/{slug}`, previews and admin post details) include an
`image_metadata` map keyed by the canonical original upload URL. The frontend
renderer uses it to emit `<picture>` AVIF/WebP `srcset` sources with `sizes`
matched to the article column while keeping the original URL as the `<img>`
fallback and lightbox target. Only derivatives listed by the backend are
advertised, so missing/deleted derivatives and external URLs fall back to the
original image without broken candidates. Width/height attributes come from
the explicit `?w=&h=` markup when present, otherwise from the original file's
dimensions. Feeds keep the original image URL (absolutized against `SITE_URL`)
and never emit `srcset`; print and preview pages share the same renderer.

## Backfill command

Existing uploads can be backfilled idempotently with the filesystem-only CLI:

```bash
# local development
just media-backfill
# or directly, with an explicit uploads root:
cd backend/nova && uv run python scripts/backfill_image_derivatives.py --root /path/to/static/uploads
# Compose deployment (the container owns /app/static/uploads):
docker compose exec -T backend python scripts/backfill_image_derivatives.py
```

The command walks the uploads tree, skips existing derivative variants, leaves
originals untouched, and continues past corrupt/non-image files. It prints a
JSON report `{"created": n, "skipped": n, "failed": n}`:

- `created` — derivative files newly written;
- `skipped` — derivative files already present, plus animated or
  narrower-than-target originals skipped as a whole;
- `failed` — unreadable/corrupt sources or individual variants that failed to
  encode/write.

It exits 0 even when `failed > 0` so a cron/deploy step can log the report
without treating partial failures as a crashed job. Upload archives (`tar` of
`static/uploads`, see [deployment-oracle.md](./deployment-oracle.md)) include
originals and derivatives together; the portable admin media archive
(`GET /api/admin/backup/media`, see [backup.md](./backup.md)) includes both too,
and restored archives missing derivatives can reuse this backfill command.
