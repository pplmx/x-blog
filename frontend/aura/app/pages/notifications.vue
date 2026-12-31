<script setup lang="ts">
/**
 * Reader notification inbox page.
 *
 * Lists a signed-in reader's durable notifications newest-first with read/unread
 * state, kind labels, deep-links to the source (post / post + comment anchor),
 * a single mark-all-read action, and an empty state. Guests are redirected to
 * /login (the inbox is auth-scoped). Unlike the fire-and-forget browser push,
 * these rows persist server-side so a reader can review activity they missed.
 */
import { computed, ref } from "vue";
import {
	clearReadReaderNotifications,
	deleteReaderNotification,
	getReaderNotificationPrefs,
	getReaderNotifications,
	markAllReaderNotificationsRead,
	markReaderNotificationRead,
	type ReaderNotification,
	type ReaderNotificationKind,
	type ReaderNotificationPrefs,
	type ReaderNotificationToggleKey,
	updateReaderDigestLanguage,
	updateReaderNotificationPref,
} from "~~/api/reader/notifications";
import { formatDateTime } from "~~/composables/apiDate";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import LoadMoreButton from "~~/components/LoadMoreButton.vue";
import { useNotificationBadge } from "~~/composables/useNotificationBadge";
import { useReaderAuthPage } from "~~/composables/useReaderAuthPage";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();

// The nav badge and this inbox share one count: every
// read/mark-all action re-fetches the shared count from the server (not a
// locally-decremented guess) so the header badge drop never overwrites a
// fresher value the layout's 60s poll already fetched.
const { refresh: refreshBadge } = useNotificationBadge();

// Getter form: an in-app language switch re-evaluates the title/og tags
// (static object frozen them in the initial language — deep-dive).
useSeo(() => ({
	title: t("notifications.seoTitle"),
	description: t("notifications.seoDesc"),
	path: "/notifications",
	// Auth-only inbox: crawlers see the signed-out shell, so keep it out.
	noindex: true,
}));

const items = ref<ReaderNotification[]>([]);
const unread = ref(0);
const loading = ref(false);
const error = ref(false);

// Inbox filter state. The server paginates and counts unread before filters,
// so changing a filter reloads page 1 and keeps the badge total independent.
const FILTER_KINDS: readonly ReaderNotificationKind[] = [
	"new_post",
	"series_new_part",
	"reply",
	"thread_comment",
	"mention",
	"reader_comment",
];
const unreadOnly = ref(false);
const selectedKind = ref<ReaderNotificationKind | "">("");
const clearingRead = ref(false);
const clearFailed = ref(false);
const hasActiveFilter = computed(() => unreadOnly.value || selectedKind.value !== "");
const hasReadItems = computed(() => items.value.some((item) => item.read));

function currentFilterKey(): string {
	return `${unreadOnly.value ? "1" : "0"}:${selectedKind.value}`;
}

function inboxRequest(pageNumber: number) {
	const kind = selectedKind.value || null;
	if (!unreadOnly.value && !kind) return getReaderNotifications(pageNumber, 100);
	return getReaderNotifications(pageNumber, 100, unreadOnly.value, kind);
}

// Monotonic guard for loadMore's unread write (audit finding): a page-2
// loadMore already in flight when the reader marks a row read / deletes it can
// resolve AFTER the local decrement and write its older server snapshot back
// (+1) until the next refresh/poll — the same stale-response class the badge
// composable guards with refreshEpoch. Every local mutation bumps this; a
// loadMore only writes unread if nothing changed since it started.
let unreadEpoch = 0;
function noteUnreadChanged() {
	unreadEpoch++;
}

// List-generation guard: loadMore must not append rows from a snapshot that
// predates load()/mark-all/clear-read (which can leave phantom unread rows or
// rows that were just deleted on the server).
let listEpoch = 0;

// Paged inbox (bounded reachability, deep-dive finding): the API returns at
// most 100 rows per page, so a reader with >100 notifications could never see
// the older ones. We page on with a load-more button; totalPages is the
// server's page count from the last response.
const page = ref(1);
const totalPages = ref(1);
const loadingMore = ref(false);
const loadMoreError = ref(false);

/** True while an older page still exists (there is more to load). */
const hasMore = computed(() => !loading.value && page.value < totalPages.value);

// Per-kind preferences. A reader who turns a kind off stops
// receiving it everywhere (inbox row + push), via the server gate.
const prefs = ref<ReaderNotificationPrefs | null>(null);
const prefsError = ref(false);
// Pref rows render only after prefs resolves; gate them behind a small loading
// hint so the card isn't a blank box while it loads (deep-dive finding).
const prefsLoading = ref(false);
const prefsSaving = ref<ReaderNotificationToggleKey | null>(null);
const digestLanguageSaving = ref(false);
const digestLanguageError = ref(false);

// Guests and stale sessions land on /login with the return path back to this
// page (the shared reader auth gate owns the redirect); signing out clears the
// private inbox state before leaving the page.
const { isAuthenticated, handleStaleSession } = useReaderAuthPage("/notifications", {
	onReady: () => {
		void load();
		void loadPrefs();
	},
	onSignedOut: () => {
		inboxRequestGuard.invalidate();
		listEpoch += 1;
		items.value = [];
		unread.value = 0;
		page.value = 1;
		totalPages.value = 1;
		loading.value = false;
		loadingMore.value = false;
		error.value = false;
		loadMoreError.value = false;
		prefs.value = null;
		prefsError.value = false;
		unreadOnly.value = false;
		selectedKind.value = "";
		clearingRead.value = false;
		clearFailed.value = false;
	},
});

const inboxRequestGuard = useLatestRequest();

async function load() {
	if (!isAuthenticated.value) return;
	const seq = inboxRequestGuard.start();
	listEpoch += 1;
	const filterKey = currentFilterKey();
	loading.value = true;
	error.value = false;
	try {
		const data = await inboxRequest(1);
		if (!inboxRequestGuard.isCurrent(seq) || filterKey !== currentFilterKey()) return;
		items.value = data.items;
		unread.value = data.unread;
		page.value = data.page || 1;
		totalPages.value = data.total_pages || 1;
		void refreshBadge();
	} catch (cause) {
		if (!inboxRequestGuard.isCurrent(seq) || filterKey !== currentFilterKey()) return;
		// The inbox is auth-scoped: a 401 means the stored reader token is
		// expired/invalid, not a transient outage. Drop the stale session and
		// send the reader back to sign-in (same route as the guest redirect)
		// instead of surfacing a misleading network error.
		if (handleStaleSession(cause)) return;
		error.value = true;
	} finally {
		if (inboxRequestGuard.isCurrent(seq)) loading.value = false;
	}
}

/** Reload page 1 with the current unread/kind filters. */
function applyFilters() {
	clearFailed.value = false;
	loadMoreError.value = false;
	page.value = 1;
	totalPages.value = 1;
	void load();
}

function clearFilters() {
	unreadOnly.value = false;
	selectedKind.value = "";
	applyFilters();
}

// Fetch the next page and append to the existing rows (deduped by id so a
// returned page boundary can never double-render a notification). A failure
// keeps the current rows and surfaces a small retry hint rather than dropping
// everything the reader already has.
async function loadMore() {
	if (!isAuthenticated.value || loading.value || loadingMore.value) return;
	const next = page.value + 1;
	if (next > totalPages.value) return;
	loadingMore.value = true;
	loadMoreError.value = false;
	const epoch = unreadEpoch; // snapshot — a local mutation invalidates this write
	const list = listEpoch;
	const filterKey = currentFilterKey();
	try {
		const data = await inboxRequest(next);
		if (filterKey !== currentFilterKey() || list !== listEpoch) return;
		const seen = new Set(items.value.map((i) => i.id));
		const fresh = data.items.filter((i) => !seen.has(i.id));
		items.value.push(...fresh);
		// Only commit the server unread snapshot if no read/delete happened
		// while this request was in flight — otherwise a mark-read that
		// resolved first (local decrement, say to 4) would be reverted to the
		// older snapshot (5) until the next poll. refreshBadge below always
		// runs (fresh fetch, guarded inside the badge composable itself).
		if (epoch === unreadEpoch) {
			unread.value = data.unread;
		}
		page.value = data.page || next;
		totalPages.value = data.total_pages || totalPages.value;
		void refreshBadge();
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		if (filterKey !== currentFilterKey() || list !== listEpoch) return;
		loadMoreError.value = true;
	} finally {
		loadingMore.value = false;
	}
}

async function loadPrefs() {
	if (!isAuthenticated.value) return;
	prefsLoading.value = true;
	try {
		prefs.value = await getReaderNotificationPrefs();
		prefsError.value = false;
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		// Non-fatal: the inbox still renders; the card just shows its error hint.
		prefsError.value = true;
	} finally {
		prefsLoading.value = false;
	}
}

async function savePref(kind: ReaderNotificationToggleKey, enabled: boolean) {
	prefsSaving.value = kind;
	try {
		prefs.value = await updateReaderNotificationPref(kind, enabled);
		prefsError.value = false;
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		// Roll the toggle back to the server-confirmed state and surface the hint.
		prefsError.value = true;
		if (prefs.value) prefs.value[kind] = !enabled;
	} finally {
		prefsSaving.value = null;
	}
}

function togglePref(kind: ReaderNotificationToggleKey) {
	if (!prefs.value || prefsSaving.value !== null || digestLanguageSaving.value) return;
	prefs.value[kind] = !prefs.value[kind];
	void savePref(kind, prefs.value[kind]);
}

async function saveDigestLanguage(event: Event) {
	const raw = (event.target as HTMLSelectElement | null)?.value ?? "all";
	const language = raw === "all" ? null : (raw as "zh" | "en");
	if (!prefs.value || prefsSaving.value !== null || digestLanguageSaving.value) return;
	const previous = prefs.value.digest_language ?? null;
	prefs.value.digest_language = language;
	digestLanguageSaving.value = true;
	digestLanguageError.value = false;
	try {
		prefs.value = await updateReaderDigestLanguage(language);
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		if (prefs.value) prefs.value.digest_language = previous;
		digestLanguageError.value = true;
	} finally {
		digestLanguageSaving.value = false;
	}
}

type PrefKind = ReaderNotificationToggleKey;

const prefRows = computed(() => {
	if (!prefs.value) return [];
	const rows: Array<{ key: PrefKind; icon: string; label: string; desc: string; on: boolean }> = [
		{
			key: "new_post",
			icon: "lucide:file-text",
			label: t("notifications.prefs.kind.new_post.label"),
			desc: t("notifications.prefs.kind.new_post.desc"),
			on: prefs.value.new_post,
		},
		{
			key: "reply",
			icon: "lucide:message-square",
			label: t("notifications.prefs.kind.reply.label"),
			desc: t("notifications.prefs.kind.reply.desc"),
			on: prefs.value.reply,
		},
		{
			key: "thread_comment",
			icon: "lucide:message-circle",
			label: t("notifications.prefs.kind.thread_comment.label"),
			desc: t("notifications.prefs.kind.thread_comment.desc"),
			on: prefs.value.thread_comment,
		},
		{
			key: "mention",
			icon: "lucide:at-sign",
			label: t("notifications.prefs.kind.mention.label"),
			desc: t("notifications.prefs.kind.mention.desc"),
			on: prefs.value.mention,
		},
		{
			key: "reader_comment",
			icon: "lucide:user-plus",
			label: t("notifications.prefs.kind.reader_comment.label"),
			desc: t("notifications.prefs.kind.reader_comment.desc"),
			on: prefs.value.reader_comment,
		},
		{
			key: "email_new_post",
			icon: "lucide:mail",
			label: t("notifications.prefs.kind.email_new_post.label"),
			desc: t("notifications.prefs.kind.email_new_post.desc"),
			on: prefs.value.email_new_post,
		},
		{
			key: "email_reply",
			icon: "lucide:reply",
			label: t("notifications.prefs.kind.email_reply.label"),
			desc: t("notifications.prefs.kind.email_reply.desc"),
			on: prefs.value.email_reply,
		},
		{
			key: "email_thread_comment",
			icon: "lucide:at-sign",
			label: t("notifications.prefs.kind.email_thread_comment.label"),
			desc: t("notifications.prefs.kind.email_thread_comment.desc"),
			on: prefs.value.email_thread_comment,
		},
		{
			key: "email_mention",
			icon: "lucide:at-sign",
			label: t("notifications.prefs.kind.email_mention.label"),
			desc: t("notifications.prefs.kind.email_mention.desc"),
			on: prefs.value.email_mention,
		},
		{
			key: "email_weekly_digest",
			icon: "lucide:calendar-clock",
			label: t("notifications.prefs.kind.email_weekly_digest.label"),
			desc: t("notifications.prefs.kind.email_weekly_digest.desc"),
			on: prefs.value.email_weekly_digest,
		},
		{
			key: "email_monthly_recap",
			icon: "lucide:calendar",
			label: t("notifications.prefs.kind.email_monthly_recap.label"),
			desc: t("notifications.prefs.kind.email_monthly_recap.desc"),
			on: prefs.value.email_monthly_recap,
		},
	];
	return rows;
});

// In-flight + failure state for the mark-read actions so the buttons disable
// while running and surface a failure instead of failing silently.
// The failed action's target is tracked separately from the generic flag so
// the banner can say WHICH action failed and offer a targeted retry — a
// failed "mark all read" must not read as a failed inbox load (deep-dive:
// three unrelated failures collapsed into one "network error").
const markingIds = ref<Set<number>>(new Set());
const markingAll = ref(false);
const markActionFailed = ref(false);
// null = no failed mark-read to retry; "all" = the mark-all action failed;
// a number = the single row whose mark-read failed.
const markFailedTarget = ref<number | "all" | null>(null);

async function markRead(item: ReaderNotification): Promise<boolean> {
	if (item.read || markingIds.value.has(item.id)) return true;
	markingIds.value = new Set(markingIds.value).add(item.id);
	markActionFailed.value = false;
	markFailedTarget.value = null;
	try {
		const updated = await markReaderNotificationRead(item.id);
		item.read = updated.read;
		if (unread.value > 0) unread.value -= 1;
		noteUnreadChanged();
		void refreshBadge();
		return true;
	} catch (cause) {
		if (handleStaleSession(cause)) return false;
		markActionFailed.value = true;
		markFailedTarget.value = item.id;
		return true;
	} finally {
		const s = new Set(markingIds.value);
		s.delete(item.id);
		markingIds.value = s;
	}
}

/** Follow a notification's deep link only after its mark-read request settles:
 * a plain anchor click starts a full document navigation that cancels the
 * in-flight fetch and leaves the row unread. */
async function followNotification(event: MouseEvent, item: ReaderNotification) {
	const url = item.url;
	if (!url) return;
	if (
		event.defaultPrevented ||
		event.button !== 0 ||
		event.metaKey ||
		event.ctrlKey ||
		event.shiftKey ||
		event.altKey
	) {
		void markRead(item);
		return;
	}
	event.preventDefault();
	const shouldNavigate = await markRead(item);
	if (shouldNavigate) await navigateTo(url);
}

async function markAllRead() {
	if (unread.value === 0 || markingAll.value) return;
	markingAll.value = true;
	markActionFailed.value = false;
	markFailedTarget.value = null;
	try {
		await markAllReaderNotificationsRead();
		listEpoch += 1;
		unread.value = 0;
		noteUnreadChanged();
		void refreshBadge();
		items.value.forEach((i) => {
			i.read = true;
		});
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		markActionFailed.value = true;
		markFailedTarget.value = "all";
	} finally {
		markingAll.value = false;
	}
}

/** Retry the last failed mark-read action (its target is still tracked). */
function retryMarkRead() {
	if (markFailedTarget.value === "all") {
		void markAllRead();
	} else if (typeof markFailedTarget.value === "number") {
		const item = items.value.find((i) => i.id === markFailedTarget.value);
		if (item) void markRead(item);
	}
	markFailedTarget.value = null;
}

/** Delete all already-read rows after confirmation, then reload the inbox. */
async function clearRead() {
	if (clearingRead.value) return;
	if (!window.confirm(t("notifications.clearReadConfirm"))) return;
	clearingRead.value = true;
	clearFailed.value = false;
	try {
		listEpoch += 1;
		await clearReadReaderNotifications();
		await load();
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		clearFailed.value = true;
	} finally {
		clearingRead.value = false;
	}
}

// Deleting an inbox row: the durable inbox had no prune
// path (mark read/read-all only clear the badge), so consumed rows accumulated
// forever. Delete removes exactly one row with the same in-flight/failure
// discipline as mark-read — the row leaves the list optimistically on success
// (with an unread decrement if it was unread, so the badge stays truthful) and
// a failure is surfaced, never silent.
const deletingIds = ref<Set<number>>(new Set());
const deleteFailed = ref(false);
// Which row's delete failed (for the targeted retry + distinct copy); null
// clears the failure banner.
const deleteFailedId = ref<number | null>(null);

async function deleteRow(item: ReaderNotification) {
	if (deletingIds.value.has(item.id)) return;
	// A row delete is permanent and has no undo — a stray tap on a small mobile
	// trash icon (sat next to the mark-read control) would be unrecoverable.
	// Confirm first, like the history clear (decided in the same round that
	// kept bookmarks' remove-undo; this inbox has no trash to restore from).
	if (!window.confirm(t("notifications.deleteConfirm"))) return;
	deletingIds.value = new Set(deletingIds.value).add(item.id);
	deleteFailed.value = false;
	try {
		await deleteReaderNotification(item.id);
		if (!item.read && unread.value > 0) unread.value -= 1;
		noteUnreadChanged();
		items.value = items.value.filter((i) => i.id !== item.id);
		void refreshBadge();
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		deleteFailed.value = true;
		deleteFailedId.value = item.id;
	} finally {
		const s = new Set(deletingIds.value);
		s.delete(item.id);
		deletingIds.value = s;
	}
}

/** Retry the last failed row delete (its id is still tracked). */
function retryDelete() {
	const item = items.value.find((i) => i.id === deleteFailedId.value);
	deleteFailedId.value = null;
	if (item) void deleteRow(item);
}

function kindLabel(item: ReaderNotification): string {
	const key = `notifications.kind.${item.kind}`;
	return t(key) === key ? item.title : t(key);
}

function timeLabel(item: ReaderNotification): string {
	return formatDateTime(item.created_at, locale.value, { month: "long", fallback: "" });
}

function kindIcon(kind: string): string {
	if (kind === "reply") return "lucide:message-square";
	if (kind === "thread_comment") return "lucide:message-circle";
	if (kind === "mention") return "lucide:at-sign";
	if (kind === "series_new_part") return "lucide:layers";
	// Reader-to-reader follow fan-out: a followed reader
	// posted a comment — visually distinct from the thread/reply icons.
	if (kind === "reader_comment") return "lucide:user-plus";
	return "lucide:file-text";
}
</script>

<template>
	<div class="max-w-3xl mx-auto">
		<div class="flex flex-wrap items-center justify-between gap-4 mb-8">
			<div>
				<h1
					class="text-2xl sm:text-3xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
				>
					<Icon icon="lucide:bell" class="w-7 h-7 text-amber-500" />
					{{ t("notifications.title") }}
				</h1>
				<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
					{{ t("notifications.seoDesc") }}
				</p>
			</div>
			<button
				v-if="unread > 0"
				type="button"
				:disabled="markingAll"
				class="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-sm font-medium text-amber-800 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-950/40 transition-all duration-200 disabled:opacity-60 disabled:cursor-not-allowed"
				@click="markAllRead"
			>
				<Icon
					:icon="markingAll ? 'lucide:loader-2' : 'lucide:check-check'"
					class="w-4 h-4"
					:class="{ 'animate-spin': markingAll }"
				/>
				{{ t("notifications.markAllRead") }}
			</button>
		</div>

		<!-- Each failure carries its own copy + a targeted retry: a
         failed mark-read or delete must not read as a failed inbox load. -->
		<div
			v-if="error || markActionFailed || deleteFailed || clearFailed"
			class="mb-4 flex flex-wrap items-center gap-3 text-sm text-red-600 dark:text-red-400"
		>
			<p v-if="error">{{ t("notifications.loadFailed") }}</p>
			<p v-else-if="markActionFailed">{{ t("notifications.markReadFailed") }}</p>
			<p v-else-if="deleteFailed">{{ t("notifications.deleteFailed") }}</p>
			<p v-else-if="clearFailed">{{ t("notifications.clearReadFailed") }}</p>
			<button
				v-if="error"
				type="button"
				class="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
				@click="load"
			>
				{{ t("common.action.retry") }}
			</button>
			<button
				v-else-if="markActionFailed"
				type="button"
				class="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
				@click="retryMarkRead"
			>
				{{ t("common.action.retry") }}
			</button>
			<button
				v-else-if="deleteFailed"
				type="button"
				class="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
				@click="retryDelete"
			>
				{{ t("common.action.retry") }}
			</button>
			<button
				v-else-if="clearFailed"
				type="button"
				class="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
				@click="clearRead"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<section
			id="notification-preferences"
			v-if="isAuthenticated"
			class="scroll-mt-24 mb-8 rounded-xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
		>
			<h2 class="flex items-center gap-2 text-sm font-semibold text-gray-900 dark:text-gray-100">
				<Icon icon="lucide:settings-2" class="w-4 h-4 text-amber-500" />
				{{ t("notifications.prefs.title") }}
			</h2>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ t("notifications.prefs.subtitle") }}
			</p>
			<p
				v-if="prefsLoading"
				class="mt-4 flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400"
			>
				<Icon
					icon="lucide:loader-2"
					class="w-4 h-4 animate-spin"
					aria-hidden="true"
					role="presentation"
				/>
				{{ t("notifications.prefs.loading") }}
			</p>
			<ul v-else class="mt-4 space-y-4">
				<li v-for="row in prefRows" :key="row.key" class="flex items-start justify-between gap-4">
					<div class="flex items-start gap-3">
						<Icon :icon="row.icon" class="w-5 h-5 mt-0.5 shrink-0 text-amber-500" />
						<div>
							<p class="text-sm font-medium text-gray-900 dark:text-gray-100">{{ row.label }}</p>
							<p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">{{ row.desc }}</p>
						</div>
					</div>
					<div class="flex items-center gap-2">
						<!-- Per-row in-flight indicator (deep-dive finding): while a save
                 round-trips, every toggle is disabled to serialize the requests,
                 but the touched row needs to say SO — a bare disable looked like
                 the tap did nothing (the switch flips optimistically in
                 togglePref, then this spinner marks the persistence). -->
						<span
							v-if="prefsSaving === row.key"
							class="flex items-center justify-center w-5 h-5 text-amber-500"
							role="status"
							:aria-label="t('notifications.prefs.saving')"
						>
							<Icon
								icon="lucide:loader-2"
								class="w-4 h-4 animate-spin"
								aria-hidden="true"
								role="presentation"
								data-testid="pref-saving"
							/>
						</span>
						<button
							type="button"
							role="switch"
							:aria-checked="row.on ? 'true' : 'false'"
							:aria-label="row.label"
							:disabled="prefsSaving !== null || digestLanguageSaving"
							class="relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-60"
							:class="row.on ? 'bg-amber-500' : 'bg-gray-200 dark:bg-gray-700'"
							@click="togglePref(row.key)"
						>
							<span
								class="inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform duration-200"
								:class="row.on ? 'translate-x-[22px]' : 'translate-x-0.5'"
							/>
						</button>
					</div>
				</li>
			</ul>
			<div v-if="prefs" class="mt-5 pt-4 border-t border-gray-100 dark:border-gray-800">
				<label class="flex flex-wrap items-center justify-between gap-3 text-sm">
					<span>
						<span class="block font-medium text-gray-900 dark:text-gray-100">
							{{ t("notifications.prefs.digestLanguage.label") }}
						</span>
						<span class="mt-0.5 block text-xs text-gray-500 dark:text-gray-400">
							{{ t("notifications.prefs.digestLanguage.desc") }}
						</span>
					</span>
					<select
						data-testid="notification-digest-language"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-xs text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-amber-500 disabled:opacity-60"
						:value="prefs.digest_language ?? 'all'"
						:disabled="prefsSaving !== null || digestLanguageSaving"
						@change="saveDigestLanguage"
					>
						<option value="all">{{ t("notifications.prefs.digestLanguage.all") }}</option>
						<option value="zh">{{ t("notifications.prefs.digestLanguage.zh") }}</option>
						<option value="en">{{ t("notifications.prefs.digestLanguage.en") }}</option>
					</select>
				</label>
				<p
					v-if="digestLanguageError"
					role="alert"
					class="mt-2 text-xs text-red-600 dark:text-red-400"
				>
					{{ t("common.errors.network") }}
				</p>
			</div>
			<p
				v-if="prefsError"
				class="mt-3 flex flex-wrap items-center gap-2 text-xs text-red-600 dark:text-red-400"
			>
				{{ t("common.errors.network") }}
				<button
					type="button"
					:disabled="prefsLoading"
					class="px-2 py-1 rounded-lg text-[11px] font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
					@click="loadPrefs"
				>
					{{ t("common.action.retry") }}
				</button>
			</p>
		</section>

		<div
			v-if="isAuthenticated && !error"
			class="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 px-4 py-3"
		>
			<label class="inline-flex items-center gap-2 text-sm text-gray-700 dark:text-gray-200">
				<input
					v-model="unreadOnly"
					data-testid="notification-filter-unread"
					type="checkbox"
					class="rounded border-gray-300 accent-amber-600"
					@change="applyFilters"
				/>
				{{ t("notifications.filters.unreadOnly") }}
			</label>
			<label class="inline-flex items-center gap-2 text-sm text-gray-700 dark:text-gray-200">
				<span>{{ t("notifications.filters.kind") }}</span>
				<select
					v-model="selectedKind"
					data-testid="notification-filter-kind"
					class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-xs focus:outline-none focus:ring-2 focus:ring-amber-500"
					@change="applyFilters"
				>
					<option value="">{{ t("notifications.filters.allKinds") }}</option>
					<option v-for="kind in FILTER_KINDS" :key="kind" :value="kind">
						{{ t(`notifications.kind.${kind}`) }}
					</option>
				</select>
			</label>
			<button
				v-if="hasReadItems"
				type="button"
				data-testid="notification-clear-read"
				:disabled="clearingRead"
				class="ml-auto inline-flex items-center gap-1 rounded-lg border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
				@click="clearRead"
			>
				<Icon
					:icon="clearingRead ? 'lucide:loader-2' : 'lucide:trash-2'"
					class="w-3.5 h-3.5"
					:class="{ 'animate-spin': clearingRead }"
					aria-hidden="true"
				/>
				{{
					clearingRead
						? t("notifications.filters.clearingRead")
						: t("notifications.filters.clearRead")
				}}
			</button>
		</div>

		<div v-if="loading" class="py-12 text-center text-gray-400">
			<Icon icon="lucide:loader-2" class="w-8 h-8 animate-spin mx-auto" />
		</div>

		<!-- A failed initial load must NOT masquerade as an empty inbox: when error
         is set the banner above already explains + offers retry, so neither the
         "no notifications" empty state nor an empty list renders beneath it. -->
		<div v-else-if="!error && items.length === 0" class="py-16 text-center">
			<Icon
				icon="lucide:bell-off"
				class="w-12 h-12 text-gray-300 dark:text-gray-700 mx-auto mb-4"
			/>
			<p class="text-lg font-semibold text-gray-700 dark:text-gray-300">
				{{ hasActiveFilter ? t("notifications.emptyFiltered") : t("notifications.empty") }}
			</p>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ hasActiveFilter ? t("notifications.emptyFilteredDesc") : t("notifications.emptyDesc") }}
			</p>
			<button
				v-if="hasActiveFilter"
				type="button"
				class="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-gray-200 dark:border-gray-700 px-3 py-1.5 text-sm font-medium text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="clearFilters"
			>
				{{ t("notifications.clearFilter") }}
			</button>
		</div>

		<ul v-else-if="!error" class="space-y-3">
			<li
				v-for="item in items"
				:key="item.id"
				class="rounded-xl border transition-colors"
				:class="
					item.read
						? 'border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900'
						: 'border-amber-200 dark:border-amber-900/60 bg-amber-50/50 dark:bg-amber-950/20'
				"
			>
				<!-- With a URL the row is a link; without one it falls back to a
             focusable row that still marks-read on activation — a bare .url-less
             anchor (href=undefined) was neither focusable nor keyboard-
             activatable, a dead interactive-looking row (deep-dive finding).
             The mark-read control must NOT nest inside the link (invalid HTML,
             two focus stops in one row) — it is a sibling in the flex row. -->
				<div class="flex items-stretch">
					<component
						:is="item.url ? 'a' : 'button'"
						:href="item.url || undefined"
						:type="item.url ? undefined : 'button'"
						class="flex items-start gap-3 p-4 text-left flex-1 min-w-0 rounded-l-xl hover:bg-gray-50 dark:hover:bg-gray-800/50 transition-colors focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:outline-none focus-visible:z-10"
						@click="item.url ? followNotification($event, item) : markRead(item)"
					>
						<Icon :icon="kindIcon(item.kind)" class="w-5 h-5 mt-0.5 shrink-0 text-amber-500" />
						<div class="min-w-0 flex-1">
							<div class="flex items-center gap-2">
								<span class="text-sm text-amber-800 dark:text-amber-300">{{
									kindLabel(item)
								}}</span>
								<span
									v-if="!item.read"
									class="shrink-0 text-[10px] uppercase tracking-wide text-amber-700 dark:text-amber-400"
								>
									{{ t("notifications.unread") }}
								</span>
							</div>
							<p class="mt-0.5 text-sm font-medium text-gray-900 dark:text-gray-100">
								{{ item.title }}
							</p>
							<p v-if="item.body" class="mt-0.5 text-sm text-gray-500 dark:text-gray-400">
								{{ item.body }}
							</p>
							<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">{{ timeLabel(item) }}</p>
						</div>
					</component>
					<button
						v-if="!item.read && item.url"
						type="button"
						:disabled="markingIds.has(item.id)"
						:aria-label="t('notifications.markRead')"
						class="shrink-0 self-center p-4 text-xs font-medium whitespace-nowrap text-amber-800 dark:text-amber-300 hover:text-amber-900 dark:hover:text-amber-200 hover:bg-amber-50 dark:hover:bg-amber-950/40 rounded-r-xl disabled:opacity-60 disabled:cursor-not-allowed transition-colors focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:outline-none"
						@click.stop="markRead(item)"
					>
						<span v-if="markingIds.has(item.id)" class="inline-flex items-center gap-1">
							<Icon
								icon="lucide:loader-2"
								class="w-3 h-3 animate-spin"
								aria-hidden="true"
								role="presentation"
							/>
						</span>
						<template v-else>{{ t("notifications.markRead") }}</template>
					</button>
					<!-- Delete the row: the durable inbox had no prune
               path, so consumed rows accumulated forever. A sibling to the link
               (like mark-read) so it never nests in invalid HTML; scoped
               in-flight state disables it while deleting. -->
					<button
						type="button"
						:disabled="deletingIds.has(item.id)"
						:aria-label="t('notifications.deleteRow')"
						class="shrink-0 self-center p-4 text-xs font-medium whitespace-nowrap text-gray-500 dark:text-gray-400 hover:text-red-600 dark:hover:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/40 rounded-r-xl disabled:opacity-60 disabled:cursor-not-allowed transition-colors focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:outline-none"
						@click.stop="deleteRow(item)"
					>
						<Icon
							v-if="deletingIds.has(item.id)"
							icon="lucide:loader-2"
							class="w-3 h-3 animate-spin"
							aria-hidden="true"
							role="presentation"
						/>
						<Icon
							v-else
							icon="lucide:trash-2"
							class="w-3.5 h-3.5"
							aria-hidden="true"
							role="presentation"
						/>
					</button>
				</div>
			</li>
		</ul>

		<!-- Load-more: a paged inbox must not trap older notifications behind the
         first 100 (bounded reachability, deep-dive finding). A failure keeps
         the rows already shown and offers retry instead of a dead end. -->
		<LoadMoreButton
			v-if="hasMore"
			:loading="loadingMore"
			:label="t('notifications.loadMore')"
			:loading-label="t('notifications.loadingMore')"
			:error-text="loadMoreError ? t('common.errors.network') : undefined"
			retry-on-error
			@click="loadMore"
		/>
	</div>
</template>
