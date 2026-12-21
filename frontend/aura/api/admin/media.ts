import type { Ref } from "vue";
import { computed, ref } from "vue";
import { adminAuthHeaders } from "../auth";
import type {
	MediaMetadata,
	MediaMetadataUpdate,
	UploadFileInfo,
	UploadListResponse,
} from "../contracts/media";
import type { Schema } from "../generated";
import { command, query, withQuery } from "../transport";

/** Admin media library listing (reactive; newest first).
 *
 * `page` and `q` accept refs: the listing path is computed from their values so
 * editing either (pagination click, debounced search box) auto-refetches via
 * useFetch's path watching. `q` narrows by filename substring (case-insensitive,
 * backend) — empty is omitted so an unfiltered call stays q-free.
 */
export function useAdminMedia(
	page: Ref<number> | number = 1,
	pageSize = 60,
	q?: Ref<string>,
	options: { immediate?: boolean } = {},
) {
	const pageRef = typeof page === "number" ? ref(page) : page;
	const qRef = q ?? ref("");
	const path = computed(() =>
		withQuery("/api/upload/files", {
			page: pageRef.value,
			page_size: pageSize,
			q: qRef.value.trim() || undefined,
		}),
	);
	return query<UploadListResponse>(path, {
		headers: adminAuthHeaders(),
		server: false,
		// The media-picker modal passes immediate:false and refreshes on open —
		// an always-mounted picker must not fetch its 60-row list on every editor
		// page load before it is ever opened.
		...options,
	});
}

// `/static/uploads/YYYY/MM/<uuid>.<ext>` — the canonical delete path is derived
// from the URL, not from the unpacked ints: month is zero-padded in the storage
// dir (2026/08/...) while the API surfaces `month` as an int (8), so a URL like
// 2026/8/... would 400 the backend's strict path regex (e2e caught it).
const UPLOAD_URL_RE = /^\/static\/uploads\/(\d{4})\/(\d{2})\/([0-9a-f-]{36}\.[a-z]+)$/;

function uploadPathParts(urlOrItem: UploadFileInfo | string): [string, string, string] {
	const url = typeof urlOrItem === "string" ? urlOrItem : urlOrItem.url;
	const match = UPLOAD_URL_RE.exec(url);
	if (!match) {
		throw new Error(`Invalid upload URL: ${url}`);
	}
	const [, year, month, filename] = match;
	if (!year || !month || !filename) {
		throw new Error(`Invalid upload URL: ${url}`);
	}
	return [year, month, filename];
}

/** Read alt text and caption for one existing managed upload original. */
export function getAdminMediaMetadata(urlOrItem: UploadFileInfo | string): Promise<MediaMetadata> {
	let parts: [string, string, string];
	try {
		parts = uploadPathParts(urlOrItem);
	} catch (error) {
		return Promise.reject(error);
	}
	const [year, month, filename] = parts;
	return command<MediaMetadata>(`/api/upload/files/${year}/${month}/${filename}/metadata`, {
		headers: adminAuthHeaders(),
	});
}

/** Save alt text and caption for one existing managed upload original. */
export function updateAdminMediaMetadata(
	urlOrItem: UploadFileInfo | string,
	metadata: MediaMetadataUpdate,
): Promise<MediaMetadata> {
	let parts: [string, string, string];
	try {
		parts = uploadPathParts(urlOrItem);
	} catch (error) {
		return Promise.reject(error);
	}
	const [year, month, filename] = parts;
	return command<MediaMetadata>(`/api/upload/files/${year}/${month}/${filename}/metadata`, {
		method: "PUT",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: metadata,
	});
}

/** Delete one uploaded image and every derivative stored beside it.
 * Rejects with 409 while posts still embed the original. */
export function deleteAdminMediaFile(urlOrItem: UploadFileInfo | string): Promise<void> {
	let parts: [string, string, string];
	try {
		parts = uploadPathParts(urlOrItem);
	} catch (error) {
		return Promise.reject(error);
	}
	const [year, month, filename] = parts;
	return command<void>(`/api/upload/files/${year}/${month}/${filename}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/**
 * Delete many uploaded images and all of their derivatives at once (media
 * bulk delete). The backend is fail-closed: if any listed URL is still
 * referenced by a post it 409s the whole batch before deleting anything. Only
 * unreferenced cards are selectable in the UI, so a real batch is always
 * clean — but referenced URLs stay a valid defensive 409.
 */
export function batchDeleteAdminMediaFiles(
	urls: string[],
): Promise<Schema<"UploadBatchDeleteResponse">> {
	return command<Schema<"UploadBatchDeleteResponse">>("/api/upload/files/batch-delete", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { urls },
	});
}
