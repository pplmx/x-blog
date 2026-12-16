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
  original embedded in a post's content or cover image.
- **API fields**: `POST /api/upload` returns `url`, `width`, `height`, and
  `derivatives`; each `UploadFileInfo` in `GET /api/upload/files` exposes the
  same `width`/`height` plus `derivatives`. Every derivative entry carries
  `url`, `format` (`webp`/`avif`), `width`, `height`, and `size`. Metadata is
  derived from the files beside the original (no database migration), and
  derivative files are never listed as separate media-library items.

## Backfill command

Existing uploads can be backfilled idempotently with the filesystem-only CLI:

```bash
just media-backfill
# or directly, with an explicit uploads root:
cd backend/nova && uv run python scripts/backfill_image_derivatives.py --root /app/static/uploads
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
originals and derivatives together.
