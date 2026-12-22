/**
 * Cloud bookmark folders.
 *
 * Thin client wrapper over the reader bookmark-folder API: create/rename/
 * delete folders, load them with their saved-post counts, and file a
 * bookmarked post into (or out of) a folder. Server-backed only — folders are
 * a signed-in reader feature (guests keep the flat local bookmark list).
 */

import { ref } from "vue";
import {
	assignBookmarkFolder,
	type BookmarkFolder,
	createReaderBookmarkFolder,
	deleteReaderBookmarkFolder,
	getReaderBookmarkFolders,
	renameReaderBookmarkFolder,
	setReaderBookmarkFolderVisibility,
} from "~~/api/reader/bookmarks";

export function useBookmarkFolders() {
	const folders = ref<BookmarkFolder[]>([]);
	const loading = ref(false);

	async function load(): Promise<void> {
		loading.value = true;
		try {
			const res = await getReaderBookmarkFolders();
			folders.value = res.items ?? [];
		} catch {
			// Keep last-known list on transient failure.
		} finally {
			loading.value = false;
		}
	}

	async function create(name: string): Promise<boolean> {
		try {
			await createReaderBookmarkFolder(name);
			await load();
			return true;
		} catch {
			return false;
		}
	}

	async function rename(folderId: number, name: string): Promise<boolean> {
		try {
			await renameReaderBookmarkFolder(folderId, name);
			await load();
			return true;
		} catch {
			return false;
		}
	}

	async function remove(folderId: number): Promise<boolean> {
		try {
			await deleteReaderBookmarkFolder(folderId);
			await load();
			return true;
		} catch {
			// Keep the folder list unchanged on failure and let the caller
			// surface it — a silent "best effort" delete hid an offline failure
			// while the page had already dropped the filter (deep-dive finding).
			return false;
		}
	}

	/** Publish or unpublish a folder as a public reading list. */
	async function setVisibility(folderId: number, isPublic: boolean): Promise<boolean> {
		try {
			await setReaderBookmarkFolderVisibility(folderId, isPublic);
			await load();
			return true;
		} catch {
			return false;
		}
	}

	/**
	 * Assign a bookmarked post to a folder (folderId null clears it); reload
	 * counts. Returns false on failure so the caller can roll back an optimistic
	 * local update — a swallowed failure left the page showing a folder the
	 * server never persisted (deep-dive finding).
	 */
	async function assign(postId: number, folderId: number | null): Promise<boolean> {
		try {
			await assignBookmarkFolder(postId, folderId);
			await load();
			return true;
		} catch {
			return false;
		}
	}

	return { folders, loading, load, create, rename, remove, assign, setVisibility };
}
