import { command } from "../transport";
import type { Schema } from "../generated";

export type PublicReadingListSummary = Schema<"PublicReadingListSummary">;

export type PublicReadingListsResponse = Schema<"PublicReadingListsResponse">;

export type PublicReadingListPage = Schema<"PublicReadingListPage">;

/**
 * A reader's explicitly published reading lists (GET /api/readers/{id}/lists).
 * Public like the reader profile; folders stay private until opted in.
 */
export function getReaderPublicLists(readerId: number): Promise<PublicReadingListsResponse> {
	return command<PublicReadingListsResponse>(`/api/readers/${readerId}/lists`);
}

/**
 * One public reading list with its publicly-visible posts
 * (GET /api/reading-lists/{folderId}). Private/missing/unknown-owner all 404.
 */
export function getPublicReadingList(
	folderId: number,
	page = 1,
	limit = 20,
): Promise<PublicReadingListPage> {
	return command<PublicReadingListPage>(`/api/reading-lists/${folderId}`, {
		query: { page, limit },
	});
}
