<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { formatPostDate } from "~~/composables/apiDate";
import { useBookmarkFolders } from "~~/composables/useBookmarkFolders";
import { useClipboardCopy } from "~~/composables/useClipboardCopy";
import { useBookmarkSync } from "~~/composables/useBookmarkSync";
import { type Bookmark, useBookmarks } from "~~/composables/useBookmarks";
import { useOfflineBookmarks } from "~~/composables/useOfflineBookmarks";
import { useOfflineSearchIndex } from "~~/composables/useOfflineSearchIndex";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const { bookmarks, bookmarkCount, toReadCount, doneCount } = useBookmarks();
const { add, remove, setDone, clearAll, mergeLocalToCloud, syncing, syncIssue, clearSyncIssue } =
	useBookmarkSync();
const {
	folders,
	load: loadFolders,
	create: createFolder,
	rename: renameFolder,
	remove: removeFolder,
	assign: assignFolder,
	setVisibility: setFolderVisibility,
} = useBookmarkFolders();
const { copiedKey, copy } = useClipboardCopy();

// Offline reading (PWA slice): allows a signed-in reader to read their saved
// posts with no connection. `refreshOfflineStatus` keeps `isAvailable` in
// sync with the SW's bookmarks cache so each row can render an "available
// offline" badge; `precache`/`prune` tell the SW to fetch-and-cache (or drop)
// saved posts.
const { offlineSlugs, isAvailable, applyOfflineAvailability, precache, prune } =
	useOfflineBookmarks();
// Full-text search over the bookmarked posts already stored in Cache Storage.
// Indexing is entirely client-side: it rebuilds when the saved set or the
// offline cache changes and never makes a network request.
const {
	refresh: refreshOfflineIndex,
	refreshWithAvailability: refreshOfflineWithAvailability,
	matches: matchesOfflineText,
	snippet: offlineMatchSnippet,
} = useOfflineSearchIndex();

useSeo(() => ({
	title: t("bookmarks.seoTitle"),
	description: t("bookmarks.seoDesc"),
	path: "/bookmarks",
	// Device-local list: a crawler's HTML is always the empty signed-out shell.
	noindex: true,
}));

// Folders are a signed-in (cloud) feature. Uses the reactive reader-auth
// singleton (not an ad-hoc localStorage read) so the folder UI and nav react
// to sign-out while the page is mounted — a plain `localStorage.getItem` in a
// computed never invalidates, leaving the bar and filter stale after logout
// (deep-dive finding).
const { isAuthenticated: signedIn } = useReaderAuth();

// Clear-all cloud failure: offline (or a dead session) leaves the
// server copy alive, and the next merge pulls those rows straight back — so a
// permanent-looking "cleared" state would be a lie. Flag it instead.
const clearFailed = ref(false);
// In-flight marker for the Clear-all action (disables the button + guards the
// handler against a second concurrent confirm — deep-dive finding).
const clearingAll = ref(false);

// Server-derived folder chips (f.count) would otherwise stay stale after a
// remove/undo/clear while the local-first list updates instantly — reload
// them a beat after the fire-and-forget cloud mirror settles so the (n) moves
// with the action.
let countRefreshTimer: ReturnType<typeof setTimeout> | undefined;
function refreshFolderCountsSoon() {
	if (!signedIn.value) return;
	if (countRefreshTimer) clearTimeout(countRefreshTimer);
	countRefreshTimer = setTimeout(() => void loadFolders(), 400);
}

async function handleClearAll() {
	// Single-flight the clear (deep-dive finding): a second confirm during a
	// slow DELETE would issue a concurrent duplicate cloud clear — benign but
	// unresponsive-feeling with no in-flight feedback. Disable + guard together
	// (like history.vue's clearHistory `clearing` flag).
	if (clearingAll.value) return;
	if (confirm(t("bookmarks.confirmClear"))) {
		// Capture the saved paths BEFORE clearing: clearAll wipes the shared
		// bookmarks ref, so the path list must be snapshotted first for the
		// offline-cache prune below.
		const pathsToPrune = bookmarks.value.map(postPath);
		// clearAll wipes the localStorage mirror AND the cloud copy when signed
		// in, so the clear actually sticks. The old clearBookmarks
		// only cleared local storage and the next cloud merge resurrected rows.
		clearingAll.value = true;
		clearFailed.value = false;
		try {
			const ok = await clearAll();
			if (!ok) clearFailed.value = true;
		} finally {
			clearingAll.value = false;
		}
		// Offline cache hygiene (same invariant as per-row remove): every now-
		// unsaved post's cached copy must drop so the reader's offline set
		// matches their (emptied) saved set — otherwise a cleared bookmark
		// would still read offline and stay in the badge-source cache.
		void prune(pathsToPrune);
		refreshFolderCountsSoon();
	}
}

// Row removal mirrors to the cloud; keep an undo stack so each recent removal
// stays recoverable while its own timer runs.
interface UndoEntry {
	bookmark: Bookmark;
	expiresAt: number;
}
const undoItems = ref<UndoEntry[]>([]);
let undoWatchTimer: ReturnType<typeof setInterval> | undefined;

// A saved post's cache lives under its public post URL. Kept as one helper so
// remove/undo/precache all build it identically.
function postPath(bookmark: Bookmark): string {
	return `/posts/${bookmark.slug}`;
}

function handleRemove(bookmark: Bookmark) {
	remove(bookmark.id);
	// Offline cache hygiene: as soon as a post is unsaved, prune its cached
	// copy so the reader's offline set matches their saved set (the "available
	// offline" badge follows automatically).
	void prune([postPath(bookmark)]);
	undoItems.value = undoItems.value.filter((e) => e.bookmark.id !== bookmark.id);
	undoItems.value.push({ bookmark, expiresAt: Date.now() + 6000 });
	ensureUndoSweeper();
	refreshFolderCountsSoon();
}

// A single shared sweeper prunes expired undo entries every beat, so each item
// keeps its own 6s window without a timer per row (and without a "newest
// removal resets older ones" bug). Started lazily on first removal and stopped
// once the stack empties (unmount hygiene: no leaked interval).
function ensureUndoSweeper() {
	if (undoWatchTimer || typeof window === "undefined") return;
	undoWatchTimer = setInterval(() => {
		const now = Date.now();
		undoItems.value = undoItems.value.filter((e) => e.expiresAt > now);
		if (undoItems.value.length === 0) {
			stopUndoSweeper();
		}
	}, 1000);
}
function stopUndoSweeper() {
	if (undoWatchTimer) {
		clearInterval(undoWatchTimer);
		undoWatchTimer = undefined;
	}
}

async function undoRemove(id: number) {
	const entry = undoItems.value.find((e) => e.bookmark.id === id);
	if (!entry) return;
	const { bookmark: restored } = entry;
	// Drop the entry first so a re-click can't double-restore the same row, and
	// so the sweeper's expiry can't race the restore (the re-added row is no
	// longer a removal candidate).
	undoItems.value = undoItems.value.filter((e) => e.bookmark.id !== id);
	add(restored);
	// The undo re-PUTs the bookmark to the cloud (via add -> mirrorAdd), but
	// that PUT carries only the post id — a removed bookmark that lived in a
	// folder would come back UN-filed on the next cloud merge when the pull
	// re-adopts the server row. Re-apply the folder assignment explicitly so
	// the restored row keeps its folder across devices (deep-dive).
	if (restored.folder_id != null && signedIn.value) {
		// A failed re-assign (offline / dead session) must not be silent: the
		// bookmark returns locally with its folder chip, but the cloud row has
		// no folder and the next merge drops it — tell the reader so the
		// restored bookmark's folder isn't lost without a trace (deep-dive,
		// — every sibling folder action surfaces its failure).
		if (!(await assignFolder(restored.id, restored.folder_id))) {
			noteFolderActionFailure();
		}
	}
	// Re-precache the restored post so it's offline-available again right away
	// (the remove above already pruned it).
	void precache([postPath(restored)]);
	if (undoItems.value.length === 0) stopUndoSweeper();
	refreshFolderCountsSoon();
}

// Clear the sweeper so a delayed tick can't fire after unmount (same hygiene
// as the history page's debounce cleanup).
onUnmounted(() => {
	stopUndoSweeper();
	if (folderActionTimer) clearTimeout(folderActionTimer);
	if (countRefreshTimer) clearTimeout(countRefreshTimer);
	if (assignFailedTimer) clearTimeout(assignFailedTimer);
});

// When a signed-in reader opens the page, reconcile with the cloud: push any
// local-only bookmarks up and adopt the merged server list (other-device
// changes appear here). Safe while logged out — no-op.
//
// After the cloud merge settles, proactively cache the reader's saved posts for
// offline reading (PWA slice) and reflect which of them are actually available
// offline. This is the moment the saved set is authoritative, so it is the right
// place to warm the offline cache rather than doing it per-interaction.
let offlineIndexReady = false;
let offlineIndexSignature = "";
function currentOfflineSignature(): string {
	const slugs = bookmarks.value
		.map((bookmark) => bookmark.slug)
		.sort()
		.join(",");
	const available = [...offlineSlugs.value].sort().join(",");
	return `${slugs}|${available}`;
}

onMounted(async () => {
	// Folder counts load synchronously on mount for a signed-in reader (kept
	// before the merge await so the baseline is deterministic).
	if (signedIn.value) {
		void loadFolders();
	}
	// Reconcile with the cloud, then warm the offline copy of the (now merged)
	// saved set and reflect which posts are actually available offline. The
	// precache runs after the merge so the FULL saved set — not just local-only
	// rows — is what gets cached.
	await mergeLocalToCloud();
	if (signedIn.value) {
		// Await the SW ack when MessageChannel is available so the scan below
		// sees the freshly precached set instead of racing it.
		await precache(bookmarks.value.map(postPath));
	}
	const available = await refreshOfflineWithAvailability(bookmarks.value);
	applyOfflineAvailability(available);
	offlineIndexSignature = currentOfflineSignature();
	offlineIndexReady = true;
});

watch([offlineSlugs, () => bookmarks.value.map((bookmark) => bookmark.slug).join("|")], () => {
	if (!offlineIndexReady) return;
	const signature = currentOfflineSignature();
	if (signature === offlineIndexSignature) return;
	offlineIndexSignature = signature;
	void refreshOfflineIndex(bookmarks.value);
});

// --- Folders ------------------------------------------

const activeFolderId = ref<"all" | number>("all");
// Queue-state filter: "all" | "todo" (To-read) | "done".
// A saved post is either still in the To-read queue or already read / kept
// around — the reader marks it Done from the row's toggle.
const queueFilter = ref<"all" | "todo" | "done">("all");
const showManage = ref(false);
const visibilityBusyId = ref<number | null>(null);
// Folder create/rename/reassign failures surface here (deep-dive finding).
const folderActionFailed = ref(false);
let folderActionTimer: ReturnType<typeof setTimeout> | undefined;

// Keyword search: matches title, category, or tag names,
// case-insensitive, and composes with the active folder filter.
const searchQuery = ref("");
const searchText = computed(() => searchQuery.value.trim().toLowerCase());
const searching = computed(() => searchText.value !== "");

const filteredBookmarks = computed<Bookmark[]>(() => {
	const byFolder =
		activeFolderId.value === "all"
			? bookmarks.value
			: bookmarks.value.filter((b) => b.folder_id === activeFolderId.value);
	if (queueFilter.value === "todo") return byFolder.filter((b) => !b.done);
	if (queueFilter.value === "done") return byFolder.filter((b) => b.done);
	return byFolder;
});

const searchedBookmarks = computed<Bookmark[]>(() => {
	if (!searching.value) return filteredBookmarks.value;
	const q = searchText.value;
	return filteredBookmarks.value.filter((b) => {
		if ((b.title || "").toLowerCase().includes(q)) return true;
		if (b.category?.name?.toLowerCase().includes(q)) return true;
		if (b.tags.some((t) => t.name.toLowerCase().includes(q))) return true;
		return matchesOfflineText(b.slug, q);
	});
});

function offlineSnippet(bookmark: Bookmark): string | null {
	if (!searching.value) return null;
	return offlineMatchSnippet(bookmark.slug, searchText.value);
}

// Matches the rendered list in every case (folder filter, search, or neither).
const showingCount = computed(() => searchedBookmarks.value.length);

function noteFolderActionFailure() {
	folderActionFailed.value = true;
	if (folderActionTimer) clearTimeout(folderActionTimer);
	folderActionTimer = setTimeout(() => {
		folderActionFailed.value = false;
	}, 4000);
}

async function handleNewFolder() {
	const name = window.prompt(t("bookmarks.newFolderPrompt"))?.trim();
	if (name && !(await createFolder(name))) {
		// create returns false on failure — surface it instead of silently
		// ignoring the reader's input (deep-dive finding).
		noteFolderActionFailure();
	}
}

async function handleRename(folder: { id: number; name: string }) {
	const name = window.prompt(t("bookmarks.renameFolderPrompt"), folder.name)?.trim();
	if (name && name !== folder.name && (await renameFolder(folder.id, name))) {
		// The folder list refreshed, but the local bookmark rows still carry the
		// old folder_name — sync them so chips and the manage panel agree
		// (deep-dive finding: rename left rows showing the previous name).
		for (const b of bookmarks.value) {
			if (b.folder_id === folder.id) b.folder_name = name;
		}
	} else if (name && name !== folder.name) {
		noteFolderActionFailure();
	}
}

async function handleToggleVisibility(folder: { id: number; name: string; is_public: boolean }) {
	if (visibilityBusyId.value === folder.id) return;
	visibilityBusyId.value = folder.id;
	try {
		if (!(await setFolderVisibility(folder.id, !folder.is_public))) {
			noteFolderActionFailure();
		}
	} finally {
		visibilityBusyId.value = null;
	}
}

async function copyListLink(folder: { id: number }) {
	const url = new URL(`/lists/${folder.id}`, window.location.origin).toString();
	if (!(await copy(`list-${folder.id}`, url))) {
		noteFolderActionFailure();
	}
}

async function handleDelete(folder: { id: number; name: string }) {
	if (!confirm(t("bookmarks.deleteFolderConfirm", { name: folder.name }))) return;
	const ok = await removeFolder(folder.id);
	if (!ok) {
		// Offline failed delete: keep the folder, keep the filter, and say so —
		// the old path reset the filter optimistically and swallowed the error.
		noteFolderActionFailure();
		return;
	}
	// The folder is gone from the list, and any bookmarks filed in it are
	// implicitly unfiled: reconcile the local rows so no bookmarked post still
	// shows a deleted folder's chip or binds a select option that no longer
	// exists (deep-dive finding).
	for (const b of bookmarks.value) {
		if (b.folder_id === folder.id) {
			b.folder_id = null;
			b.folder_name = null;
		}
	}
	// Drop the filter only once the delete actually succeeded — an active filter
	// on the deleted folder is an invisible list otherwise.
	if (activeFolderId.value === folder.id) activeFolderId.value = "all";
}

function activeClass(active: boolean): string {
	return active
		? "px-3 py-1.5 rounded-xl text-sm font-medium bg-violet-100 dark:bg-violet-900/40 text-violet-700 dark:text-violet-300"
		: "px-3 py-1.5 rounded-xl text-sm font-medium text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors";
}

const assignFailed = ref(false);
// The 4s auto-clear of assignFailed, tracked so onUnmounted can cancel it.
let assignFailedTimer: ReturnType<typeof setTimeout> | undefined;
// The rows whose folder select has an assignment in flight. Each row is tracked
// INDEPENDENTLY in a Set so two different rows can be in flight at once without
// clearing each other's guard — a single slot let the second row's finally wipe
// the first row's in-flight marker, re-enabling its select mid-PATCH (deep-dive
// finding). Disables THAT row's select only, so two rapid changes can't fire
// overlapping PATCHes that clobber each other's optimistic state and rollback.
const assigningIds = ref(new Set<number>());

// On sign-out the folder bar (signed-in only, v-if=signedIn) disappears but
// the local bookmark rows keep their folder_id — without resetting the active
// folder the list stayed stuck filtered to a folder whose bar (including the
// "All" chip that would clear it) is gone: an invisible, un-clearable filter
// (deep-dive finding).
watch(signedIn, (authed) => {
	if (authed) return;
	activeFolderId.value = "all";
	queueFilter.value = "all";
	searchQuery.value = "";
	showManage.value = false;
	assignFailed.value = false;
	clearFailed.value = false;
	assigningIds.value.clear();
	visibilityBusyId.value = null;
});

async function handleAssign(bookmark: Bookmark, raw: string) {
	if (assigningIds.value.has(bookmark.id)) return; // single-flight per row
	const folderId = raw === "" ? null : Number(raw);
	const prevId = bookmark.folder_id;
	const prevName = bookmark.folder_name;
	assigningIds.value.add(bookmark.id);
	// Optimistic local update so the list re-renders immediately.
	bookmark.folder_id = folderId;
	bookmark.folder_name =
		folderId === null ? null : (folders.value.find((f) => f.id === folderId)?.name ?? null);
	try {
		const ok = await assignFolder(bookmark.id, folderId);
		// Roll the row back when the server rejected the change, so the UI never
		// claims a folder assignment the cloud did not persist (deep-dive finding).
		// Only roll back if this call's optimistic value is still on the row —
		// a newer assign or the mount merge could have moved it on.
		if (!ok) {
			if (bookmark.folder_id === folderId) {
				bookmark.folder_id = prevId;
				bookmark.folder_name = prevName;
			}
			assignFailed.value = true;
			// Tracked like the sibling one-shot timers: the
			// bare setTimeout fired on a dead component after an SPA nav away,
			// and a second failing assign within 4s stacked another timer.
			if (assignFailedTimer) clearTimeout(assignFailedTimer);
			assignFailedTimer = setTimeout(() => {
				assignFailedTimer = undefined;
				assignFailed.value = false;
			}, 4000);
		}
	} finally {
		assigningIds.value.delete(bookmark.id);
	}
}

// --- Queue state ------------------------------------
// Per-row flip between To-read and Done. Optimistic local update (the list
// re-renders immediately); setDone fires the cloud PATCH when signed in and is
// offline-safe (the next merge reconciles). A per-row in-flight Set prevents
// two rapid toggles of the same row from clobbering each other.
const togglingIds = ref(new Set<number>());

function handleToggleDone(bookmark: Bookmark) {
	if (togglingIds.value.has(bookmark.id)) return;
	togglingIds.value.add(bookmark.id);
	try {
		setDone(bookmark.id, !bookmark.done);
	} finally {
		togglingIds.value.delete(bookmark.id);
	}
}
</script>

<template>
	<div class="max-w-5xl mx-auto px-4 py-12">
		<!-- Header -->
		<div class="flex items-center justify-between mb-8">
			<div>
				<h1
					class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("bookmarks.title") }}
				</h1>
				<p v-if="bookmarkCount > 0" class="text-sm text-gray-500 dark:text-gray-400 mt-2">
					{{ t("bookmarks.countLabel", { count: showingCount }) }}
				</p>
			</div>
			<button
				v-if="bookmarkCount > 0"
				type="button"
				:disabled="clearingAll"
				@click="handleClearAll"
				class="text-sm text-gray-500 hover:text-red-500 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
				:title="t('bookmarks.clearAll')"
			>
				<Icon icon="lucide:trash-2" class="w-4 h-4 inline mr-1" />
				{{ t("bookmarks.clearAll") }}
			</button>
		</div>

		<!-- Folder-assign failure (deep-dive finding): the optimistic local change
         was rolled back — tell the reader so the UI feedback is never silent. -->
		<p v-if="assignFailed" class="mb-4 text-sm text-red-600 dark:text-red-400" role="alert">
			{{ t("bookmarks.assignFailed") }}
		</p>

		<!-- Folder create/rename failure (deep-dive finding): the prompt closed and
         the list did not change — surface why instead of a silent no-op. -->
		<p v-if="folderActionFailed" class="mb-4 text-sm text-red-600 dark:text-red-400" role="alert">
			{{ t("bookmarks.folderFailed") }}
		</p>

		<!-- Clear-all cloud failure: the local mirror is empty but the
         server copy survived (offline/dead session) and will return on the next
         merge — never present that as a done deal. -->
		<p v-if="clearFailed" class="mb-4 text-sm text-red-600 dark:text-red-400" role="alert">
			{{ t("bookmarks.clearOffline") }}
		</p>

		<!-- Dead-session sync warning: the stored token is no longer
         accepted, so bookmarks are saved locally but silently dropped by the
         cloud. The reader must know — otherwise the next merge re-imports the
         server list and their "saved" bookmark vanishes without a trace. -->
		<div
			v-if="syncIssue === 'auth'"
			class="mb-4 flex items-center justify-between gap-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 px-4 py-3 text-sm text-amber-800 dark:text-amber-200"
			role="alert"
		>
			<span class="min-w-0">
				{{ t("bookmarks.sessionExpired") }}
				<NuxtLink
					to="/login"
					class="shrink-0 font-medium text-amber-800 dark:text-amber-200 underline underline-offset-2 hover:opacity-80"
				>
					{{ t("bookmarks.login") }}
				</NuxtLink>
			</span>
			<button
				type="button"
				:aria-label="t('bookmarks.dismiss')"
				class="shrink-0 p-1 rounded-lg text-amber-600 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
				@click="clearSyncIssue"
			>
				<Icon icon="lucide:x" class="w-4 h-4" />
			</button>
		</div>

		<!-- Removal undo (single bookmark remove is one-click + clouds immediately).
         Renders ONE banner per recently-removed bookmark, so a reader removing
         several in a row can undo each independently (audit finding — the old
         single slot silently dropped earlier removals). -->
		<div v-if="undoItems.length > 0" class="mb-4 space-y-2">
			<div
				v-for="entry in undoItems"
				:key="entry.bookmark.id"
				class="flex items-center justify-between gap-3 rounded-xl border border-blue-200 dark:border-blue-800 bg-blue-50 dark:bg-blue-950/40 px-4 py-3 text-sm text-blue-700 dark:text-blue-300"
				role="status"
			>
				<span class="min-w-0 truncate">{{
					t("bookmarks.removedToast", { title: entry.bookmark.title })
				}}</span>
				<button
					type="button"
					class="shrink-0 font-medium text-blue-700 dark:text-blue-300 hover:underline"
					@click="undoRemove(entry.bookmark.id)"
				>
					{{ t("bookmarks.undo") }}
				</button>
			</div>
		</div>

		<!-- Bookmark search -->
		<div v-if="bookmarkCount > 0" class="mb-6">
			<div class="relative max-w-md">
				<Icon
					icon="lucide:search"
					class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 pointer-events-none"
				/>
				<input
					v-model="searchQuery"
					type="search"
					:placeholder="t('bookmarks.searchPlaceholder')"
					:aria-label="t('bookmarks.searchPlaceholder')"
					class="w-full pl-9 pr-9 py-2 rounded-xl border border-gray-200 dark:border-gray-700 bg-transparent text-sm text-gray-700 dark:text-gray-200 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
				/>
				<button
					v-if="searchQuery"
					type="button"
					:aria-label="t('bookmarks.clearSearch')"
					class="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 transition-colors"
					@click="searchQuery = ''"
				>
					<Icon icon="lucide:x" class="w-4 h-4" />
				</button>
			</div>
		</div>

		<!-- Queue filter: All / To-read / Done -->
		<div v-if="bookmarkCount > 0" class="mb-4">
			<div
				class="flex flex-wrap items-center gap-2"
				role="group"
				:aria-label="t('bookmarks.queueFilterLabel')"
			>
				<button
					type="button"
					:class="activeClass(queueFilter === 'all')"
					@click="queueFilter = 'all'"
				>
					{{ t("bookmarks.queueAll") }} ({{ bookmarkCount }})
				</button>
				<button
					type="button"
					:class="activeClass(queueFilter === 'todo')"
					@click="queueFilter = 'todo'"
				>
					{{ t("bookmarks.queueTodo") }} ({{ toReadCount }})
				</button>
				<button
					type="button"
					:class="activeClass(queueFilter === 'done')"
					@click="queueFilter = 'done'"
				>
					{{ t("bookmarks.queueDone") }} ({{ doneCount }})
				</button>
			</div>
		</div>

		<!-- Folder bar (signed-in only) -->
		<div v-if="signedIn" class="mb-6">
			<div class="flex flex-wrap items-center gap-2">
				<button
					type="button"
					:class="activeClass(activeFolderId === 'all')"
					@click="activeFolderId = 'all'"
				>
					{{ t("bookmarks.allFolders") }}
				</button>
				<button
					v-for="f in folders"
					:key="f.id"
					type="button"
					:class="activeClass(activeFolderId === f.id)"
					@click="activeFolderId = f.id"
				>
					{{ f.name }} ({{ f.count }})
				</button>
				<span class="mx-1 w-px h-5 bg-gray-200 dark:bg-gray-700" />
				<button
					type="button"
					class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-sm font-medium text-violet-600 dark:text-violet-400 hover:bg-violet-50 dark:hover:bg-violet-900/30 transition-colors"
					@click="handleNewFolder"
				>
					<Icon icon="lucide:folder-plus" class="w-4 h-4" />
					{{ t("bookmarks.newFolder") }}
				</button>
				<button
					v-if="folders.length"
					type="button"
					:aria-expanded="showManage"
					class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-sm font-medium text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
					@click="showManage = !showManage"
				>
					<Icon :icon="showManage ? 'lucide:x' : 'lucide:settings-2'" class="w-4 h-4" />
					{{ t(showManage ? "bookmarks.closeManage" : "bookmarks.manageFolders") }}
				</button>
			</div>

			<!-- Manage-folder panel -->
			<div
				v-if="showManage"
				class="mt-4 p-4 rounded-2xl border border-gray-100 dark:border-gray-800"
			>
				<ul class="space-y-2">
					<li
						v-for="f in folders"
						:key="f.id"
						class="flex flex-wrap items-center justify-between gap-3"
					>
						<span class="text-sm text-gray-700 dark:text-gray-200">{{ f.name }}</span>
						<div class="flex flex-wrap items-center gap-2">
							<button
								type="button"
								:data-testid="`folder-visibility-${f.id}`"
								:aria-pressed="f.is_public"
								:aria-label="
									t(f.is_public ? 'bookmarks.makePrivate' : 'bookmarks.makePublic', {
										name: f.name,
									})
								"
								:disabled="visibilityBusyId === f.id"
								class="inline-flex items-center gap-1 rounded-lg border border-gray-200 dark:border-gray-700 px-2 py-1 text-xs text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
								@click="handleToggleVisibility(f)"
							>
								<Icon :icon="f.is_public ? 'lucide:globe' : 'lucide:lock'" class="w-3.5 h-3.5" />
								{{ t(f.is_public ? "bookmarks.publicFolder" : "bookmarks.privateFolder") }}
							</button>
							<template v-if="f.is_public">
								<a
									:href="`/lists/${f.id}`"
									target="_blank"
									rel="noopener"
									:data-testid="`folder-list-link-${f.id}`"
									class="inline-flex items-center gap-1 text-xs text-violet-600 dark:text-violet-400 hover:underline"
								>
									<Icon icon="lucide:external-link" class="w-3.5 h-3.5" />
									{{ t("bookmarks.openList") }}
								</a>
								<button
									type="button"
									:data-testid="`folder-copy-link-${f.id}`"
									class="inline-flex items-center gap-1 text-xs text-gray-500 hover:text-violet-600 transition-colors"
									@click="copyListLink(f)"
								>
									<Icon
										:icon="copiedKey === `list-${f.id}` ? 'lucide:check' : 'lucide:link'"
										class="w-3.5 h-3.5"
									/>
									{{
										copiedKey === `list-${f.id}`
											? t("bookmarks.listLinkCopied")
											: t("bookmarks.copyListLink")
									}}
								</button>
							</template>
							<button
								type="button"
								class="text-xs text-gray-500 hover:text-blue-600 transition-colors"
								@click="handleRename(f)"
							>
								{{ t("bookmarks.renameFolder") }}
							</button>
							<button
								type="button"
								class="text-xs text-gray-500 hover:text-red-500 transition-colors"
								@click="handleDelete(f)"
							>
								{{ t("bookmarks.deleteFolder") }}
							</button>
						</div>
					</li>
				</ul>
			</div>
		</div>

		<!-- Cloud reconciliation (signed-in, fresh device): the local list is empty
         until the cloud pull lands, so show a light in-flight hint instead of
         a false "you have no bookmarks yet" empty state (deep-dive finding). -->
		<div
			v-if="bookmarkCount === 0 && syncing"
			class="text-center py-16 text-gray-500 dark:text-gray-400"
			role="status"
		>
			<Icon icon="lucide:loader-2" class="w-10 h-10 mx-auto mb-4 animate-spin text-gray-300" />
			<p class="text-lg">{{ t("bookmarks.syncing") }}</p>
		</div>

		<!-- Empty state (only once sync finished and nothing remains) -->
		<div
			v-else-if="bookmarkCount === 0 && !syncing"
			class="text-center py-16 text-gray-500 dark:text-gray-400"
		>
			<Icon icon="lucide:bookmark" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<p class="text-lg mb-4">{{ t("bookmarks.empty") }}</p>
			<NuxtLink
				to="/"
				class="inline-flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-xl hover:bg-blue-700 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-4 h-4" />
				{{ t("bookmarks.browse") }}
			</NuxtLink>
		</div>

		<!-- No results in the current queue/folder/search -->
		<div
			v-else-if="searchedBookmarks.length === 0"
			class="text-center py-16 text-gray-500 dark:text-gray-400"
		>
			<Icon
				:icon="
					searching
						? 'lucide:search-x'
						: queueFilter === 'done'
							? 'lucide:check-circle-2'
							: 'lucide:folder-open'
				"
				class="w-12 h-12 mx-auto mb-4 text-gray-300"
			/>
			<p class="text-lg">
				{{
					searching
						? t("bookmarks.noSearchResults")
						: queueFilter === "todo" || queueFilter === "done"
							? t("bookmarks.noQueuePosts")
							: t("bookmarks.noPostsInFolder")
				}}
			</p>
		</div>

		<!-- Bookmarks list -->
		<div v-else class="space-y-4">
			<div
				v-for="bookmark in searchedBookmarks"
				:key="bookmark.id"
				class="border border-gray-100 dark:border-gray-800 rounded-2xl p-4 hover:shadow-md transition-shadow"
			>
				<div class="flex items-start gap-4">
					<!-- Bookmark data -->
					<div class="flex-1">
						<NuxtLink
							:to="`/posts/${bookmark.slug}`"
							class="text-xl font-bold text-gray-900 dark:text-gray-100 hover:text-blue-600 transition-colors line-clamp-2"
						>
							{{ bookmark.title }}
						</NuxtLink>

						<p
							v-if="bookmark.excerpt"
							class="text-gray-600 dark:text-gray-300 mt-2 text-sm line-clamp-2"
						>
							{{ bookmark.excerpt }}
						</p>
						<p
							v-if="offlineSnippet(bookmark)"
							class="mt-2 text-xs text-blue-700 dark:text-blue-300 break-words"
						>
							<span class="font-medium">{{ t("bookmarks.offlineContentMatch") }}:</span>
							{{ offlineSnippet(bookmark) }}
						</p>

						<div class="flex items-center gap-4 mt-3 text-sm text-gray-500 dark:text-gray-400">
							<span v-if="bookmark.category" class="flex items-center gap-1">
								<Icon icon="lucide:folder" class="w-4 h-4" />
								{{ bookmark.category.name }}
							</span>
							<span v-if="bookmark.folder_name" class="flex items-center gap-1 text-violet-500">
								<Icon icon="lucide:layers" class="w-4 h-4" />
								{{ bookmark.folder_name }}
							</span>
							<span class="flex items-center gap-1">
								<Icon icon="lucide:calendar" class="w-4 h-4" />
								{{ formatPostDate(bookmark.created_at, locale) }}
							</span>
						</div>

						<div class="mt-2 flex flex-wrap gap-2">
							<span
								v-for="tag in bookmark.tags"
								:key="tag.id"
								class="text-xs px-2 py-1 bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 rounded-full"
							>
								#{{ tag.name }}
							</span>
						</div>

						<!-- Folder assignment (signed-in only) -->
						<div v-if="signedIn" class="mt-3">
							<label
								class="inline-flex items-center gap-2 text-sm text-gray-500 dark:text-gray-400"
							>
								<Icon icon="lucide:folder" class="w-4 h-4" />
								<span>{{ t("bookmarks.assign") }}</span>
								<select
									:value="bookmark.folder_id ?? ''"
									:disabled="assigningIds.has(bookmark.id)"
									:aria-busy="assigningIds.has(bookmark.id)"
									class="ml-1 text-sm bg-transparent border border-gray-200 dark:border-gray-700 rounded-lg px-2 py-1 text-gray-700 dark:text-gray-200 focus:outline-none disabled:opacity-50"
									@change="handleAssign(bookmark, ($event.target as HTMLSelectElement).value)"
								>
									<option value="">{{ t("bookmarks.noFolder") }}</option>
									<option v-for="f in folders" :key="f.id" :value="f.id">{{ f.name }}</option>
								</select>
							</label>
						</div>
					</div>

					<div class="flex flex-col items-end gap-2">
						<!-- Done badge: a saved post this reader has
                 already read — keeps it out of the To-read queue but filed. -->
						<span
							v-if="bookmark.done"
							class="inline-flex items-center gap-1 text-xs font-medium px-2 py-1 rounded-full bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300"
						>
							<Icon icon="lucide:check" class="w-3 h-3" />
							{{ t("bookmarks.doneBadge") }}
						</span>

						<!-- Offline availability (PWA slice): shines once the SW has cached
                 this saved post, proving it can be read without a connection. -->
						<span
							v-if="isAvailable(bookmark.slug)"
							:title="t('bookmarks.availableOfflineTitle')"
							class="inline-flex items-center gap-1 text-xs font-medium px-2 py-1 rounded-full bg-sky-100 dark:bg-sky-900/40 text-sky-700 dark:text-sky-300"
						>
							<Icon icon="lucide:wifi-off" class="w-3 h-3" />
							{{ t("bookmarks.availableOffline") }}
						</span>

						<!-- Queue toggle: mark Done (move out of To-read) / back To-read -->
						<button
							type="button"
							@click.stop="handleToggleDone(bookmark)"
							:disabled="togglingIds.has(bookmark.id)"
							:title="t(bookmark.done ? 'bookmarks.markToRead' : 'bookmarks.markDone')"
							:aria-label="t(bookmark.done ? 'bookmarks.markToRead' : 'bookmarks.markDone')"
							class="shrink-0 p-2 text-gray-400 hover:text-emerald-600 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-xl transition-colors disabled:opacity-50"
						>
							<Icon
								:icon="bookmark.done ? 'lucide:rotate-ccw' : 'lucide:check-check'"
								class="w-4 h-4"
							/>
						</button>

						<!-- Remove button (aria-label, not just a title tooltip) -->
						<button
							type="button"
							@click.stop="handleRemove(bookmark)"
							:title="t('bookmarks.remove')"
							:aria-label="t('bookmarks.remove')"
							class="shrink-0 p-2 text-gray-400 hover:text-red-500 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-xl transition-colors"
						>
							<Icon icon="lucide:x" class="w-4 h-4" />
						</button>
					</div>
				</div>
			</div>
		</div>
	</div>
</template>
