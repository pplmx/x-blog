import { readerAuthHeaders } from "../auth";
import { command } from "../transport";
import type { Schema } from "../generated";

export type ReaderSavedSearch = Schema<"SavedSearchItem">;

export type ReaderSavedSearchListResponse = Schema<"SavedSearchListResponse">;

export type ReaderSavedSearchCreate = Schema<"SavedSearchCreate">;

/** List the signed-in reader's saved post-search filters. */
export function getReaderSavedSearches(): Promise<ReaderSavedSearchListResponse> {
	return command<ReaderSavedSearchListResponse>("/api/reader/me/saved-searches", {
		headers: readerAuthHeaders(),
	});
}

/** Persist the current search filters under a reader-chosen name. */
export function createReaderSavedSearch(
	payload: ReaderSavedSearchCreate,
): Promise<ReaderSavedSearch> {
	return command<ReaderSavedSearch>("/api/reader/me/saved-searches", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: payload,
	});
}

/** Toggle new-post alerts for one saved search. */
export function setReaderSavedSearchNotify(
	searchId: number,
	notify: boolean,
): Promise<ReaderSavedSearch> {
	return command<ReaderSavedSearch>(`/api/reader/me/saved-searches/${searchId}`, {
		method: "PATCH",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { notify },
	});
}

/** Delete one saved search (idempotent). */
export function deleteReaderSavedSearch(searchId: number): Promise<null> {
	return command<null>(`/api/reader/me/saved-searches/${searchId}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}
