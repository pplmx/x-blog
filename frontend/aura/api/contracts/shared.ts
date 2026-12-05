/**
 * Shared API payload types.
 *
 * These are derived from the backend's generated OpenAPI schema
 * (`api/generated/schema.d.ts`, produced by `pnpm gen:api`) so a backend model
 * change surfaces as a frontend type error instead of silent drift. UI-only
 * types (filters, view state) stay hand-written.
 */

import type { Schema } from "../generated";

export type PaginationInfo = Schema<"PaginationMeta">;

/** Lightweight series reference embedded in a post payload. */
export type SeriesBrief = Schema<"SeriesBrief">;

/** A post's public author: id, pen name, and optional avatar. */
export type AuthorBrief = Schema<"AuthorBrief">;

/** A public author archive header: the slim byline plus a bio. */
export type AuthorArchive = Schema<"AuthorArchive">;

export type PostList = Schema<"PostList">;

export type PostListResponse = Schema<"PostListResponse">;

export type Category = Schema<"Category">;

export type Tag = Schema<"Tag">;

/**
 * A public comment. The backend's admin `Comment` also carries email/IP; the
 * public surface uses `CommentPublic` and must never expose those fields.
 */
export type Comment = Schema<"CommentPublic">;
