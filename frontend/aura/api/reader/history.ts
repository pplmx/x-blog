import { readerAuthHeaders } from "../auth";
import type { PostList } from "../contracts/shared";
import { command, query } from "../transport";
import type { Schema } from "../generated";

export type ReaderHistoryListResponse = Schema<"ReadingHistoryListResponse">;

export type ReaderHistoryStats = Schema<"ReadingStatsResponse">;

/** A signed-in reader's progress through a series (from their history). */
export type SeriesProgress = Schema<"SeriesProgressResponse">;

/** Result of recording one post view / resume position. */
export type RecordHistoryResult = Schema<"RecordHistoryResponse">;

/** Server-backed reading history list, newest-first (requires reader token). */
export function getReaderHistory(
	page = 1,
	limit = 50,
	q?: string,
): Promise<ReaderHistoryListResponse> {
	return command<ReaderHistoryListResponse>("/api/reader/me/history", {
		query: { page, limit, q: q?.trim() || undefined },
		headers: readerAuthHeaders(),
	});
}

/** Record a view/resume offset (imperative `$fetch` seam; `scrollPosition=0` clears). */
export function recordReaderHistory(
	postId: number,
	scrollPosition?: number,
	scrollFraction?: number,
): Promise<RecordHistoryResult> {
	const body =
		scrollPosition !== undefined
			? {
					scroll_position: scrollPosition,
					...(scrollFraction !== undefined ? { scroll_fraction: scrollFraction } : {}),
				}
			: undefined;
	return command<RecordHistoryResult>(`/api/reader/me/history/${postId}`, {
		method: "POST",
		headers: readerAuthHeaders(),
		body,
		// Fire-and-forget: the reader often leaves a post page immediately,
		// so keep the request alive across navigation instead of letting the
		// browser cancel it (a reload/back wipes an un-flushed record).
		keepalive: true,
	});
}

/** The reader's saved resume offset for a post, if any. */
export function getReaderReadingPosition(
	postId: number,
): Promise<Schema<"ReadingPositionResponse">> {
	return command<Schema<"ReadingPositionResponse">>(`/api/reader/me/history/${postId}`, {
		headers: readerAuthHeaders(),
	});
}

/**
 * The reader's posts with a saved resume position, newest-first — the cross-device "Continue reading" trail for the home page. The
 * home row was localStorage-only, invisible to a signed-in reader on
 * a NEW device; this surfaces the server trail outside
 * /history. Imperative seam — a lifecycle-hook loader must never run a useFetch
 * query.
 */
export function getReaderInProgress(limit = 6): Promise<ReaderHistoryListResponse> {
	return command<ReaderHistoryListResponse>("/api/reader/me/history/in-progress", {
		query: { limit },
		headers: readerAuthHeaders(),
	});
}

/**
 * Reader reading-summary stats derived from their history (requires reader token).
 *
 * ``tz`` (optional) is the browser's IANA timezone id, e.g.
 * ``Asia/Shanghai``. The backend buckets the streak and 52-week heatmap to the
 * reader's own calendar when it is sent — without it the two aggregate in UTC
 * and silently disagree with a non-UTC reader's wall clock.
 */
export function getReaderHistoryStats(tz?: string): Promise<ReaderHistoryStats> {
	return command<ReaderHistoryStats>("/api/reader/me/history/stats", {
		query: { tz: tz?.trim() || undefined },
		headers: readerAuthHeaders(),
	});
}

export type ReaderHistoryInsights = Schema<"ReadingInsightsResponse">;

export type ReaderYearReview = Schema<"YearReviewResponse">;

/**
 * Private calendar-year reading review. Sends the browser timezone so year
 * boundaries align to the reader's local calendar; omitted → UTC.
 */
export function getReaderYearReview(year?: number, tz?: string): Promise<ReaderYearReview> {
	return command<ReaderYearReview>("/api/reader/me/year-review", {
		query: { year, tz: tz?.trim() || undefined },
		headers: readerAuthHeaders(),
	});
}

export type ReaderMonthReview = Schema<"MonthReviewResponse">;

/**
 * Private calendar-month reading review. Sends the browser timezone so month
 * boundaries align to the reader's local calendar; omitted → UTC.
 */
export function getReaderMonthReview(
	year?: number,
	month?: number,
	tz?: string,
): Promise<ReaderMonthReview> {
	return command<ReaderMonthReview>("/api/reader/me/month-review", {
		query: { year, month, tz: tz?.trim() || undefined },
		headers: readerAuthHeaders(),
	});
}

/** Aggregated reading insights — what and how much the reader has read
 * distinct publicly-visible posts all-time and in the
 *  trailing 30 days, plus the most-read categories. Complements the
 *  streak/heatmap stats with the content shape. Requires reader token. */
export function getReaderHistoryInsights(): Promise<ReaderHistoryInsights> {
	return command<ReaderHistoryInsights>("/api/reader/me/history/insights", {
		headers: readerAuthHeaders(),
	});
}

/** Clear the reader's entire reading history (requires reader token). */
export function clearReaderHistory(): Promise<null> {
	return command<null>("/api/reader/me/history", {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** One device-local read to merge into the server history. */
export type HistoryImportItem = Schema<"HistoryImportItem">;

export type HistoryImportResult = Schema<"HistoryImportResponse">;

/**
 * Merge the on-device reading trail into the server history.
 *
 * Guests record reads to localStorage; after sign-in the history source is the
 * server trail, so the device records silently vanish unless migrated. The
 * backend merges by post slug — idempotent, preserves each record's original
 * read instant, and only ever imports publicly visible posts. Requires the
 * reader token; the global cache middleware defaults it to no-store.
 */
export function importReaderHistory(items: HistoryImportItem[]): Promise<HistoryImportResult> {
	return command<HistoryImportResult>("/api/reader/me/history/import", {
		method: "POST",
		headers: readerAuthHeaders(),
		body: { items },
	});
}

/**
 * Personalized "Recommended for you" list.
 * Returns posts scored from the signed-in reader's history/bookmark affinity.
 */
export function useReaderRecommendations(limit = 6) {
	return query<PostList[]>("/api/reader/me/recommendations", {
		query: { limit },
		headers: readerAuthHeaders(),
		server: false,
	});
}

/**
 * Imperative "Recommended for you" list (home page onMounted loader) — the
 * imperative seam; see getReaderSeriesProgress for why lifecycle-hook loaders
 * must never run a useFetch query.
 */
export function getReaderRecommendations(limit = 6): Promise<PostList[]> {
	return command<PostList[]>("/api/reader/me/recommendations", {
		query: { limit },
		headers: readerAuthHeaders(),
	});
}

/** Reactive per-series progress read from the signed-in reader's history. */
export function useReaderSeriesProgress(slug: string) {
	return query<SeriesProgress>(`/api/reader/me/series/${slug}/progress`, {
		headers: readerAuthHeaders(),
		server: false,
	});
}

/**
 * Imperative per-series progress ($fetch seam, see getReaderSeriesFollows): a
 * lifecycle-hook loader must never run a useFetch query, which silently never
 * sends outside an async-setup context.
 */
export function getReaderSeriesProgress(slug: string): Promise<SeriesProgress> {
	return command<SeriesProgress>(`/api/reader/me/series/${slug}/progress`, {
		headers: readerAuthHeaders(),
	});
}
