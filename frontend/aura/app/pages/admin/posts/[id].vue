<script setup lang="ts">
import { onBeforeRouteLeave } from "vue-router";
import type {
	AdminPostDetail,
	AdminPostTranslationItem,
	PostCreate,
	PostForm,
	PostUpdate,
} from "~~/api/admin/posts";
import {
	createAdminPost,
	createPostPreviewLink,
	fetchAdminPostMarkdown,
	updateAdminPost,
	useAdminPost,
} from "~~/api/admin/posts";
import { notifyPushSubscribers } from "~~/api/admin/push";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminSeries } from "~~/api/admin/series";
import { useAdminCategories, useAdminTags } from "~~/api/admin/taxonomy";
import { useAdminAuthors, useCurrentAdmin } from "~~/api/admin/users";
import type { ContentLanguage } from "~~/api/contracts/shared";
import { useSiteInfo } from "~~/api/site";
import { parseApiDate } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import { useAdminTitle } from "~~/composables/useSeo";
import { copyToClipboard } from "~~/utils/clipboard";
import { downloadText } from "~~/utils/download";
import { generateSlug } from "~~/utils/slug";
import PostEditorContent from "~~/components/PostEditorContent.vue";
import PostEditorHeadFields from "~~/components/PostEditorHeadFields.vue";
import PostEditorPublishFields from "~~/components/PostEditorPublishFields.vue";
import PostEditorTaxonomyFields from "~~/components/PostEditorTaxonomyFields.vue";
import PostPreviewLinksPanel from "~~/components/PostPreviewLinksPanel.vue";
import PostPublicationManifestPanel from "~~/components/PostPublicationManifestPanel.vue";
import PostReadingTrend from "~~/components/PostReadingTrend.vue";
import PostRevisionPanel from "~~/components/PostRevisionPanel.vue";
import PostTemplatesPanel from "~~/components/PostTemplatesPanel.vue";
import PostTranslationsPanel from "~~/components/PostTranslationsPanel.vue";
import { experimentEnabled } from "~~/utils/experiments";
import {
	clearOfflinePostDraft,
	readOfflinePostDraft,
	sanitizeOfflineDraftForm,
	writeOfflinePostDraft,
} from "~~/composables/useOfflinePostDraft";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
const route = useRoute();
const isNew = route.params.id === "new";
const postId = isNew ? null : Number.parseInt(route.params.id as string, 10);

// Every independent editor dependency starts before the first await so the
// client-only /admin editor loads taxonomy, authors, current admin, site
// metadata and the post concurrently instead of serially.
const siteInfoQuery = useSiteInfo();
const categoriesQuery = useAdminCategories();
const tagsQuery = useAdminTags();
const seriesQuery = useAdminSeries();
const authorsQuery = useAdminAuthors();
const currentAdminQuery = useCurrentAdmin();
const adminPostQuery = postId ? useAdminPost(postId) : null;
const { data: siteInfo } = await siteInfoQuery;
const aiTranslationEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).aiTranslationEnabled,
);
const aiSummaryEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).aiSummaryEnabled,
);
const aiReviewEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).aiReviewEnabled,
);
const publicationManifestEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).publicationManifestEnabled,
);
const defaultLanguage = computed<ContentLanguage>(
	() => siteInfo.value?.default_post_language ?? "zh",
);

useAdminTitle("admin.postEdit.seoTitle");

// Post identity is a setup-time snapshot (route.params.id). After the first
// auto-save of a /admin/posts/new session the address bar is pointed at the
// created draft (navigateTo replace), but isNew/postId stay frozen — so the
// heading kept saying "New Post" and version history never appeared until a
// full reload (review finding). hydratedId bridges that gap: once a draft id
// exists, the post behaves as an existing post for all UI purposes.
const hydratedId = ref<number | null>(null);
const effIsNew = computed(() => isNew && hydratedId.value === null);
const currentPostId = computed<number | null>(() =>
	effIsNew.value ? null : (postId ?? hydratedId.value),
);

const formData = ref<PostForm>({
	title: "",
	slug: "",
	language: defaultLanguage.value,
	content: "",
	excerpt: "",
	published: false,
	pinned: false,
	// Comments open by default; closing hides the form but keeps existing comments.
	comments_enabled: true,
	publish_at: null,
	category_id: undefined,
	tag_ids: [],
	cover_image: undefined,
	series_id: undefined,
	series_order: 0,
	// Author attribution: undefined until the author
	// options resolve; the current-admin watcher then defaults new posts to
	// the writing admin and the postData watcher pre-selects an existing post.
	author_id: undefined,
});
const isSubmitting = ref(false);
const submitError = ref<string | null>(null);
// Inline "saved" flash for a manual save of an EXISTING post: saving
// no longer navigates away, so the operator needs an explicit confirmation the
// save landed. Auto-clears after a few seconds.
const saveSuccess = ref(false);
let saveSuccessTimer: ReturnType<typeof setTimeout> | undefined;

// Web Push notify-subscribers: only offered on published
// posts; superuser-only on the backend, but the button simply surfaces the
// backend's 403 if this account is an editor.
const isNotifying = ref(false);
const notifyMessage = ref<string | null>(null);
const previewLinkLoading = ref(false);
const previewLinkMessage = ref<string | null>(null);
const previewLinkFailed = ref(false);
const markdownExporting = ref(false);
const markdownExportError = ref<string | null>(null);
let previewLinkTimer: ReturnType<typeof setTimeout> | null = null;

const previewLinksPanel = ref<InstanceType<typeof PostPreviewLinksPanel> | null>(null);
const translations = ref<AdminPostTranslationItem[]>([]);
const manifestPanel = ref<InstanceType<typeof PostPublicationManifestPanel> | null>(null);

async function ensureSavedForPostAction(): Promise<boolean> {
	if (isDirty.value) {
		await waitForAutosaveIdle();
		if (isDirty.value) {
			await runAutosave();
		}
		if (isDirty.value) return false;
	}
	return true;
}

const previewable = computed(() => {
	if (!currentPostId.value) return false;
	if (!formData.value.published) return true;
	const at = parseApiDate(formData.value.publish_at ?? null);
	return !!at && at.getTime() > Date.now();
});

async function exportMarkdown() {
	const id = currentPostId.value;
	if (!id || markdownExporting.value) return;
	markdownExporting.value = true;
	markdownExportError.value = null;
	try {
		const markdown = await fetchAdminPostMarkdown(id);
		downloadText(
			markdown,
			`${formData.value.slug || `post-${id}`}.md`,
			"text/markdown;charset=utf-8",
		);
	} catch {
		markdownExportError.value = t("admin.postEdit.exportMarkdownFailed");
	} finally {
		markdownExporting.value = false;
	}
}

async function copyPreviewLink() {
	const id = currentPostId.value;
	if (!id || !previewable.value || previewLinkLoading.value) return;
	if (previewLinkTimer) clearTimeout(previewLinkTimer);
	previewLinkMessage.value = null;
	previewLinkFailed.value = false;
	previewLinkLoading.value = true;
	try {
		const link = await createPostPreviewLink(id);
		const copied = await copyToClipboard(new URL(link.path, window.location.origin).toString());
		if (!copied) throw new Error("clipboard unavailable");
		previewLinkMessage.value = t("admin.postEdit.previewLinkCopied");
		previewLinkTimer = setTimeout(() => {
			previewLinkMessage.value = null;
		}, 4000);
		previewLinksPanel.value?.refresh();
	} catch {
		previewLinkFailed.value = true;
		previewLinkMessage.value = t("admin.postEdit.previewLinkFailed");
	} finally {
		previewLinkLoading.value = false;
	}
}
// A message box must know whether it holds a success or a failure so it can be
// styled accordingly — a fixed green box shipped failure strings in green
// (deep-dive finding). True when the latest notify attempt failed.
const notifyFailed = ref(false);

// Draft auto-save: edits are auto-persisted to a
// draft after a debounce, with a visible saving/saved state and no lost work
// on leave. Reuses the same create/update admin endpoint as manual save.
const AUTOSAVE_DEBOUNCE_MS = 800;
type AutoSaveStatus = "idle" | "saving" | "saved" | "error";
const autoSaveStatus = ref<AutoSaveStatus>("idle");
const autoSaveError = ref<string | null>(null);
let autosaveTimer: ReturnType<typeof setTimeout> | null = null;
let autosaveInFlight = false;
let autosaveQueued = false;
/** True while a route-leave flush is running: the "point the address bar at
 * the created draft" redirect must then be skipped — we're already navigating
 * somewhere else, and calling navigateTo mid-leave fights the pending nav. */
let isLeavingRoute = false;
/** Id of the draft created from a /admin/posts/new session (postId is null). */
let autosavedId: number | null = null;
/** Manual-Save callers parked until the autosave pipeline drains. */
let autosaveWaiters: Array<() => void> = [];
/** Bounded wait cap for waitForAutosaveIdle: a hung in-flight autosave (fetch
 *  never settles) must not leave the Save button dead forever (deep-dive). */
const AUTOSAVE_WAIT_TIMEOUT_MS = 3000;
/** Resolve when no autosave is in flight and none is queued. handleSubmit
 *  awaits this when a manual Save lands while the first autosave-create of a
 *  /new session is still running: autosavedId isn't set yet, and the naive
 *  create-vs-update decision below would fire a SECOND create with the
 *  identical slug → backend 422 (deep-dive finding). Falls back to the create
 *  path after a cap if the autosave hangs, so the submit can't stall forever. */
function waitForAutosaveIdle(): Promise<void> {
	if (!autosaveInFlight && !autosaveQueued) return Promise.resolve();
	return new Promise((resolve) => {
		const waiter = () => resolve();
		autosaveWaiters.push(waiter);
		setTimeout(() => {
			const i = autosaveWaiters.indexOf(waiter);
			if (i >= 0) autosaveWaiters.splice(i, 1);
			resolve();
		}, AUTOSAVE_WAIT_TIMEOUT_MS);
	});
}

// Unsaved-changes guard state. Declared before the postData
// watch below, whose immediate:true callback needs loadedSnapshot at setup time.
const isDirty = ref(false);
let loadedSnapshot = "";
function snapshot(): string {
	return JSON.stringify(formData.value);
}

// Offline draft fallback: keep a local snapshot while dirty so losing the
// network or closing the tab before autosave lands never drops edits. A
// recoverable snapshot from an earlier visit is surfaced explicitly instead of
// silently overwriting the server copy.
const OFFLINE_DRAFT_DEBOUNCE_MS = 300;
const offlineDraft = ref<{ savedAt: string; form: PostForm } | null>(null);
const offlineDraftSavedAt = ref<string | null>(null);
let offlineDraftTimer: ReturnType<typeof setTimeout> | null = null;
let offlineDraftCheckedScope: string | null = null;
let offlineDraftSuppressed = false;

function draftScope(): string {
	const id = currentPostId.value;
	return id == null ? "new" : String(id);
}

function cancelOfflineDraftTimer(): void {
	if (offlineDraftTimer) {
		clearTimeout(offlineDraftTimer);
		offlineDraftTimer = null;
	}
}

function persistOfflineDraft(): void {
	if (!isDirty.value || loadedSnapshot === "") return;
	offlineDraftSavedAt.value = writeOfflinePostDraft(draftScope(), formData.value);
}

function scheduleOfflineDraft(): void {
	cancelOfflineDraftTimer();
	offlineDraftTimer = setTimeout(() => {
		offlineDraftTimer = null;
		persistOfflineDraft();
	}, OFFLINE_DRAFT_DEBOUNCE_MS);
}

function clearCurrentOfflineDraft(): void {
	cancelOfflineDraftTimer();
	clearOfflinePostDraft(draftScope());
	offlineDraftSavedAt.value = null;
}

function checkOfflineDraft(): void {
	const scope = draftScope();
	if (offlineDraftCheckedScope === scope) return;
	offlineDraftCheckedScope = scope;
	const draft = readOfflinePostDraft(scope);
	if (!draft) return;
	const restored = sanitizeOfflineDraftForm(draft.form, formData.value);
	if (JSON.stringify(restored) === snapshot()) {
		clearOfflinePostDraft(scope);
		return;
	}
	offlineDraft.value = { savedAt: draft.savedAt, form: restored };
	offlineDraftSavedAt.value = draft.savedAt;
}

function restoreOfflineDraft(): void {
	if (!offlineDraft.value) return;
	const restored = offlineDraft.value.form;
	offlineDraft.value = null;
	formData.value = restored;
	offlineDraftSavedAt.value = writeOfflinePostDraft(draftScope(), restored);
}

function discardOfflineDraft(): void {
	offlineDraft.value = null;
	clearCurrentOfflineDraft();
}

function formatOfflineDraftTime(savedAt: string): string {
	const parsed = parseApiDate(savedAt);
	if (!parsed) return savedAt;
	return parsed.toLocaleString(localeTag(locale.value), {
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
	});
}

/** Normalize form → wire payload: empty `publish_at` and unset category/series become explicit nulls for clearing fields. */
function serializePayload(): PostUpdate {
	// Spread of the Partial form needs no cast; the honest type keeps a future
	// `payload.title.trim()` from compiling cleanly on a form that can be empty
	// (review finding — the old `as PostCreate` over-claimed required fields).
	const payload = { ...formData.value };
	payload.publish_at = payload.publish_at ? toUtcNaiveIso(payload.publish_at) : null;
	payload.category_id = payload.category_id ?? null;
	payload.series_id = payload.series_id ?? null;
	return payload;
}

/**
 * The backend CREATE schema takes tag names (`tags: list[str]`), while UPDATE
 * takes `tag_ids` (backend/app/schemas.py PostCreate vs PostUpdate). The tag
 * picker edits ids, so translate ids→names for a create — otherwise a fast
 * Save on a new post silently drops the just-selected tags (deep-dive finding).
 * The `as PostCreate` is the single boundary where the create contract asserts
 * completeness (title/slug/content guarded by the call sites).
 */
function withCreateTags(payload: PostUpdate): PostCreate {
	const tagIds = payload.tag_ids ?? [];
	const { tag_ids: _tagIds, ...rest } = payload;
	return {
		...rest,
		tags: tags.value.filter((tag) => tagIds.includes(tag.id)).map((tag) => tag.name),
	} as PostCreate;
}
const categories = ref<Array<{ id: number; name: string }>>([]);
const tags = ref<Array<{ id: number; name: string }>>([]);
const series = ref<Array<{ id: number; title: string; slug: string }>>([]);
const existingPost = ref<AdminPostDetail | null>(null);

const [
	{ data: catsData, error: catsError, refresh: refreshCategories },
	{ data: tagsData, error: tagsError, refresh: refreshTags },
	{ data: seriesData, error: seriesError, refresh: refreshSeries },
] = await Promise.all([categoriesQuery, tagsQuery, seriesQuery]);
// Series list for the membership dropdown. The admin keeps
// the option to create series on the /admin/series page; here a post is simply
// assigned into an existing series with a 0-based position.

// A failed taxonomy fetch must NOT silently leave empty pickers (the author
// would assign nothing believing the lists were empty) — surface it + retry.
const taxonomyFailed = computed(
	() => !!catsError.value || !!tagsError.value || !!seriesError.value,
);
function retryTaxonomy() {
	void refreshCategories();
	void refreshTags();
	void refreshSeries();
}

// Author attribution: any admin can pick who a post is
// attributed to — the writing admin by default (POST defaults to it anyway),
// or any admin with a public pen name, the only assignable public writers.
// Pen-named admins come from /api/admin/authors (admin-auth, deliberately not
// superuser-only like /users, so editors can attribute posts); the current
// account is offered as "me" — its own pen name, or a neutral label when it
// has none, and never the login username (no-oracle posture).
const [
	{ data: adminAuthors, error: authorsError, refresh: refreshAuthors },
	{ data: currentAdmin },
] = await Promise.all([authorsQuery, currentAdminQuery]);
const authorOptions = computed<{ id: number; label: string }[]>(() => {
	const list = adminAuthors.value ?? [];
	const self = currentAdmin.value;
	if (!self) return list.map((a) => ({ id: a.id, label: a.display_name }));
	const selfLabel = self.display_name ?? t("admin.postEdit.authorSelf");
	return [
		{ id: self.id, label: selfLabel },
		...list.filter((a) => a.id !== self.id).map((a) => ({ id: a.id, label: a.display_name })),
	];
});
// New-post default: the writing admin. Guarded so a late-arriving /me response
// never stomps an author the operator already chose; for existing posts the
// postData watcher pre-selects the stored author (author_id ?? me).
watch(
	() => currentAdmin.value?.id,
	(id) => {
		if (id == null || (formData.value.author_id ?? null) != null) return;
		formData.value.author_id = id;
	},
	{ immediate: true },
);

watch(
	() => catsData.value,
	(val) => {
		if (val) categories.value = val;
	},
	{ immediate: true },
);
watch(
	() => tagsData.value,
	(val) => {
		if (val) tags.value = val;
	},
	{ immediate: true },
);
watch(
	() => seriesData.value,
	(val) => {
		if (val) series.value = val;
	},
	{ immediate: true },
);

const {
	data: postData,
	pending: postPending,
	error: postError,
	refresh: postRefresh,
} = adminPostQuery
	? await adminPostQuery
	: {
			data: ref(null) as any,
			pending: ref(false) as any,
			error: ref(null) as any,
			refresh: (() => {}) as any,
		};

watch(
	() => postData.value,
	(val) => {
		if (val) {
			existingPost.value = val;
			translations.value = val.translations ?? [];
			formData.value = {
				title: val.title || "",
				slug: val.slug || "",
				language: val.language ?? defaultLanguage.value,
				content: val.content || "",
				excerpt: val.excerpt || "",
				published: val.published,
				pinned: val.pinned,
				comments_enabled: val.comments_enabled ?? true,
				publish_at: toLocalInputValue(val.publish_at),
				category_id: val.category_id || undefined,
				tag_ids: val.tag_ids || [],
				cover_image: val.cover_image || undefined,
				series_id: val.series_id || undefined,
				series_order: val.series_order ?? 0,
				// Existing post: pre-select its stored author (fall back to the
				// writing admin for pre-attribution posts).
				author_id: val.author_id ?? currentAdmin.value?.id ?? undefined,
			};
			loadedSnapshot = snapshot();
			isDirty.value = false;
			checkOfflineDraft();
		}
	},
	{ immediate: true },
);

// publish_at round-trip helpers. The backend stores/publishes publish_at as a
// naive-UTC datetime (see crud.utc_now_naive), while the datetime-local input
// edits in the browser's local wall-clock. These convert between the two so a
// scheduled time is the same instant regardless of the admin's timezone
//.
function toLocalInputValue(utcIso: string | null): string {
	if (!utcIso) return "";
	// Backend returns naive UTC (no zone suffix). Treat it as UTC so the
	// browser converts to the admin's local wall-clock for editing.
	const d = new Date(utcIso.endsWith("Z") || utcIso.includes("+") ? utcIso : `${utcIso}Z`);
	if (Number.isNaN(d.getTime())) return "";
	const pad = (n: number) => String(n).padStart(2, "0");
	return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function toUtcNaiveIso(localValue: string): string {
	if (!localValue) return "";
	// datetime-local yields local wall-clock; Date interprets it as local and
	// toISOString() converts to UTC. Truncate to minute precision to match the
	// input granularity and keep the naive-UTC storage contract.
	const d = new Date(localValue);
	if (Number.isNaN(d.getTime())) return "";
	return `${d.toISOString().slice(0, 16)}:00`;
}

// Clearing the series membership drops the order back to 0 (a standalone post
// must not carry a stale position into the payload).
watch(
	() => formData.value.series_id,
	(val) => {
		if (val === undefined || val === null) formData.value.series_order = 0;
	},
);

// Track edits against the loaded snapshot and warn on tab-close/reload
// (beforeunload) and SPA navigation (route leave) so a long draft is never
// lost silently. isDirty/loadedSnapshot/snapshot are declared
// above with the other state.
watch(
	formData,
	() => {
		if (loadedSnapshot !== "" && snapshot() !== loadedSnapshot) {
			isDirty.value = true;
			scheduleAutosave();
			scheduleOfflineDraft();
		}
	},
	{ deep: true },
);

/** Debounce a pending auto-save so bursts of keystrokes coalesce into one. */
function scheduleAutosave() {
	if (autosaveTimer) clearTimeout(autosaveTimer);
	autosaveTimer = setTimeout(() => {
		autosaveTimer = null;
		void runAutosave();
	}, AUTOSAVE_DEBOUNCE_MS);
}

/**
 * Persist the current form to a draft without an explicit save. For a brand
 * new post (postId null) the first auto-save creates the draft via the normal
 * create endpoint; later auto-saves update it. Newer edits that arrive while a
 * save is in flight are queued and re-run so the latest state is never lost.
 */
async function runAutosave() {
	if (autosaveInFlight) {
		autosaveQueued = true;
		return;
	}
	if (isSubmitting.value || isNotifying.value) return;
	if (!isDirty.value) return;

	// Snapshot the form exactly as it's about to be persisted (all of this is
	// synchronous, so the form cannot change between this capture and the
	// payload spread below). On completion we reload from THIS capture, not the
	// live form: keystrokes typed while the request was in flight were never
	// persisted, and loading snapshot() would wrongly clear dirty and mark that
	// lost tail as "saved" — disabling the beforeunload/route-leave guards too
	// (regression found in the deep-dive re-audit).
	const startedSnapshot = snapshot();
	const draftScopeAtStart = draftScope();

	const payload = serializePayload();
	// Snapshot of exactly what we're about to persist, used below to decide
	// whether it's safe to point the address bar at the created draft.
	const savedSnapshot = JSON.stringify(payload);

	let targetId: number | null = postId;
	if (targetId === null) {
		// First auto-save of a new post: need a draft to exist first. Skip
		// until there's a title (so we can derive the required ASCII slug) —
		// an empty new form has nothing worth persisting.
		targetId = autosavedId;
		if (targetId === null) {
			if (!payload.title) return;
			if (!payload.slug) payload.slug = generateSlug(payload.title);
			if (!payload.slug) return;
		}
	}

	autosaveInFlight = true;
	autoSaveStatus.value = "saving";
	autoSaveError.value = null;
	try {
		// These commands resolve to the created/updated post id on success and
		// reject with a FetchError (whose .data.detail carries 422 messages) on
		// failure, so no .data.value/.error.value ref reading is needed.
		const created =
			targetId === null
				? await createAdminPost(withCreateTags(payload))
				: await updateAdminPost(targetId, payload);
		const createdId = created.id;
		if (targetId === null && createdId !== null) {
			autosavedId = createdId;
			hydratedId.value = createdId;
			// Point the address bar at the newly created draft so a manual
			// refresh doesn't re-create a second draft — but only when the
			// form still matches what we just saved, so a remount can't drop
			// keystrokes that arrived while the request was in flight, and
			// never during a route-leave flush (we're already navigating away;
			// redirecting mid-leave would fight the pending navigation).
			// Compare via serializePayload(), not snapshot(): the saved payload
			// has publish_at normalized to UTC-naive, so the raw local string
			// comparison never equaled once a publish_at was set and the
			// address bar was never pointed at the draft (deep-dive finding).
			if (JSON.stringify(serializePayload()) === savedSnapshot && !isLeavingRoute) {
				navigateTo(`/admin/posts/${createdId}`, { replace: true });
			}
		}
		loadedSnapshot = startedSnapshot;
		// Recompute dirty against what was actually persisted: any edits that
		// arrived mid-flight remain dirty so the debounce/queue flushes them and
		// the unload guards stay armed. The queued re-run then flips the status.
		isDirty.value = snapshot() !== startedSnapshot;
		autoSaveStatus.value = isDirty.value ? "saving" : "saved";
		if (draftScope() !== draftScopeAtStart) clearOfflinePostDraft(draftScopeAtStart);
		if (isDirty.value) {
			persistOfflineDraft();
		} else {
			clearCurrentOfflineDraft();
		}
		// A saved status/publish_at change revokes or re-scopes preview links;
		// refresh the active-link list instead of leaving stale entries.
		previewLinksPanel.value?.refresh();
		manifestPanel.value?.refresh();
	} catch (err) {
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		autoSaveError.value = typeof detail === "string" ? detail : t("admin.postEdit.autoSaveError");
		autoSaveStatus.value = "error";
		persistOfflineDraft();
	} finally {
		autosaveInFlight = false;
		if (autosaveQueued) {
			autosaveQueued = false;
			if (autosaveTimer) clearTimeout(autosaveTimer);
			void runAutosave();
		}
		// A queued re-run re-arms autosaveInFlight synchronously at its top, so
		// this drain check is only true once the whole pipeline has truly
		// settled — and only then are parked manual-Save waiters released.
		if (!autosaveInFlight && !autosaveQueued && autosaveWaiters.length > 0) {
			const waiters = autosaveWaiters;
			autosaveWaiters = [];
			for (const resolve of waiters) resolve();
		}
	}
}

function onBeforeUnload(e: BeforeUnloadEvent) {
	// Best-effort flush on unload; the native prompt below still guards the
	// (already-saved) state and lets the author choose not to lose anything.
	if (isDirty.value) persistOfflineDraft();
	if (isDirty.value) void runAutosave();
	if (isDirty.value) {
		e.preventDefault();
		e.returnValue = "";
	}
}

onMounted(() => {
	// The native close/refresh guard MUST apply to every post, existing or new:
	// hard-refreshing an edited, previously-saved draft is the highest-value
	// save path and was previously unprotected (the guard only registered for
	// new posts — deep-dive finding). Existing posts get their snapshot in the
	// postData watch; new posts snapshot the empty form here.
	if (!postId) {
		loadedSnapshot = snapshot();
		checkOfflineDraft();
	}
	window.addEventListener("beforeunload", onBeforeUnload);
});

onBeforeUnmount(() => {
	if (autosaveTimer) clearTimeout(autosaveTimer);
	cancelOfflineDraftTimer();
	if (isDirty.value && !discardRequested.value && !offlineDraftSuppressed) {
		persistOfflineDraft();
	}
	window.removeEventListener("beforeunload", onBeforeUnload);
});

onBeforeRouteLeave(async () => {
	// Cancel explicitly discards in-memory edits: no flush, no prompt.
	if (discardRequested.value) return true;
	if (!isDirty.value) return true;
	// Otherwise persist before leaving and AWAIT the result — a flush that fails
	// (network blip / 422) must not silently drop the draft past the route
	// change. Only when the save genuinely did not land do we ask.
	isLeavingRoute = true;
	if (autosaveTimer) clearTimeout(autosaveTimer);
	await runAutosave();
	if (isDirty.value) {
		// The flush didn't clear dirty (it failed or couldn't run): surface the
		// loss the fire-and-forget version hid. Fall back to allowing the
		// departure when confirm is unavailable (non-browser / test harness).
		const confirmed =
			typeof window !== "undefined" && typeof window.confirm === "function"
				? window.confirm(t("admin.postEdit.confirmDiscard"))
				: true;
		if (confirmed) {
			offlineDraftSuppressed = true;
			offlineDraft.value = null;
			clearCurrentOfflineDraft();
		}
		return confirmed;
	}
	return true;
});

async function handleSubmit(e: Event) {
	e.preventDefault();
	// Re-entry guard for the handler itself: the Save button is disabled while
	// isSubmitting, but Enter-in-form / a double click races the disabled
	// attribute patch — same class as the taxonomy create forms (deep-dive).
	// The flag is flipped BEFORE the autosave wait below: an awaits leaves a
	// window where a second submit re-enters past a top-only guard (review
	// finding on the race work).
	if (isSubmitting.value) return;
	isSubmitting.value = true;
	submitError.value = null;

	try {
		// A manual Save landing while the first autosave-create of a /new
		// session is still in flight must not race it: autosavedId isn't set
		// yet, so the naive targetId below would be null → a SECOND create with
		// the identical slug → backend 422. Let the autosave pipeline drain
		// first (it sets autosavedId from the create's response), then target
		// that draft.
		if ((autosaveInFlight || autosaveQueued) && (postId ?? autosavedId) === null) {
			await waitForAutosaveIdle();
		}

		// Snapshot the form exactly as this save is about to persist it, mirroring
		// runAutosave: on success we recompute dirtiness against THIS capture, not
		// the live form, so keystrokes that land while the request is in flight are
		// never mislabeled "saved".
		const startedSnapshot = snapshot();
		const draftScopeAtStart = draftScope();
		const payload = serializePayload();
		// New posts start with an empty slug, which fails the backend schema
		// pattern (^[a-z0-9]+(?:-[a-z0-9]+)*$) with a 422. Generate one from the
		// title so a plain "fill title + content, save" flow always works.
		if (isNew && !payload.slug && payload.title) {
			payload.slug = generateSlug(payload.title);
		}

		// These commands reject with a FetchError on HTTP failure (422 detail
		// lands in .data.detail); success resolves with the persisted post id.
		// A new post whose auto-save already created the draft lives under
		// `autosavedId` — isNew/postId are setup-time consts, so after the
		// address bar was pointed at /admin/posts/{id} this instance still sees
		// postId === null and a plain create would regenerate the identical slug
		// and 400 "Slug already exists" (or duplicate the post with a different
		// slug). Save INTO the autosaved draft instead. (CRITICAL deep-dive)
		const targetId = postId ?? autosavedId;
		if (targetId === null) {
			const created = await createAdminPost(withCreateTags(payload));
			// Stamp the created draft exactly like runAutosave does: a manual Save
			// that beat the first autosave-create must not leave autosavedId null,
			// or the next keystroke's autosave re-creates with the identical slug
			// (backend 422) or — if the slug changed — silently duplicates a draft
			//.
			if (created.id !== null) {
				autosavedId = created.id;
				hydratedId.value = created.id;
			}
			previewLinksPanel.value?.refresh();
			// New post saved → keep editing it rather than dropping back to the
			// list page 1 (where a fresh draft isn't even visible under
			// created_at-desc ordering). Landing on its editor (via /new's SPA
			// form address) preserves the author's context.
			navigateTo(`/admin/posts/${created.id}`, { replace: true });
		} else {
			await updateAdminPost(targetId, payload);
			// A status/publish_at change revokes preview links server-side; refresh
			// the list so no stale live-looking link remains on screen.
			previewLinksPanel.value?.refresh();
			manifestPanel.value?.refresh();
			// Existing post saved → STAY in the editor. The old always-navigate
			// dropped the operator on list page 1 with no confirmation the save
			// landed, and an older post (created_at-desc) wasn't even visible
			// there. Surface an inline success flash and let them keep working or
			// hit Cancel/back explicitly.
			//
			// Clear any flash from an EARLIER save before arming this one (rapid
			// successive saves would otherwise stack duplicate banners), then arm
			// THIS save's timer. The timer must survive the handler's finally —
			// before, the finally unconditionally cleared it, so the green
			// "Saved" flash stayed on screen forever, claiming just-saved over
			// subsequent unsaved edits.
			if (saveSuccessTimer) {
				clearTimeout(saveSuccessTimer);
				saveSuccessTimer = undefined;
			}
			saveSuccess.value = true;
			saveSuccessTimer = setTimeout(() => {
				saveSuccess.value = false;
				saveSuccessTimer = undefined;
			}, 3000);
		}
		// Recompute dirtiness against what was actually persisted, mirroring
		// runAutosave. A blanket isDirty=false here silently drops any keystrokes
		// typed while the save was in flight (the debounce early-returns on a
		// clean flag) AND disarms the beforeunload/route-leave guards for that
		// unflushed tail. Flush the tail through the autosave pipeline, which now
		// targets the known draft id.
		loadedSnapshot = startedSnapshot;
		isDirty.value = snapshot() !== startedSnapshot;
		if (draftScope() !== draftScopeAtStart) clearOfflinePostDraft(draftScopeAtStart);
		if (isDirty.value) {
			autoSaveStatus.value = "saving";
			persistOfflineDraft();
			scheduleAutosave();
		} else {
			autoSaveStatus.value = "saved";
			clearCurrentOfflineDraft();
		}
	} catch (err) {
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		submitError.value = typeof detail === "string" ? detail : t("admin.postEdit.saveError");
		persistOfflineDraft();
		// A FAILED save must not leave an earlier save's success flash on
		// screen — it would claim "just saved" over the error. Clear any
		// pending flash timer (the success path that armed it also cancelled
		// its own old timer beforehand, so this only ever targets a timer from
		// a *previous* successful save).
		if (saveSuccessTimer) {
			clearTimeout(saveSuccessTimer);
			saveSuccessTimer = undefined;
		}
		saveSuccess.value = false;
	} finally {
		isSubmitting.value = false;
		// NOTE: the finally deliberately does NOT clear saveSuccessTimer — the
		// current save's success flash owns it and must auto-hide after ~3s
		//. Only the catch (failed save) or a subsequent save's arming
		// clears it.
	}
}

// Cancel abandons in-memory edits (route-leave skips the flush when this is
// set), so a mis-clicked save never silently persists accidental changes.
const discardRequested = ref(false);
function handleCancel() {
	// Cancel now confirms before discarding unsaved edits, matching the
	// restore-revision and route-leave guards on the same destructive class
	// (deep-dive finding): the Cancel button sits directly beside Save, so a
	// dirty form with autosave failing silently lost every keystroke on click.
	if (isDirty.value && typeof window.confirm === "function") {
		if (!window.confirm(t("admin.postEdit.confirmDiscard"))) return;
	}
	discardRequested.value = true;
	// Mark the leave BEFORE navigating — same flag the autosave bridge checks.
	// Without it, an in-flight autosave (create) that completes after Cancel's
	// nav starts would redirect the address bar back to the created draft,
	// fighting the cancel and stranding the operator on the editor (deep-dive
	// finding).
	isLeavingRoute = true;
	offlineDraftSuppressed = true;
	offlineDraft.value = null;
	clearCurrentOfflineDraft();
	navigateTo("/admin/posts", { replace: true });
}

/**
 * Broadcast a Web Push notification about this published post.
 *
 * The push must carry the PERSISTED post, not the live form: an unsaved
 * title/body edit would be broadcast to every subscriber, and an unsaved slug
 * would deep-link to /posts/{new-slug} that 404s server-side because the slug
 * was never saved. When the form is dirty, flush it through the autosave
 * pipeline first and only broadcast if the save actually landed (deep-dive).
 */
async function handleNotify() {
	// Single-flight: the flush below awaits autosave, and without a top-of-
	// function guard a double-click in that window would run TWO broadcasts to
	// every subscriber. The button's :disabled only paints on the next render.
	if (isNotifying.value) return;
	if (!formData.value.published) return;
	notifyMessage.value = null;
	// A published post without a slug can't be deep-linked; say so instead of
	// silently no-oping (deep-dive finding).
	if (!formData.value.slug) {
		notifyFailed.value = true;
		notifyMessage.value = t("admin.postEdit.notifyRequiresSlug");
		return;
	}
	// Flush unsaved edits BEFORE broadcasting: a notify is a broadcast to every
	// subscriber, so it must never send the in-memory draft (unsaved title/body
	// or a slug that has not been persisted — the push would deep-link to a 404).
	if (isDirty.value) {
		if ((autosaveInFlight || autosaveQueued) && (postId ?? autosavedId) === null) {
			await waitForAutosaveIdle();
		}
		await runAutosave();
		if (isDirty.value) {
			// The flush didn't land (network blip / 422) — notifying now would
			// broadcast unsaved content. Refuse and surface the failure instead.
			notifyFailed.value = true;
			notifyMessage.value = t("admin.postEdit.notifyRequiresSave");
			return;
		}
	}
	isNotifying.value = true;
	try {
		await notifyPushSubscribers({
			title: formData.value.title || t("admin.postEdit.notifyFallbackTitle"),
			body: formData.value.excerpt || "",
			url: `/posts/${formData.value.slug}`,
		});
		notifyMessage.value = t("admin.postEdit.notifySent");
		notifyFailed.value = false;
	} catch {
		notifyMessage.value = t("admin.postEdit.notifyFailed");
		notifyFailed.value = true;
	} finally {
		isNotifying.value = false;
	}
}

/** Refresh the editor form and clear any local draft after a revision restore. */
async function handleRevisionRestored() {
	offlineDraft.value = null;
	clearCurrentOfflineDraft();
	// Re-fetch the live post so the form reflects the restored state.
	await postRefresh();
}

// Reusable post templates: list/edit via /admin/templates, apply from the
// editor. A new post fills defaults directly (resolved server-side);
// an existing post replaces only the fields explicitly confirmed by the
// operator. Applying never changes the published state.
function applyTemplatePatch(patch: Partial<PostForm>) {
	Object.assign(formData.value, patch);
}
</script>

<template>
	<div class="max-w-4xl">
		<div class="flex items-center justify-between mb-6">
			<div class="flex flex-wrap items-center gap-2">
				<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ effIsNew ? t("admin.postEdit.titleNew") : t("admin.postEdit.titleEdit") }}
				</h1>
				<span
					v-if="existingPost?.ai_assisted"
					data-testid="admin-ai-assisted"
					class="inline-flex items-center gap-1 rounded-full bg-violet-50 dark:bg-violet-900/30 px-2.5 py-1 text-xs font-medium text-violet-700 dark:text-violet-300"
					:title="t('admin.postEdit.aiAssistedHint')"
				>
					<Icon icon="lucide:sparkles" class="w-3 h-3" />
					{{ t("admin.postEdit.aiAssistedBadge") }}
				</span>
			</div>
			<NuxtLink
				to="/admin/posts"
				class="inline-flex items-center gap-2 px-4 py-2 text-sm text-gray-600 dark:text-gray-400 hover:text-gray-900 dark:hover:text-gray-200 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-4 h-4" />
				{{ t("admin.postEdit.backToPosts") }}
			</NuxtLink>
		</div>

		<div v-if="!isNew && postPending" class="text-center py-12">
			<div class="inline-flex items-center gap-2 text-gray-500">
				<svg
					:aria-label="t('admin.postEdit.loading')"
					class="animate-spin w-5 h-5"
					viewBox="0 0 24 24"
				>
					<circle
						class="opacity-25"
						cx="12"
						cy="12"
						r="10"
						stroke="currentColor"
						stroke-width="4"
						fill="none"
					/>
					<path
						class="opacity-75"
						fill="currentColor"
						d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"
					/>
				</svg>
				{{ t("admin.postEdit.loading") }}
			</div>
		</div>

		<div v-else-if="!isNew && postError" class="text-center py-12 text-red-500">
			<p class="mb-4">{{ apiErrorMessage(postError, t("admin.postEdit.loadErrorFallback")) }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="() => postRefresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<form v-else @submit.prevent="handleSubmit" class="space-y-6">
			<!-- Taxonomy load failure: never let the pickers render as empty lists
           when the fetch failed — surface it with a retry (deep-dive finding). -->
			<div
				v-if="taxonomyFailed"
				role="alert"
				class="flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
			>
				<span>{{ t("admin.postEdit.taxonomyLoadFailed") }}</span>
				<button
					type="button"
					class="shrink-0 text-xs font-medium text-red-600 dark:text-red-400 hover:underline"
					@click="retryTaxonomy"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<!-- Offline draft recovery: never silently overwrite the server copy. -->
			<div
				v-if="offlineDraft"
				data-testid="offline-draft-recovery"
				role="alert"
				class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between px-4 py-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 text-sm text-amber-800 dark:text-amber-200"
			>
				<p>
					{{
						t("admin.postEdit.offlineDraftFound", {
							time: formatOfflineDraftTime(offlineDraft.savedAt),
						})
					}}
				</p>
				<div class="flex shrink-0 items-center gap-2">
					<button
						type="button"
						data-testid="offline-draft-restore"
						class="px-3 py-1.5 rounded-lg text-xs font-medium bg-amber-600 text-white hover:bg-amber-700 transition-colors"
						@click="restoreOfflineDraft"
					>
						{{ t("admin.postEdit.offlineDraftRestore") }}
					</button>
					<button
						type="button"
						data-testid="offline-draft-discard"
						class="px-3 py-1.5 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-800 dark:text-amber-200 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
						@click="discardOfflineDraft"
					>
						{{ t("admin.postEdit.offlineDraftDiscard") }}
					</button>
				</div>
			</div>

			<!-- Auto-save status indicator -->
			<div
				v-if="autoSaveStatus !== 'idle'"
				data-testid="autosave-status"
				:role="autoSaveStatus === 'error' ? 'alert' : 'status'"
				class="flex items-center gap-2 text-sm px-4 py-2.5 rounded-xl border"
				:class="
					autoSaveStatus === 'saving'
						? 'bg-blue-50 dark:bg-blue-900/20 border-blue-200 dark:border-blue-800 text-blue-600 dark:text-blue-300'
						: autoSaveStatus === 'saved'
							? 'bg-green-50 dark:bg-green-900/20 border-green-200 dark:border-green-800 text-green-700 dark:text-green-300'
							: 'bg-red-50 dark:bg-red-900/20 border-red-200 dark:border-red-800 text-red-600 dark:text-red-400'
				"
			>
				<Icon
					:icon="
						autoSaveStatus === 'saving'
							? 'lucide:loader-2'
							: autoSaveStatus === 'saved'
								? 'lucide:check-circle-2'
								: 'lucide:alert-triangle'
					"
					:class="{ 'animate-spin': autoSaveStatus === 'saving' }"
					class="w-4 h-4"
				/>
				<template v-if="autoSaveStatus === 'saving'">{{ t("admin.postEdit.autoSaving") }}</template>
				<template v-else-if="autoSaveStatus === 'saved'">{{
					t("admin.postEdit.autoSaved")
				}}</template>
				<template v-else>{{ autoSaveError || t("admin.postEdit.autoSaveError") }}</template>
			</div>
			<p
				v-if="!offlineDraft && offlineDraftSavedAt"
				data-testid="offline-draft-saved"
				class="text-xs px-1 text-amber-700 dark:text-amber-300"
			>
				{{ t("admin.postEdit.offlineDraftSaved") }}
			</p>
			<div
				v-if="submitError"
				role="alert"
				class="p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-xl text-red-600 dark:text-red-400"
			>
				{{ submitError }}
			</div>
			<!-- Manual-save success flash: saving an existing post stays in
           the editor, so confirm the save landed explicitly instead of the old
           silent navigate-to-list-page-1. -->
			<div
				v-else-if="saveSuccess"
				data-testid="save-success"
				role="status"
				class="p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-xl text-green-700 dark:text-green-300"
			>
				{{ t("admin.postEdit.saveSuccess") }}
			</div>
			<div
				v-if="notifyMessage"
				:role="notifyFailed ? 'alert' : 'status'"
				:class="
					notifyFailed
						? 'p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-xl text-red-600 dark:text-red-400'
						: 'p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-xl text-green-700 dark:text-green-300'
				"
			>
				{{ notifyMessage }}
			</div>

			<!-- Publication manifest (default-off experiment) -->
			<PostPublicationManifestPanel
				v-if="publicationManifestEnabled && !effIsNew && currentPostId != null"
				ref="manifestPanel"
				:post-id="currentPostId"
				:slug="formData.slug || ''"
				:published="formData.published"
				:ensure-saved="ensureSavedForPostAction"
			/>

			<!-- Version history -->
			<PostRevisionPanel
				v-if="!effIsNew"
				:post-id="currentPostId"
				:dirty="isDirty"
				:after-restore="handleRevisionRestored"
			/>

			<!-- Reusable post templates: editorial scaffolding, never publishes. -->
			<PostTemplatesPanel
				:current-post-id="currentPostId"
				:categories="categories"
				:tags="tags"
				:series="series"
				@apply="applyTemplatePatch"
			/>

			<PostEditorHeadFields
				v-model="formData"
				:is-new="isNew"
				:post-id="currentPostId"
				:ai-summary-enabled="aiSummaryEnabled"
				:ensure-saved="ensureSavedForPostAction"
			/>

			<PostEditorTaxonomyFields
				v-model="formData"
				:categories="categories"
				:tags="tags"
				:series="series"
				:author-options="authorOptions"
				:authors-error="authorsError"
				:refresh-authors="refreshAuthors"
			/>

			<PostEditorContent
				v-model="formData.content"
				:post-id="currentPostId"
				:ai-review-enabled="aiReviewEnabled"
				:image-metadata="existingPost?.image_metadata"
				:ensure-saved="ensureSavedForPostAction"
			/>

			<PostEditorPublishFields v-model="formData" />

			<!-- Per-post reading trend: a compact 30-day
           sparkline so the operator can tell a gaining post from a decaying
           one at a glance. The card renders only for existing posts (new
           drafts have no views); a failed fetch shows an inline retry instead
           of blocking editing — analytics is garnish, not a gate. -->
			<PostReadingTrend :post-id="currentPostId" />

			<div class="flex items-center gap-3 pt-4">
				<button
					v-if="currentPostId"
					type="button"
					:disabled="markdownExporting"
					class="inline-flex items-center gap-2 px-6 py-3 border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 rounded-xl font-medium hover:bg-gray-50 dark:hover:bg-gray-800 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
					@click="exportMarkdown"
				>
					<Icon
						:icon="markdownExporting ? 'lucide:loader-2' : 'lucide:download'"
						class="w-4 h-4"
						:class="{ 'animate-spin': markdownExporting }"
					/>
					{{ t("admin.postEdit.exportMarkdown") }}
				</button>
				<button
					v-if="currentPostId"
					type="button"
					:disabled="previewLinkLoading || !previewable"
					class="inline-flex items-center gap-2 px-6 py-3 border border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300 rounded-xl font-medium hover:bg-blue-50 dark:hover:bg-blue-900/20 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
					:title="
						previewable
							? t('admin.postEdit.copyPreviewLink')
							: t('admin.postEdit.previewLinkUnavailable')
					"
					@click="copyPreviewLink"
				>
					<Icon
						:icon="previewLinkLoading ? 'lucide:loader-2' : 'lucide:link'"
						class="w-4 h-4"
						:class="{ 'animate-spin': previewLinkLoading }"
					/>
					{{ t("admin.postEdit.copyPreviewLink") }}
				</button>
				<button
					v-if="formData.published"
					type="button"
					:disabled="isNotifying"
					class="inline-flex items-center gap-2 px-6 py-3 border border-green-300 dark:border-green-700 text-green-700 dark:text-green-300 rounded-xl font-medium hover:bg-green-50 dark:hover:bg-green-900/20 transition-all disabled:opacity-50"
					@click="handleNotify"
				>
					<Icon
						:icon="isNotifying ? 'lucide:loader-2' : 'lucide:bell-ring'"
						class="w-4 h-4"
						:class="{ 'animate-spin': isNotifying }"
					/>
					{{ isNotifying ? t("admin.postEdit.notifying") : t("admin.postEdit.notifySubscribers") }}
				</button>
				<button
					type="submit"
					:disabled="isSubmitting"
					class="inline-flex items-center gap-2 px-6 py-3 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 shadow-lg shadow-blue-500/20 transition-all disabled:opacity-50"
				>
					<Icon
						:icon="isSubmitting ? 'lucide:loader-2' : 'lucide:save'"
						class="w-4 h-4"
						:class="{ 'animate-spin': isSubmitting }"
					/>
					{{ isSubmitting ? t("admin.postEdit.saving") : t("admin.postEdit.save") }}
				</button>
				<button
					type="button"
					@click="handleCancel"
					class="inline-flex items-center gap-2 px-6 py-3 border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 rounded-xl font-medium hover:bg-gray-50 dark:hover:bg-gray-800 transition-all"
				>
					<Icon icon="lucide:x" class="w-4 h-4" />
					{{ t("common.action.cancel") }}
				</button>
			</div>
			<p
				v-if="markdownExportError"
				role="alert"
				class="mt-3 text-sm text-red-600 dark:text-red-400"
			>
				{{ markdownExportError }}
			</p>
			<p
				v-if="previewLinkMessage"
				:role="previewLinkFailed ? 'alert' : 'status'"
				class="mt-3 text-sm"
				:class="
					previewLinkFailed
						? 'text-red-600 dark:text-red-400'
						: 'text-green-600 dark:text-green-400'
				"
			>
				{{ previewLinkMessage }}
			</p>
		</form>

		<PostPreviewLinksPanel
			ref="previewLinksPanel"
			:post-id="currentPostId"
			:previewable="previewable"
		/>

		<PostTranslationsPanel
			:post-id="currentPostId"
			:language="formData.language ?? defaultLanguage"
			:ai-translation-enabled="aiTranslationEnabled"
			:translations="translations"
			:ensure-saved="ensureSavedForPostAction"
		/>
	</div>
</template>
