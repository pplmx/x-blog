<script setup lang="ts">
import { onBeforeRouteLeave } from "vue-router";
import type {
	AdminAIReviewResponse,
	AdminPostDetail,
	PublicationManifestIssueResponse,
	AdminPostTranslationItem,
	PostCreate,
	PostForm,
	PostPreviewLinkSummary,
	PostRevisionDiff,
	PostRevisionSummary,
	PostUpdate,
	PostViewsTrend,
	PublicationManifestStatusResponse,
} from "~~/api/admin/posts";
import {
	createAdminPost,
	createAITranslationDraft,
	generateAIReview,
	generateAISummary,
	createPostPreviewLink,
	getPublicationManifestStatus,
	issuePublicationManifest,
	createTranslationDraft,
	fetchAdminPostMarkdown,
	getAdminPostViewsTrend,
	getPostRevisionDiff,
	getPostRevisions,
	linkPostTranslation,
	listPostPreviewLinks,
	restorePostRevision,
	revokeAllPostPreviewLinks,
	revokePostPreviewLink,
	unlinkPostTranslation,
	updateAdminPost,
	useAdminPost,
} from "~~/api/admin/posts";
import { notifyPushSubscribers } from "~~/api/admin/push";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminSeries } from "~~/api/admin/series";
import type { AdminPostTemplate, AdminPostTemplateApplyResult } from "~~/api/admin/templates";
import { applyAdminPostTemplate, listAdminPostTemplates } from "~~/api/admin/templates";
import { useAdminCategories, useAdminTags } from "~~/api/admin/taxonomy";
import { useAdminAuthors, useCurrentAdmin } from "~~/api/admin/users";
import type { ContentLanguage } from "~~/api/contracts/shared";
import { useSiteInfo } from "~~/api/site";
import { formatDateTime, parseApiDate } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import { generateSlug } from "~~/utils/slug";
import DiffLine from "~~/components/DiffLine.vue";
import { experimentEnabled } from "~~/utils/experiments";
import {
	clearOfflinePostDraft,
	readOfflinePostDraft,
	sanitizeOfflineDraftForm,
	writeOfflinePostDraft,
} from "~~/composables/useOfflinePostDraft";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
const { data: siteInfo } = await useSiteInfo();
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

useHead({ title: computed(() => t("admin.postEdit.seoTitle")) });

const route = useRoute();
const isNew = route.params.id === "new";
const postId = isNew ? null : Number.parseInt(route.params.id as string, 10);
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

// Per-post reading trend: the last 30 days of views for
// THIS post, shown as a compact CSS-bar sparkline in the editor sidebar so the
// operator sees whether the post is gaining or decaying readership. Fetched
// for existing posts only (a new draft has no views yet). Buy-time research
// confirmed the dashboard's custom-bar pattern (no chart dependency).
const viewsTrend = ref<PostViewsTrend | null>(null);
const viewsTrendFailed = ref(false);
async function loadViewsTrend() {
	const id = currentPostId.value;
	if (id == null) {
		viewsTrend.value = null;
		return;
	}
	viewsTrendFailed.value = false;
	try {
		viewsTrend.value = await getAdminPostViewsTrend(id, 30);
	} catch {
		viewsTrend.value = null;
		viewsTrendFailed.value = true;
	}
}
watch(currentPostId, () => void loadViewsTrend(), { immediate: true });
const trendMax = computed(() =>
	Math.max(1, ...(viewsTrend.value?.series.map((d) => d.views) ?? [])),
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
	audio_url: null,
	audio_transcript: null,
	audio_duration_seconds: null,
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

const previewLinks = ref<PostPreviewLinkSummary[]>([]);
const previewLinksLoading = ref(false);
const previewLinksError = ref<string | null>(null);
const previewLinksMessage = ref<string | null>(null);
const previewLinksBusy = ref(false);
// Guards stale list responses when the post switch or a newer load overlaps.
let previewLinksRequestSeq = 0;

const translations = ref<AdminPostTranslationItem[]>([]);
const translationGroupKey = ref<string | null>(null);
const translationBusy = ref(false);
const aiTranslationPending = ref(false);
const translationError = ref<string | null>(null);
const aiSummaryBusy = ref(false);
const aiSummarySuggestion = ref<string | null>(null);
const aiSummaryError = ref<string | null>(null);
const aiReviewBusy = ref(false);
const aiReviewResult = ref<AdminAIReviewResponse | null>(null);
const aiReviewError = ref<string | null>(null);
const manifestBusy = ref(false);
const manifestResult = ref<PublicationManifestIssueResponse | null>(null);
const manifestError = ref<string | null>(null);
const manifestStatus = ref<PublicationManifestStatusResponse | null>(null);
const manifestStatusLoading = ref(false);
const manifestStatusError = ref<string | null>(null);
let manifestStatusSeq = 0;
const manifestStatusLatest = computed(() => {
	const latest = manifestStatus.value?.latest;
	if (!latest) return null;
	const manifest = latest.manifest as Record<string, unknown>;
	return {
		version: typeof manifest.version === "number" ? manifest.version : null,
		keyId: typeof manifest.key_id === "string" ? manifest.key_id : "",
		canonicalSha256: latest.canonical_sha256,
	};
});
const manifestStatusMessage = computed(() => {
	const status = manifestStatus.value?.status;
	const version = manifestStatusLatest.value?.version ?? "?";
	switch (status) {
		case "current":
			return t("admin.postEdit.manifestStatusCurrent", { version });
		case "changed":
			return t("admin.postEdit.manifestStatusChanged", { version });
		case "key_changed":
			return t("admin.postEdit.manifestStatusKeyChanged", { version });
		case "unsigned":
			return t("admin.postEdit.manifestStatusUnsigned");
		case "ineligible":
			return t("admin.postEdit.manifestStatusIneligible");
		default:
			return "";
	}
});
const manifestStatusTone = computed(() => {
	const status = manifestStatus.value?.status;
	if (status === "current") {
		return "border-emerald-100 bg-emerald-50/60 text-emerald-700 dark:border-emerald-900/30 dark:bg-emerald-900/20 dark:text-emerald-300";
	}
	if (status === "changed" || status === "key_changed") {
		return "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300";
	}
	return "border-gray-200 bg-gray-50 text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300";
});
const manifestChangedFields = computed(() => {
	const fields = manifestStatus.value?.changed_fields ?? [];
	const labels: Record<string, string> = {
		title: t("admin.postEdit.manifestFieldTitle"),
		excerpt: t("admin.postEdit.manifestFieldExcerpt"),
		cover_image: t("admin.postEdit.manifestFieldCoverImage"),
		language: t("admin.postEdit.manifestFieldLanguage"),
		author: t("admin.postEdit.manifestFieldAuthor"),
		category: t("admin.postEdit.manifestFieldCategory"),
		series: t("admin.postEdit.manifestFieldSeries"),
		series_order: t("admin.postEdit.manifestFieldSeriesOrder"),
		tags: t("admin.postEdit.manifestFieldTags"),
		published_at: t("admin.postEdit.manifestFieldPublishedAt"),
		slug: t("admin.postEdit.manifestFieldSlug"),
		content: t("admin.postEdit.manifestFieldContent"),
	};
	return fields.map((field) => labels[field] ?? field);
});
const manifestView = computed(() => {
	const result = manifestResult.value;
	if (!result) return null;
	const manifest = result.manifest.manifest;
	const version = typeof manifest.version === "number" ? manifest.version : null;
	const keyId = typeof manifest.key_id === "string" ? manifest.key_id : "";
	return {
		version,
		keyId,
		canonicalSha256: result.manifest.canonical_sha256,
		reused: result.reused,
	};
});
const linkTranslationSlug = ref("");

function translationLanguageLabel(language: string): string {
	return language === "zh" ? t("admin.postEdit.languageZh") : t("admin.postEdit.languageEn");
}

function translationStatusLabel(status: string): string {
	if (status === "published") return t("admin.postEdit.translationStatusPublished");
	if (status === "scheduled") return t("admin.postEdit.translationStatusScheduled");
	return t("admin.postEdit.translationStatusDraft");
}

const targetTranslationLanguage = computed<ContentLanguage>(() =>
	(formData.value.language ?? defaultLanguage.value) === "zh" ? "en" : "zh",
);

const hasTargetTranslation = computed(() =>
	translations.value.some((item) => item.language === targetTranslationLanguage.value),
);

async function linkTranslationAction() {
	const id = currentPostId.value;
	const slug = linkTranslationSlug.value.trim();
	if (!id || !slug || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		const result = await linkPostTranslation(id, slug);
		translationGroupKey.value = result.translation_group_key ?? null;
		translations.value = result.translations ?? [];
		linkTranslationSlug.value = "";
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.translationLinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function unlinkTranslationAction() {
	const id = currentPostId.value;
	if (!id || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		await unlinkPostTranslation(id);
		translations.value = [];
		translationGroupKey.value = null;
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.translationUnlinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function ensureSavedForTranslation(): Promise<boolean> {
	if (isDirty.value) {
		await waitForAutosaveIdle();
		if (isDirty.value) {
			await runAutosave();
		}
		if (isDirty.value) {
			translationError.value = t("admin.postEdit.translationSaveFirst");
			return false;
		}
	}
	return true;
}

async function createTranslationAction() {
	const id = currentPostId.value;
	if (!id || translationBusy.value || hasTargetTranslation.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		if (!(await ensureSavedForTranslation())) return;
		const created = await createTranslationDraft(id, targetTranslationLanguage.value);
		await navigateTo(`/admin/posts/${created.id}`);
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.createTranslationFailed"));
	} finally {
		translationBusy.value = false;
	}
}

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

async function generateAISummaryAction() {
	const id = currentPostId.value;
	if (!id || aiSummaryBusy.value || !aiSummaryEnabled) return;
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (!window.confirm(t("admin.postEdit.aiSummaryConfirm"))) return;
	}
	aiSummaryBusy.value = true;
	aiSummaryError.value = null;
	aiSummarySuggestion.value = null;
	try {
		if (!(await ensureSavedForPostAction())) {
			aiSummaryError.value = t("admin.postEdit.aiSummarySaveFirst");
			return;
		}
		const result = await generateAISummary(id);
		aiSummarySuggestion.value = result.excerpt;
	} catch (err) {
		aiSummaryError.value = apiErrorMessage(err, t("admin.postEdit.aiSummaryFailed"));
	} finally {
		aiSummaryBusy.value = false;
	}
}

function applyAISummarySuggestion() {
	const suggestion = aiSummarySuggestion.value;
	if (!suggestion) return;
	formData.value.excerpt = suggestion;
	aiSummarySuggestion.value = null;
	aiSummaryError.value = null;
}

function discardAISummarySuggestion() {
	aiSummarySuggestion.value = null;
	aiSummaryError.value = null;
}

function aiReviewPriorityLabel(priority: string): string {
	if (priority === "high") return t("admin.postEdit.aiReviewPriorityHigh");
	if (priority === "medium") return t("admin.postEdit.aiReviewPriorityMedium");
	return t("admin.postEdit.aiReviewPriorityLow");
}

function aiReviewPriorityClass(priority: string): string {
	if (priority === "high") {
		return "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300";
	}
	if (priority === "medium") {
		return "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300";
	}
	return "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300";
}

async function generateAIReviewAction() {
	const id = currentPostId.value;
	if (!id || aiReviewBusy.value || !aiReviewEnabled) return;
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (!window.confirm(t("admin.postEdit.aiReviewConfirm"))) return;
	}
	aiReviewBusy.value = true;
	aiReviewError.value = null;
	aiReviewResult.value = null;
	try {
		if (!(await ensureSavedForPostAction())) {
			aiReviewError.value = t("admin.postEdit.aiReviewSaveFirst");
			return;
		}
		aiReviewResult.value = await generateAIReview(id);
	} catch (err) {
		aiReviewError.value = apiErrorMessage(err, t("admin.postEdit.aiReviewFailed"));
	} finally {
		aiReviewBusy.value = false;
	}
}

function clearAIReview() {
	aiReviewResult.value = null;
	aiReviewError.value = null;
}

async function loadPublicationManifestStatus() {
	const id = currentPostId.value;
	if (!publicationManifestEnabled || id == null) {
		manifestStatus.value = null;
		manifestStatusError.value = null;
		manifestStatusLoading.value = false;
		return;
	}
	const seq = ++manifestStatusSeq;
	manifestStatusLoading.value = true;
	manifestStatusError.value = null;
	try {
		const result = await getPublicationManifestStatus(id);
		if (seq !== manifestStatusSeq) return;
		manifestStatus.value = result;
	} catch (err) {
		if (seq !== manifestStatusSeq) return;
		manifestStatus.value = null;
		manifestStatusError.value = apiErrorMessage(err, t("admin.postEdit.manifestStatusFailed"));
	} finally {
		if (seq === manifestStatusSeq) manifestStatusLoading.value = false;
	}
}

watch(currentPostId, () => void loadPublicationManifestStatus(), { immediate: true });

async function issuePublicationManifestAction() {
	const id = currentPostId.value;
	if (!id || manifestBusy.value || !publicationManifestEnabled) return;
	manifestBusy.value = true;
	manifestError.value = null;
	try {
		if (!(await ensureSavedForPostAction())) {
			manifestError.value = t("admin.postEdit.manifestSaveFirst");
			return;
		}
		const result = await issuePublicationManifest(id);
		manifestResult.value = result;
		const manifest = result.manifest.manifest as Record<string, unknown>;
		manifestStatusSeq += 1;
		manifestStatusLoading.value = false;
		manifestStatusError.value = null;
		const manifestVersion = typeof manifest.version === "number" ? manifest.version : null;
		const manifestSignedAt = typeof manifest.signed_at === "string" ? manifest.signed_at : "";
		const manifestKeyId = typeof manifest.key_id === "string" ? manifest.key_id : "";
		const previousVersions = manifestStatus.value?.versions ?? [];
		const nextVersions =
			manifestVersion != null
				? [
						{
							version: manifestVersion,
							signed_at: manifestSignedAt,
							key_id: manifestKeyId,
							canonical_sha256: result.manifest.canonical_sha256,
							publication_sha256:
								typeof manifest.publication_sha256 === "string" ? manifest.publication_sha256 : "",
						},
						...previousVersions.filter((item) => item.version !== manifestVersion),
					]
				: previousVersions;
		manifestStatus.value = {
			schema_version: "xblog.publication-manifest-status.v1",
			eligible: true,
			status: "current",
			current_publication_sha256:
				typeof manifest.publication_sha256 === "string" ? manifest.publication_sha256 : null,
			signing_key_id: typeof manifest.key_id === "string" ? manifest.key_id : null,
			changed_fields: [],
			latest: result.manifest,
			versions: nextVersions,
		};
	} catch (err) {
		manifestError.value = apiErrorMessage(err, t("admin.postEdit.manifestFailed"));
	} finally {
		manifestBusy.value = false;
	}
}

async function createAITranslationAction() {
	const id = currentPostId.value;
	if (!id || translationBusy.value || hasTargetTranslation.value || !aiTranslationEnabled) return;
	const targetLanguageLabel = translationLanguageLabel(targetTranslationLanguage.value);
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (
			!window.confirm(t("admin.postEdit.aiTranslationConfirm", { language: targetLanguageLabel }))
		) {
			return;
		}
	}
	translationBusy.value = true;
	aiTranslationPending.value = true;
	translationError.value = null;
	try {
		if (!(await ensureSavedForTranslation())) return;
		const created = await createAITranslationDraft(id, targetTranslationLanguage.value);
		await navigateTo(`/admin/posts/${created.id}`);
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.createAiTranslationFailed"));
	} finally {
		translationBusy.value = false;
		aiTranslationPending.value = false;
	}
}

const previewable = computed(() => {
	if (!currentPostId.value) return false;
	if (!formData.value.published) return true;
	const at = parseApiDate(formData.value.publish_at ?? null);
	return !!at && at.getTime() > Date.now();
});

async function loadPreviewLinks() {
	const seq = ++previewLinksRequestSeq;
	const id = currentPostId.value;
	if (id == null) {
		previewLinks.value = [];
		previewLinksLoading.value = false;
		previewLinksError.value = null;
		return;
	}
	previewLinksLoading.value = true;
	previewLinksError.value = null;
	try {
		const response = await listPostPreviewLinks(id);
		if (seq !== previewLinksRequestSeq || currentPostId.value !== id) return;
		previewLinks.value = response.items ?? [];
	} catch {
		if (seq !== previewLinksRequestSeq || currentPostId.value !== id) return;
		previewLinks.value = [];
		previewLinksError.value = t("admin.postEdit.previewLinksLoadFailed");
	} finally {
		if (seq === previewLinksRequestSeq) previewLinksLoading.value = false;
	}
}

watch(currentPostId, () => void loadPreviewLinks(), { immediate: true });

async function revokePreviewLink(linkId: number) {
	const id = currentPostId.value;
	if (!id || previewLinksBusy.value) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		await revokePostPreviewLink(id, linkId);
		previewLinksMessage.value = t("admin.postEdit.previewLinkRevoked");
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = t("admin.postEdit.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function revokeAllPreviewLinks() {
	const id = currentPostId.value;
	if (!id || previewLinksBusy.value || previewLinks.value.length === 0) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		const result = await revokeAllPostPreviewLinks(id);
		previewLinksMessage.value = t("admin.postEdit.previewLinksRevoked", {
			n: result.revoked,
		});
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = t("admin.postEdit.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function exportMarkdown() {
	const id = currentPostId.value;
	if (!id || markdownExporting.value) return;
	markdownExporting.value = true;
	markdownExportError.value = null;
	try {
		const markdown = await fetchAdminPostMarkdown(id);
		const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
		const url = URL.createObjectURL(blob);
		const anchor = document.createElement("a");
		anchor.href = url;
		anchor.download = `${formData.value.slug || `post-${id}`}.md`;
		document.body.appendChild(anchor);
		anchor.click();
		anchor.remove();
		URL.revokeObjectURL(url);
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
		if (!navigator.clipboard) throw new Error("clipboard unavailable");
		await navigator.clipboard.writeText(new URL(link.path, window.location.origin).toString());
		previewLinkMessage.value = t("admin.postEdit.previewLinkCopied");
		previewLinkTimer = setTimeout(() => {
			previewLinkMessage.value = null;
		}, 4000);
		void loadPreviewLinks();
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

// Version history: per-post saved snapshots, list +
// restore. Only meaningful for an existing post.
const revisions = ref<PostRevisionSummary[]>([]);
const revisionsOpen = ref(false);
const revisionsLoading = ref(false);
const revisionsError = ref<string | null>(null);
const restoringId = ref<number | null>(null);
const revisionMessage = ref<string | null>(null);
// Mirrors notifyFailed: green for restore success, red for a failed restore.
const revisionFailed = ref(false);
const diffOpen = ref(false);
const diffLoading = ref(false);
const diffError = ref<string | null>(null);
const diffRevisionId = ref<number | null>(null);
const revisionDiff = ref<PostRevisionDiff | null>(null);
// Guards stale compare responses when the admin closes or switches revisions
// before an earlier request settles.
let diffRequestSeq = 0;
// Guards stale history responses when the panel closes or the post switches.
let revisionsRequestSeq = 0;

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
	payload.audio_url = payload.audio_url || null;
	payload.audio_transcript = payload.audio_transcript || null;
	payload.audio_duration_seconds = payload.audio_duration_seconds || null;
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
// Filter for the tag picker: with many tags the bounded-height scroll is still
// an unbounded guess-the-name jog (part 3).
const tagSearch = ref("");
const visibleEditorTags = computed(() => {
	const q = tagSearch.value.trim().toLowerCase();
	if (!q) return tags.value;
	return tags.value.filter((tag: { name: string }) => tag.name.toLowerCase().includes(q));
});
const existingPost = ref<AdminPostDetail | null>(null);

const { data: catsData, error: catsError, refresh: refreshCategories } = await useAdminCategories();
const { data: tagsData, error: tagsError, refresh: refreshTags } = await useAdminTags();
// Series list for the membership dropdown. The admin keeps
// the option to create series on the /admin/series page; here a post is simply
// assigned into an existing series with a 0-based position.
const { data: seriesData, error: seriesError, refresh: refreshSeries } = await useAdminSeries();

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
const {
	data: adminAuthors,
	error: authorsError,
	refresh: refreshAuthors,
} = await useAdminAuthors();
const { data: currentAdmin } = await useCurrentAdmin();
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
} = postId
	? await useAdminPost(postId)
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
			translationGroupKey.value = val.translation_group_key ?? null;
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
				audio_url: val.audio_url ?? null,
				audio_transcript: val.audio_transcript ?? null,
				audio_duration_seconds: val.audio_duration_seconds ?? null,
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
		void loadPreviewLinks();
		if (publicationManifestEnabled) void loadPublicationManifestStatus();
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
			void loadPreviewLinks();
			// New post saved → keep editing it rather than dropping back to the
			// list page 1 (where a fresh draft isn't even visible under
			// created_at-desc ordering). Landing on its editor (via /new's SPA
			// form address) preserves the author's context.
			navigateTo(`/admin/posts/${created.id}`, { replace: true });
		} else {
			await updateAdminPost(targetId, payload);
			// A status/publish_at change revokes preview links server-side; refresh
			// the list so no stale live-looking link remains on screen.
			void loadPreviewLinks();
			if (publicationManifestEnabled) void loadPublicationManifestStatus();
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

// A published+future publish_at post is "scheduled", matching the list page's
// Scheduled chip — don't let the editor's "Published on" text contradict it.
const isScheduledFuture = computed(() => {
	if (!formData.value.published || !formData.value.publish_at) return false;
	const d = new Date(formData.value.publish_at);
	return !Number.isNaN(d.getTime()) && d.getTime() > Date.now();
});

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

/** Load the saved revision history for the current (existing) post. */
async function loadRevisions() {
	const seq = ++revisionsRequestSeq;
	const id = currentPostId.value;
	if (id === null) {
		revisions.value = [];
		revisionsLoading.value = false;
		revisionsError.value = null;
		return;
	}
	revisionsLoading.value = true;
	revisionsError.value = null;
	try {
		const response = await getPostRevisions(id);
		if (seq !== revisionsRequestSeq || currentPostId.value !== id) return;
		revisions.value = response;
	} catch {
		if (seq !== revisionsRequestSeq || currentPostId.value !== id) return;
		revisionsError.value = t("admin.postEdit.revisionLoadError");
	} finally {
		if (seq === revisionsRequestSeq) revisionsLoading.value = false;
	}
}

function formatApiTime(iso: string): string {
	// Revision/preview-link timestamps are naive-UTC; render through the shared
	// helper in the selected site language rather than the browser default.
	return formatDateTime(iso, locale.value, { fallback: iso });
}

/** Close the revision diff view and invalidate any in-flight compare. */
function closeRevisionDiff() {
	diffRequestSeq += 1;
	diffOpen.value = false;
	diffLoading.value = false;
	diffError.value = null;
	diffRevisionId.value = null;
	revisionDiff.value = null;
}

/** Open/close the version-history panel (lazily loads on first open). */
async function toggleRevisions() {
	if (revisionsOpen.value) {
		revisionsOpen.value = false;
		revisionsRequestSeq += 1;
		revisionsLoading.value = false;
		closeRevisionDiff();
		return;
	}
	revisionsOpen.value = true;
	revisionMessage.value = null;
	await loadRevisions();
}

/** Compare a saved revision against the live post's saved content. */
async function handleCompareRevision(revId: number) {
	const id = currentPostId.value;
	if (id === null) return;
	const seq = ++diffRequestSeq;
	diffOpen.value = true;
	diffRevisionId.value = revId;
	diffLoading.value = true;
	diffError.value = null;
	revisionDiff.value = null;
	try {
		const result = await getPostRevisionDiff(id, revId);
		if (seq !== diffRequestSeq) return;
		revisionDiff.value = result;
	} catch (err) {
		if (seq !== diffRequestSeq) return;
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		diffError.value = typeof detail === "string" ? detail : t("admin.postEdit.revisionDiffError");
	} finally {
		if (seq === diffRequestSeq) diffLoading.value = false;
	}
}

/** Restore a saved revision as the live post, then reload the form. */
async function handleRestoreRevision(revId: number) {
	const id = currentPostId.value;
	if (id === null || restoringId.value !== null) return;
	// Restoring immediately replaces the form with the revision's state, wiping
	// any in-progress edits — same destructive class as cancel/route-leave, so
	// ask when dirty (deep-dive re-audit finding).
	if (
		isDirty.value &&
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(t("admin.postEdit.confirmDiscard"))
	) {
		return;
	}
	restoringId.value = revId;
	revisionMessage.value = null;
	try {
		await restorePostRevision(id, revId);
		revisionMessage.value = t("admin.postEdit.revisionRestored");
		revisionFailed.value = false;
		closeRevisionDiff();
		offlineDraft.value = null;
		clearCurrentOfflineDraft();
		// Re-fetch the live post so the form reflects the restored state.
		await postRefresh();
		// Refresh the history list (restore also snapshots the pre-restore state).
		await loadRevisions();
	} catch (err) {
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		revisionMessage.value =
			typeof detail === "string" ? detail : t("admin.postEdit.revisionRestoreError");
		revisionFailed.value = true;
	} finally {
		restoringId.value = null;
	}
}

// Reusable post templates: list/edit via /admin/templates, apply from the
// editor. A new post fills defaults directly (resolved server-side);
// an existing post replaces only the fields explicitly confirmed by the
// operator. Applying never changes the published state.
const TEMPLATE_FIELDS = ["title", "slug", "body", "category", "tags", "series"] as const;
const templates = ref<AdminPostTemplate[]>([]);
const templatesOpen = ref(false);
const templatesLoading = ref(false);
const templatesLoaded = ref(false);
const templatesError = ref<string | null>(null);
const templateApplyingId = ref<number | null>(null);
const templateMessage = ref<string | null>(null);
const templateFailed = ref(false);
const pendingTemplate = ref<AdminPostTemplate | null>(null);
const templateConfirmFields = ref<string[]>([]);

function availableTemplateFields(template: AdminPostTemplate): string[] {
	const available: string[] = ["body"];
	if (template.title) available.push("title");
	if (template.slug) available.push("slug");
	if (template.category_name) available.push("category");
	if (template.tags?.length) available.push("tags");
	if (template.series_slug) available.push("series");
	return TEMPLATE_FIELDS.filter((field) => available.includes(field));
}

function templateFieldLabel(field: string): string {
	const labels: Record<string, string> = {
		title: t("admin.postEdit.templateFieldTitle"),
		slug: t("admin.postEdit.templateFieldSlug"),
		body: t("admin.postEdit.templateFieldBody"),
		category: t("admin.postEdit.templateFieldCategory"),
		tags: t("admin.postEdit.templateFieldTags"),
		series: t("admin.postEdit.templateFieldSeries"),
	};
	return labels[field] ?? field;
}

async function loadTemplates() {
	if (templatesLoading.value) return;
	templatesLoading.value = true;
	templatesError.value = null;
	try {
		templates.value = await listAdminPostTemplates();
		templatesLoaded.value = true;
	} catch {
		templates.value = [];
		templatesError.value = t("admin.postEdit.templatesLoadFailed");
	} finally {
		templatesLoading.value = false;
	}
}

function toggleTemplates() {
	templatesOpen.value = !templatesOpen.value;
	if (templatesOpen.value && !templatesLoaded.value) void loadTemplates();
}

function applyResolvedTemplate(result: AdminPostTemplateApplyResult) {
	const applied = new Set(result.applied_fields ?? []);
	if (applied.has("title") && result.title != null) formData.value.title = result.title;
	if (applied.has("slug") && result.slug != null) formData.value.slug = result.slug;
	if (applied.has("body") && result.body != null) formData.value.content = result.body;
	if (applied.has("category")) {
		formData.value.category_id = result.category_id ?? undefined;
	}
	if (applied.has("tags")) formData.value.tag_ids = result.tag_ids ?? [];
	if (applied.has("series")) {
		formData.value.series_id = result.series_id ?? undefined;
	}
	// published/publish_at/pinned are intentionally never touched by a template.
}

async function applyTemplateToNewPost(template: AdminPostTemplate) {
	if (templateApplyingId.value !== null) return;
	templateApplyingId.value = template.id;
	templateFailed.value = false;
	templateMessage.value = null;
	try {
		const result = await applyAdminPostTemplate(template.id);
		applyResolvedTemplate(result);
		templateMessage.value = t("admin.postEdit.templateApplied", { name: template.name });
	} catch (err) {
		templateFailed.value = true;
		templateMessage.value = apiErrorMessage(err, t("admin.postEdit.templateApplyFailed"));
	} finally {
		templateApplyingId.value = null;
	}
}

function beginApplyTemplate(template: AdminPostTemplate) {
	if (templateApplyingId.value !== null) return;
	templateFailed.value = false;
	templateMessage.value = null;
	if (currentPostId.value === null) {
		void applyTemplateToNewPost(template);
		return;
	}
	// Existing post: require an explicit per-field confirmation before any
	// value is replaced (never overwrite silently).
	pendingTemplate.value = template;
	templateConfirmFields.value = availableTemplateFields(template);
}

function cancelTemplateConfirm() {
	pendingTemplate.value = null;
	templateConfirmFields.value = [];
}

function toggleTemplateConfirmField(field: string) {
	const current = templateConfirmFields.value;
	templateConfirmFields.value = current.includes(field)
		? current.filter((item) => item !== field)
		: [...current, field];
}

function confirmApplyTemplate() {
	const template = pendingTemplate.value;
	if (!template) return;
	const available = availableTemplateFields(template);
	const selected = available.filter((field) => templateConfirmFields.value.includes(field));
	if (selected.length === 0) {
		templateFailed.value = true;
		templateMessage.value = t("admin.postEdit.templateSelectField");
		return;
	}
	// Resolve taxonomy names to the currently loaded admin lists before
	// touching the form so a stale reference never partially applies.
	const patch: Partial<PostForm> = {};
	if (selected.includes("title") && template.title) patch.title = template.title;
	if (selected.includes("slug") && template.slug) patch.slug = template.slug;
	if (selected.includes("body")) patch.content = template.body;
	if (selected.includes("category") && template.category_name) {
		const category = categories.value.find((item) => item.name === template.category_name);
		if (!category) {
			templateFailed.value = true;
			templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
			return;
		}
		patch.category_id = category.id;
	}
	if (selected.includes("tags") && template.tags?.length) {
		const ids: number[] = [];
		for (const name of template.tags) {
			const tag = tags.value.find((item) => item.name === name);
			if (!tag) {
				templateFailed.value = true;
				templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
				return;
			}
			ids.push(tag.id);
		}
		patch.tag_ids = ids;
	}
	if (selected.includes("series") && template.series_slug) {
		const match = series.value.find((item) => item.slug === template.series_slug);
		if (!match) {
			templateFailed.value = true;
			templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
			return;
		}
		patch.series_id = match.id;
	}
	Object.assign(formData.value, patch);
	pendingTemplate.value = null;
	templateConfirmFields.value = [];
	templateMessage.value = t("admin.postEdit.templateApplied", { name: template.name });
}

function toggleTag(tagId: number) {
	const current = formData.value.tag_ids || [];
	if (current.includes(tagId)) {
		formData.value.tag_ids = current.filter((id) => id !== tagId);
	} else {
		formData.value.tag_ids = [...current, tagId];
	}
}

const textareaRef = ref<HTMLTextAreaElement | null>(null);
const showPreview = ref(false);
const { uploadImage, isUploading, error: uploadError } = useUpload();
const { uploadAudio, isUploading: isAudioUploading, error: audioUploadError } = useUpload();
const showMediaPicker = ref(false);
const showCoverPicker = ref(false);

function insertFromLibrary(url: string) {
	insertMarkdown(`![image](${url})`);
}

function insertCoverFromLibrary(url: string) {
	formData.value.cover_image = url;
}

function readAudioDuration(url: string): Promise<number | null> {
	if (typeof Audio === "undefined") return Promise.resolve(null);
	return new Promise((resolve) => {
		const audio = new Audio();
		let settled = false;
		const finish = (value: number | null) => {
			if (settled) return;
			settled = true;
			clearTimeout(timer);
			audio.onloadedmetadata = null;
			audio.onerror = null;
			resolve(value);
		};
		const timer = setTimeout(() => finish(null), 5000);
		audio.preload = "metadata";
		audio.onloadedmetadata = () => {
			const duration = Number(audio.duration);
			finish(Number.isFinite(duration) && duration > 0 ? Math.round(duration) : null);
		};
		audio.onerror = () => finish(null);
		audio.src = url;
	});
}

async function handleAudioUpload(file: File) {
	const uploaded = await uploadAudio(file);
	if (!uploaded) return;
	formData.value.audio_url = uploaded.url;
	const duration = await readAudioDuration(uploaded.url);
	if (duration) formData.value.audio_duration_seconds = duration;
}

function onAudioFileChange(e: Event) {
	const input = e.target as HTMLInputElement;
	const file = input.files?.[0];
	input.value = "";
	if (file) void handleAudioUpload(file);
}

function clearAudio() {
	formData.value.audio_url = null;
	formData.value.audio_transcript = null;
	formData.value.audio_duration_seconds = null;
}

function insertMarkdown(before: string, after = "") {
	const ta = textareaRef.value;
	if (!ta) return;
	const start = ta.selectionStart;
	const end = ta.selectionEnd;
	const text = formData.value.content || "";
	const selected = text.slice(start, end);
	const replacement = `${before}${selected}${after}`;
	formData.value.content = text.slice(0, start) + replacement + text.slice(end);
	requestAnimationFrame(() => {
		ta.focus();
		ta.selectionStart = ta.selectionEnd = start + replacement.length - after.length;
	});
}

function wrapSelection(prefix: string, suffix: string) {
	insertMarkdown(prefix, suffix);
}

function insertHeading(level: number) {
	const prefix = `${"#".repeat(level)} `;
	insertMarkdown(prefix);
}

function insertLink() {
	const ta = textareaRef.value;
	if (!ta) return;
	const start = ta.selectionStart;
	const end = ta.selectionEnd;
	const text = formData.value.content || "";
	const selected = text.slice(start, end);
	if (selected) {
		formData.value.content = `${text.slice(0, start)}[${selected}](url)${text.slice(end)}`;
		requestAnimationFrame(() => {
			ta.focus();
			ta.selectionStart = start + selected.length + 3;
			ta.selectionEnd = start + selected.length + 6;
		});
	} else {
		insertMarkdown("[", "](url)");
	}
}

async function handleImageUpload(file: File) {
	const url = await uploadImage(file);
	if (url) {
		insertMarkdown(`![image](${url})`);
	}
}

function onPaste(e: ClipboardEvent) {
	const items = e.clipboardData?.items;
	if (!items) return;
	for (const item of items) {
		if (item.type.startsWith("image/")) {
			e.preventDefault();
			const file = item.getAsFile();
			if (file) handleImageUpload(file);
			return;
		}
	}
}

function onDrop(e: DragEvent) {
	const files = e.dataTransfer?.files;
	if (!files || files.length === 0) return;
	for (const file of Array.from(files)) {
		if (file.type.startsWith("image/")) {
			e.preventDefault();
			handleImageUpload(file);
			return;
		}
	}
}

function onDragOver(e: DragEvent) {
	e.preventDefault();
}

function triggerImagePicker() {
	const input = document.getElementById("image-upload-input") as HTMLInputElement | null;
	if (input) input.click();
}

function handleFileInput(e: Event) {
	const input = e.target as HTMLInputElement;
	const file = input.files?.[0];
	if (file) handleImageUpload(file);
	input.value = "";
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
			<div
				v-if="publicationManifestEnabled && !effIsNew"
				data-testid="publication-manifest"
				class="border border-gray-100 dark:border-gray-800 rounded-2xl p-4 space-y-3"
			>
				<div class="flex flex-wrap items-start justify-between gap-3">
					<div class="min-w-0">
						<p
							class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300"
						>
							<Icon icon="lucide:badge-check" class="w-4 h-4 text-emerald-500" />
							{{ t("admin.postEdit.manifestTitle") }}
						</p>
						<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.postEdit.manifestHint") }}
						</p>
					</div>
					<button
						type="button"
						data-testid="issue-publication-manifest"
						class="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-emerald-900/40 dark:bg-emerald-900/20 dark:text-emerald-300 dark:hover:bg-emerald-900/40 transition-colors"
						:disabled="manifestBusy || !formData.published"
						@click="issuePublicationManifestAction"
					>
						<Icon
							:icon="manifestBusy ? 'lucide:loader-2' : 'lucide:file-signature'"
							class="w-3.5 h-3.5"
							:class="{ 'animate-spin': manifestBusy }"
						/>
						{{
							manifestBusy ? t("admin.postEdit.manifestIssuing") : t("admin.postEdit.manifestIssue")
						}}
					</button>
				</div>
				<p
					v-if="manifestError"
					data-testid="manifest-error"
					role="alert"
					class="text-xs text-red-600 dark:text-red-400"
				>
					{{ manifestError }}
				</p>
				<p
					v-if="manifestStatusLoading"
					data-testid="manifest-status-loading"
					class="text-xs text-gray-500 dark:text-gray-400"
				>
					{{ t("admin.postEdit.manifestStatusLoading") }}
				</p>
				<div
					v-else-if="manifestStatusError"
					data-testid="manifest-status-error"
					role="alert"
					class="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
				>
					<span>{{ manifestStatusError }}</span>
					<button
						type="button"
						data-testid="manifest-status-retry"
						class="underline decoration-dotted hover:no-underline"
						@click="loadPublicationManifestStatus"
					>
						{{ t("admin.postEdit.manifestStatusRetry") }}
					</button>
				</div>
				<div
					v-else-if="manifestStatus"
					data-testid="manifest-status"
					:data-status="manifestStatus.status"
					class="rounded-xl border px-3 py-2 text-xs"
					:class="manifestStatusTone"
				>
					<p>{{ manifestStatusMessage }}</p>
					<p
						v-if="manifestChangedFields.length"
						data-testid="manifest-changed-fields"
						class="mt-1 opacity-90"
					>
						{{
							t("admin.postEdit.manifestChangedFields", {
								fields: manifestChangedFields.join(locale === "zh" ? "、" : ", "),
							})
						}}
					</p>
					<template v-if="manifestStatusLatest">
						<p class="mt-1 break-all font-mono text-[11px] opacity-80">
							v{{ manifestStatusLatest.version }} · {{ manifestStatusLatest.keyId }} ·
							{{ manifestStatusLatest.canonicalSha256 }}
						</p>
						<p class="mt-1">
							<a
								data-testid="manifest-status-link"
								:href="`/api/posts/${encodeURIComponent(formData.slug || '')}/manifests/latest`"
								target="_blank"
								rel="noopener noreferrer"
								class="inline-flex items-center gap-1 underline decoration-dotted hover:no-underline"
							>
								<Icon icon="lucide:external-link" class="w-3 h-3" />
								{{ t("admin.postEdit.manifestOpen") }}
							</a>
						</p>
					</template>
				</div>
				<div
					v-if="manifestStatus?.versions?.length"
					data-testid="manifest-history"
					class="space-y-1"
				>
					<p class="text-xs font-medium text-gray-600 dark:text-gray-400">
						{{ t("admin.postEdit.manifestHistory") }}
					</p>
					<ul class="space-y-1">
						<li
							v-for="item in manifestStatus.versions"
							:key="item.version"
							data-testid="manifest-history-item"
							class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-gray-600 dark:text-gray-400"
						>
							<span class="font-mono text-gray-700 dark:text-gray-300">v{{ item.version }}</span>
							<span>{{ item.signed_at }}</span>
							<span class="font-mono text-[11px]">{{ item.key_id }}</span>
							<a
								v-if="manifestStatus.eligible"
								data-testid="manifest-history-link"
								:href="`/api/posts/${encodeURIComponent(formData.slug || '')}/manifests/${item.version}`"
								target="_blank"
								rel="noopener noreferrer"
								class="underline decoration-dotted hover:no-underline"
							>
								{{ t("admin.postEdit.manifestHistoryOpen") }}
							</a>
						</li>
					</ul>
				</div>
				<div
					v-if="manifestView"
					data-testid="manifest-result"
					class="rounded-xl border border-emerald-100 bg-emerald-50/60 p-3 text-xs text-gray-600 dark:border-emerald-900/30 dark:bg-emerald-900/20 dark:text-gray-300"
				>
					<p class="font-medium text-emerald-700 dark:text-emerald-300">
						v{{ manifestView.version }} ·
						{{
							manifestView.reused
								? t("admin.postEdit.manifestReused")
								: t("admin.postEdit.manifestIssued")
						}}
					</p>
					<p class="mt-1 break-all font-mono text-[11px] text-gray-500 dark:text-gray-400">
						{{ manifestView.canonicalSha256 }}
					</p>
					<p class="mt-2">
						<a
							data-testid="manifest-link"
							:href="`/api/posts/${encodeURIComponent(formData.slug || '')}/manifests/latest`"
							target="_blank"
							rel="noopener noreferrer"
							class="inline-flex items-center gap-1 text-emerald-600 hover:underline dark:text-emerald-400"
						>
							<Icon icon="lucide:external-link" class="w-3 h-3" />
							{{ t("admin.postEdit.manifestOpen") }}
						</a>
					</p>
				</div>
			</div>

			<!-- Version history -->
			<div
				v-if="!effIsNew"
				data-testid="revision-history"
				class="border border-gray-100 dark:border-gray-800 rounded-2xl overflow-hidden"
			>
				<button
					type="button"
					data-testid="revision-toggle"
					@click="toggleRevisions"
					class="w-full flex items-center justify-between px-5 py-3 text-sm font-semibold text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				>
					<span class="flex items-center gap-2">
						<Icon icon="lucide:history" class="w-4 h-4 text-amber-500" />
						{{ t("admin.postEdit.revisionHistory") }}
					</span>
					<Icon
						:icon="revisionsOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'"
						class="w-4 h-4 text-gray-400"
					/>
				</button>
				<div
					v-if="revisionsOpen"
					class="border-t border-gray-100 dark:border-gray-800 p-4 space-y-3 bg-gray-50/50 dark:bg-gray-800/40"
				>
					<div
						v-if="revisionMessage"
						data-testid="revision-message"
						:role="revisionFailed ? 'alert' : 'status'"
						:class="
							revisionFailed
								? 'text-sm text-red-600 dark:text-red-400'
								: 'text-sm text-green-600 dark:text-green-400'
						"
					>
						{{ revisionMessage }}
					</div>
					<div v-if="revisionsError" role="alert" class="text-sm text-red-600 dark:text-red-400">
						{{ revisionsError }}
					</div>
					<div v-if="revisionsLoading" class="flex items-center gap-2 text-sm text-gray-500">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.postEdit.revisionLoading") }}
					</div>
					<ul v-else-if="revisions.length > 0" class="space-y-2">
						<li
							v-for="rev in revisions"
							:key="rev.id"
							data-testid="revision-row"
							class="flex items-center justify-between gap-3 px-3 py-2 rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800"
						>
							<div class="min-w-0">
								<p class="text-sm font-medium text-gray-800 dark:text-gray-200 truncate">
									{{ rev.title }}
								</p>
								<p class="text-xs text-gray-500 dark:text-gray-400">
									{{ formatApiTime(rev.created_at) }}
								</p>
							</div>
							<div class="flex shrink-0 items-center gap-1">
								<button
									type="button"
									data-testid="revision-compare"
									:disabled="diffLoading && diffRevisionId === rev.id"
									class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/20 transition-colors disabled:opacity-50"
									@click="handleCompareRevision(rev.id)"
								>
									<Icon icon="lucide:git-compare" class="w-3.5 h-3.5" />
									{{ t("admin.postEdit.revisionCompare") }}
								</button>
								<button
									type="button"
									:disabled="restoringId !== null"
									class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium transition-colors disabled:opacity-50"
									:class="
										restoringId === rev.id
											? 'text-gray-400'
											: 'text-amber-600 hover:bg-amber-50 dark:hover:bg-amber-900/20'
									"
									@click="handleRestoreRevision(rev.id)"
								>
									<Icon
										:icon="restoringId === rev.id ? 'lucide:loader-2' : 'lucide:rotate-ccw'"
										class="w-3.5 h-3.5"
										:class="{ 'animate-spin': restoringId === rev.id }"
									/>
									{{ t("admin.postEdit.revisionRestore") }}
								</button>
							</div>
						</li>
					</ul>
					<p v-else class="text-sm text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.revisionEmpty") }}
					</p>

					<div
						v-if="diffOpen"
						data-testid="revision-diff"
						class="mt-3 overflow-hidden rounded-xl border border-blue-100 bg-white dark:border-blue-900/40 dark:bg-gray-900"
					>
						<div
							class="flex items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-800"
						>
							<div class="min-w-0">
								<p class="text-sm font-semibold text-gray-700 dark:text-gray-200">
									{{ t("admin.postEdit.revisionDiffTitle") }}
								</p>
								<div
									v-if="revisionDiff"
									data-testid="revision-diff-summary"
									class="mt-0.5 flex items-center gap-3 text-xs font-medium"
								>
									<span class="text-green-600 dark:text-green-400">
										{{ t("admin.postEdit.revisionDiffAdded", { n: revisionDiff.added }) }}
									</span>
									<span class="text-red-600 dark:text-red-400">
										{{ t("admin.postEdit.revisionDiffRemoved", { n: revisionDiff.removed }) }}
									</span>
								</div>
							</div>
							<button
								type="button"
								data-testid="revision-diff-close"
								class="shrink-0 inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 transition-colors"
								@click="closeRevisionDiff"
							>
								<Icon icon="lucide:x" class="w-3.5 h-3.5" />
								{{ t("common.action.close") }}
							</button>
						</div>
						<div
							v-if="diffLoading"
							data-testid="revision-diff-loading"
							class="flex items-center gap-2 px-4 py-3 text-sm text-gray-500"
						>
							<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
							{{ t("admin.postEdit.revisionDiffLoading") }}
						</div>
						<div
							v-else-if="diffError"
							data-testid="revision-diff-error"
							role="alert"
							class="px-4 py-3 text-sm text-red-600 dark:text-red-400"
						>
							{{ diffError }}
						</div>
						<template v-else-if="revisionDiff">
							<p
								v-if="revisionDiff.truncated"
								data-testid="revision-diff-truncated"
								class="border-b border-amber-100 bg-amber-50 px-4 py-2 text-xs text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
							>
								{{ t("admin.postEdit.revisionDiffTruncated") }}
							</p>
							<p
								v-if="revisionDiff.lines.length === 0"
								data-testid="revision-diff-empty"
								class="px-4 py-3 text-sm text-gray-500 dark:text-gray-400"
							>
								{{ t("admin.postEdit.revisionDiffEmpty") }}
							</p>
							<div v-else class="overflow-x-auto font-mono text-xs leading-5">
								<DiffLine
									v-for="(line, index) in revisionDiff.lines"
									:key="index"
									:line="line"
									data-testid="revision-diff-line"
								/>
							</div>
						</template>
					</div>
				</div>
			</div>

			<!-- Reusable post templates: editorial scaffolding, never publishes. -->
			<div
				data-testid="post-templates"
				class="border border-gray-100 dark:border-gray-800 rounded-2xl overflow-hidden"
			>
				<button
					type="button"
					data-testid="templates-toggle"
					class="w-full flex items-center justify-between px-5 py-3 text-sm font-semibold text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="toggleTemplates"
				>
					<span class="flex items-center gap-2">
						<Icon icon="lucide:layout-template" class="w-4 h-4 text-violet-500" />
						{{ t("admin.postEdit.postTemplates") }}
					</span>
					<Icon
						:icon="templatesOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'"
						class="w-4 h-4 text-gray-400"
					/>
				</button>
				<div
					v-if="templatesOpen"
					class="border-t border-gray-100 dark:border-gray-800 p-4 space-y-3 bg-gray-50/50 dark:bg-gray-800/40"
				>
					<p class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.templatesHint") }}
					</p>
					<div
						v-if="templateMessage"
						:role="templateFailed ? 'alert' : 'status'"
						data-testid="template-message"
						:class="
							templateFailed
								? 'text-sm text-red-600 dark:text-red-400'
								: 'text-sm text-green-600 dark:text-green-400'
						"
					>
						{{ templateMessage }}
					</div>
					<div v-if="templatesLoading" class="flex items-center gap-2 text-sm text-gray-500">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.postEdit.templatesLoading") }}
					</div>
					<div v-else-if="templatesError" role="alert" class="flex items-center gap-3 text-sm">
						<span class="text-red-600 dark:text-red-400">{{ templatesError }}</span>
						<button
							type="button"
							class="text-blue-600 dark:text-blue-400 hover:underline"
							@click="loadTemplates"
						>
							{{ t("common.action.retry") }}
						</button>
					</div>
					<template v-else-if="templates.length > 0">
						<div
							v-for="template in templates"
							:key="template.id"
							data-testid="template-item"
							class="flex items-start justify-between gap-3 px-3 py-2 rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800"
						>
							<div class="min-w-0">
								<p class="text-sm font-medium text-gray-800 dark:text-gray-200 truncate">
									{{ template.name }}
								</p>
								<p
									v-if="template.description"
									class="text-xs text-gray-500 dark:text-gray-400 line-clamp-2"
								>
									{{ template.description }}
								</p>
								<p class="text-[10px] text-gray-500 dark:text-gray-400 mt-0.5">
									{{ availableTemplateFields(template).map(templateFieldLabel).join(" · ") }}
								</p>
							</div>
							<button
								type="button"
								data-testid="template-apply"
								:disabled="templateApplyingId !== null"
								class="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-violet-600 hover:bg-violet-50 dark:hover:bg-violet-900/20 disabled:opacity-50 transition-colors"
								@click="beginApplyTemplate(template)"
							>
								<Icon
									:icon="templateApplyingId === template.id ? 'lucide:loader-2' : 'lucide:sparkles'"
									class="w-3.5 h-3.5"
									:class="{ 'animate-spin': templateApplyingId === template.id }"
								/>
								{{ t("admin.postEdit.templateApply") }}
							</button>
						</div>
					</template>
					<p v-else class="text-sm text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.templatesEmpty") }}
					</p>

					<div
						v-if="pendingTemplate"
						data-testid="template-confirm"
						class="p-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 space-y-2"
					>
						<p class="text-sm font-medium text-gray-800 dark:text-gray-200">
							{{ t("admin.postEdit.templateConfirmTitle", { name: pendingTemplate.name }) }}
						</p>
						<p class="text-xs text-gray-600 dark:text-gray-300">
							{{ t("admin.postEdit.templateConfirmHint") }}
						</p>
						<div class="flex flex-wrap gap-2">
							<label
								v-for="field in availableTemplateFields(pendingTemplate)"
								:key="field"
								class="flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 cursor-pointer"
							>
								<input
									type="checkbox"
									:checked="templateConfirmFields.includes(field)"
									@change="toggleTemplateConfirmField(field)"
								/>
								{{ templateFieldLabel(field) }}
							</label>
						</div>
						<div class="flex items-center gap-2 pt-1">
							<button
								type="button"
								data-testid="template-confirm-apply"
								class="px-3 py-1.5 text-xs rounded-lg font-medium bg-violet-600 text-white hover:bg-violet-700 transition-colors"
								@click="confirmApplyTemplate"
							>
								{{ t("admin.postEdit.templateConfirm") }}
							</button>
							<button
								type="button"
								data-testid="template-confirm-cancel"
								class="px-3 py-1.5 text-xs rounded-lg font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
								@click="cancelTemplateConfirm"
							>
								{{ t("admin.postEdit.templateCancel") }}
							</button>
						</div>
					</div>
				</div>
			</div>

			<div
				class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5 space-y-5"
			>
				<div>
					<label
						for="post-title"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
					>
						<Icon icon="lucide:file-text" class="w-4 h-4 text-blue-500" />
						{{ t("admin.postEdit.title") }} <span class="text-red-500">*</span>
					</label>
					<input
						id="post-title"
						v-model="formData.title"
						type="text"
						required
						:placeholder="t('admin.postEdit.titlePlaceholder')"
						class="w-full text-lg h-12 px-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					/>
					<button
						v-if="!isNew || !formData.slug"
						type="button"
						@click="formData.slug = generateSlug(formData.title || '')"
						class="mt-2 text-xs text-blue-600 hover:text-blue-700 dark:text-blue-400"
					>
						{{ t("admin.postEdit.autoSlug") }}
					</button>
				</div>

				<div>
					<label
						for="post-slug"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
					>
						<Icon icon="lucide:link" class="w-4 h-4 text-gray-400" />
						{{ t("admin.postEdit.slug") }}
					</label>
					<input
						id="post-slug"
						v-model="formData.slug"
						type="text"
						:placeholder="t('admin.postEdit.slugPlaceholder')"
						class="w-full font-mono px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					/>
					<p class="text-xs text-gray-500 dark:text-gray-400 mt-1.5">
						{{ t("admin.postEdit.urlPreview", { slug: formData.slug || "slug" }) }}
					</p>
				</div>

				<div>
					<label
						for="post-language"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
					>
						<Icon icon="lucide:languages" class="w-4 h-4 text-emerald-500" />
						{{ t("admin.postEdit.language") }}
					</label>
					<select
						id="post-language"
						v-model="formData.language"
						name="language"
						required
						aria-required="true"
						class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-2.5 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-emerald-500 focus:border-transparent transition-all"
					>
						<option value="zh">{{ t("admin.postEdit.languageZh") }}</option>
						<option value="en">{{ t("admin.postEdit.languageEn") }}</option>
					</select>
					<p class="text-xs text-gray-500 dark:text-gray-400 mt-1.5">
						{{ t("admin.postEdit.languageHint") }}
					</p>
				</div>

				<div>
					<div class="flex flex-wrap items-center justify-between gap-2 mb-2">
						<label
							for="post-excerpt"
							class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300"
						>
							<Icon icon="lucide:align-left" class="w-4 h-4 text-gray-400" />
							{{ t("admin.postEdit.excerpt") }}
						</label>
						<button
							v-if="aiSummaryEnabled && currentPostId"
							type="button"
							data-testid="generate-ai-summary"
							class="inline-flex items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1.5 text-xs font-medium text-violet-700 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-violet-900/40 dark:bg-violet-900/20 dark:text-violet-300 dark:hover:bg-violet-900/40 transition-colors"
							:disabled="aiSummaryBusy"
							@click="generateAISummaryAction"
						>
							<Icon
								:icon="aiSummaryBusy ? 'lucide:loader-2' : 'lucide:sparkles'"
								class="w-3.5 h-3.5"
								:class="{ 'animate-spin': aiSummaryBusy }"
							/>
							{{
								aiSummaryBusy
									? t("admin.postEdit.aiSummaryGenerating")
									: t("admin.postEdit.aiSummaryGenerate")
							}}
						</button>
					</div>
					<textarea
						id="post-excerpt"
						v-model="formData.excerpt"
						rows="2"
						:placeholder="t('admin.postEdit.excerptPlaceholder')"
						class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
					/>
					<div
						v-if="aiSummarySuggestion"
						data-testid="ai-summary-suggestion"
						class="mt-2 rounded-xl border border-violet-200 bg-violet-50/60 p-3 dark:border-violet-900/40 dark:bg-violet-900/20"
					>
						<p class="text-xs font-medium text-violet-700 dark:text-violet-300">
							{{ t("admin.postEdit.aiSummarySuggested") }}
						</p>
						<p
							class="mt-1 whitespace-pre-wrap break-words text-sm text-gray-700 dark:text-gray-200"
						>
							{{ aiSummarySuggestion }}
						</p>
						<div class="mt-2 flex gap-2">
							<button
								type="button"
								data-testid="apply-ai-summary"
								class="inline-flex items-center rounded-lg bg-violet-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-violet-700 transition-colors"
								@click="applyAISummarySuggestion"
							>
								{{ t("admin.postEdit.aiSummaryApply") }}
							</button>
							<button
								type="button"
								data-testid="discard-ai-summary"
								class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700 transition-colors"
								@click="discardAISummarySuggestion"
							>
								{{ t("admin.postEdit.aiSummaryDiscard") }}
							</button>
						</div>
					</div>
					<p
						v-if="aiSummaryError"
						data-testid="ai-summary-error"
						role="alert"
						class="mt-2 text-xs text-red-600 dark:text-red-400"
					>
						{{ aiSummaryError }}
					</p>
				</div>
			</div>

			<div class="grid gap-4 sm:grid-cols-2">
				<div
					class="bg-gradient-to-br from-amber-50 dark:from-amber-900/20 to-white dark:to-gray-900 border border-amber-100 dark:border-amber-900/30 rounded-2xl p-5"
				>
					<label
						for="post-author"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
					>
						<Icon icon="lucide:user" class="w-4 h-4 text-amber-500" />
						{{ t("admin.postEdit.author") }}
					</label>
					<select
						id="post-author"
						v-model="formData.author_id"
						class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm disabled:opacity-50 disabled:cursor-not-allowed focus:ring-2 focus:ring-amber-500 focus:border-transparent transition-all"
						:disabled="!!authorsError || !authorOptions.length"
					>
						<!-- Only pen-named admins are assignable (the only public writers);
                 "me" is always the default. -->
						<option v-for="a in authorOptions" :key="a.id" :value="a.id">
							{{ a.label }}
						</option>
					</select>
					<button
						v-if="authorsError"
						type="button"
						class="mt-2 text-xs text-red-500 hover:underline"
						@click="refreshAuthors()"
					>
						{{ t("admin.postEdit.authorLoadFailed") }}
					</button>
					<p v-else class="mt-1.5 text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.authorHint") }}
					</p>
				</div>

				<div
					class="bg-gradient-to-br from-purple-50 dark:from-purple-900/20 to-white dark:to-gray-900 border border-purple-100 dark:border-purple-900/30 rounded-2xl p-5"
				>
					<label
						for="post-category"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
					>
						<Icon icon="lucide:folder" class="w-4 h-4 text-purple-500" />
						{{ t("admin.postEdit.category") }}
					</label>
					<select
						id="post-category"
						v-model="formData.category_id"
						class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
					>
						<option :value="undefined">{{ t("admin.postEdit.selectCategory") }}</option>
						<option v-for="cat in categories" :key="cat.id" :value="cat.id">
							{{ cat.name }}
						</option>
					</select>
				</div>

				<div
					class="bg-gradient-to-br from-pink-50 dark:from-pink-900/20 to-white dark:to-gray-900 border border-pink-100 dark:border-pink-900/30 rounded-2xl p-5"
				>
					<!-- Section heading for the tag multi-select; the per-tag labels
               below are the accessible names for the checkboxes, so this
               heading stays a plain <p>, not a <label> with no target. -->
					<p
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
					>
						<Icon icon="lucide:tag" class="w-4 h-4 text-pink-500" />
						{{ t("admin.postEdit.tags") }}
					</p>
					<div v-if="tags.length > 0">
						<div class="relative mb-2">
							<Icon
								icon="lucide:search"
								class="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-400"
							/>
							<input
								v-model="tagSearch"
								type="text"
								:placeholder="t('admin.postEdit.searchTags')"
								:aria-label="t('admin.postEdit.searchTags')"
								class="w-full pl-8 pr-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 focus:ring-2 focus:ring-pink-500 focus:border-transparent transition-all"
							/>
						</div>
						<div
							v-if="visibleEditorTags.length === 0"
							class="text-sm text-gray-600 dark:text-gray-300 mb-2"
						>
							{{ t("admin.postEdit.noMatchingTags") }}
						</div>
						<div v-else class="flex flex-wrap gap-2 max-h-32 overflow-y-auto">
							<label
								v-for="tag in visibleEditorTags"
								:key="tag.id"
								class="flex items-center gap-1.5 px-3 py-1.5 rounded-full text-sm cursor-pointer transition-all"
								:class="
									formData.tag_ids?.includes(tag.id)
										? 'bg-gradient-to-r from-pink-500 to-rose-500 text-white shadow-md'
										: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400 hover:bg-pink-100 dark:hover:bg-pink-900/50'
								"
							>
								<input
									type="checkbox"
									class="sr-only"
									:checked="formData.tag_ids?.includes(tag.id) ?? false"
									@change="toggleTag(tag.id)"
								/>
								#{{ tag.name }}
							</label>
						</div>
					</div>
					<p v-else class="text-sm text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.noTags") }}
					</p>
				</div>

				<div
					class="bg-gradient-to-br from-indigo-50 dark:from-indigo-900/20 to-white dark:to-gray-900 border border-indigo-100 dark:border-indigo-900/30 rounded-2xl p-5"
				>
					<label
						for="post-series"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
					>
						<Icon icon="lucide:layers" class="w-4 h-4 text-indigo-500" />
						{{ t("admin.postEdit.series") }}
					</label>
					<div class="space-y-3">
						<select
							id="post-series"
							v-model="formData.series_id"
							class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-transparent transition-all"
						>
							<option :value="undefined">{{ t("admin.postEdit.seriesNone") }}</option>
							<option v-for="s in series" :key="s.id" :value="s.id">
								{{ s.title }}
							</option>
						</select>
						<!-- series_order is only meaningful inside a series; when the admin
                 clears the membership, drop the order back to 0 so a standalone
                 post never carries a stray position -->
						<div class="flex items-center gap-3">
							<label
								for="post-series-order"
								class="text-sm text-gray-600 dark:text-gray-400 shrink-0"
							>
								{{ t("admin.postEdit.seriesOrder") }}
							</label>
							<input
								id="post-series-order"
								v-model.number="formData.series_order"
								type="number"
								min="0"
								:disabled="!formData.series_id"
								class="w-28 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm disabled:opacity-50 disabled:cursor-not-allowed focus:ring-2 focus:ring-indigo-500 focus:border-transparent transition-all"
							/>
						</div>
					</div>
				</div>
			</div>

			<div
				class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5"
			>
				<div class="flex items-center justify-between mb-3">
					<label
						for="post-content"
						class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300"
					>
						<Icon icon="lucide:edit-3" class="w-4 h-4 text-blue-500" />
						{{ t("admin.postEdit.contentLabel") }} <span class="text-red-500">*</span>
					</label>
					<div class="flex items-center gap-2">
						<button
							v-if="aiReviewEnabled && currentPostId"
							type="button"
							data-testid="generate-ai-review"
							class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-sky-700 hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-sky-900/40 dark:bg-sky-900/20 dark:text-sky-300 dark:hover:bg-sky-900/40 transition-colors"
							:disabled="aiReviewBusy"
							@click="generateAIReviewAction"
						>
							<Icon
								:icon="aiReviewBusy ? 'lucide:loader-2' : 'lucide:scan-search'"
								class="w-3.5 h-3.5"
								:class="{ 'animate-spin': aiReviewBusy }"
							/>
							{{
								aiReviewBusy
									? t("admin.postEdit.aiReviewGenerating")
									: t("admin.postEdit.aiReviewGenerate")
							}}
						</button>
						<button
							type="button"
							@click="showPreview = !showPreview"
							class="text-xs px-3 py-1 rounded-lg transition-colors"
							:class="
								showPreview
									? 'bg-blue-100 dark:bg-blue-900/30 text-blue-600 dark:text-blue-400'
									: 'bg-gray-100 dark:bg-gray-800 text-gray-500 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700'
							"
						>
							<Icon
								:icon="showPreview ? 'lucide:edit-3' : 'lucide:eye'"
								class="w-3.5 h-3.5 inline mr-1"
							/>
							{{ showPreview ? t("admin.postEdit.edit") : t("admin.postEdit.preview") }}
						</button>
					</div>
				</div>

				<div class="flex items-center gap-1 mb-3 flex-wrap">
					<button
						type="button"
						@click="wrapSelection('**', '**')"
						:title="t('admin.postEdit.toolbar.bold')"
						:aria-label="t('admin.postEdit.toolbar.bold')"
						class="toolbar-btn"
					>
						<b>B</b>
					</button>
					<button
						type="button"
						@click="wrapSelection('*', '*')"
						:title="t('admin.postEdit.toolbar.italic')"
						:aria-label="t('admin.postEdit.toolbar.italic')"
						class="toolbar-btn italic"
					>
						<i>I</i>
					</button>
					<span class="w-px h-5 bg-gray-200 dark:bg-gray-700 mx-1" />
					<button
						type="button"
						@click="insertHeading(1)"
						:title="t('admin.postEdit.toolbar.heading1')"
						:aria-label="t('admin.postEdit.toolbar.heading1')"
						class="toolbar-btn"
					>
						H1
					</button>
					<button
						type="button"
						@click="insertHeading(2)"
						:title="t('admin.postEdit.toolbar.heading2')"
						:aria-label="t('admin.postEdit.toolbar.heading2')"
						class="toolbar-btn"
					>
						H2
					</button>
					<button
						type="button"
						@click="insertHeading(3)"
						:title="t('admin.postEdit.toolbar.heading3')"
						:aria-label="t('admin.postEdit.toolbar.heading3')"
						class="toolbar-btn"
					>
						H3
					</button>
					<span class="w-px h-5 bg-gray-200 dark:bg-gray-700 mx-1" />
					<button
						type="button"
						@click="insertLink()"
						:title="t('admin.postEdit.toolbar.link')"
						:aria-label="t('admin.postEdit.toolbar.link')"
						class="toolbar-btn"
					>
						<Icon icon="lucide:link" class="w-3.5 h-3.5" />
					</button>
					<button
						type="button"
						@click="triggerImagePicker"
						:disabled="isUploading"
						:title="t('admin.postEdit.toolbar.uploadImage')"
						:aria-label="t('admin.postEdit.toolbar.uploadImage')"
						class="toolbar-btn"
					>
						<Icon
							:icon="isUploading ? 'lucide:loader-2' : 'lucide:image'"
							:class="{ 'animate-spin': isUploading }"
							class="w-3.5 h-3.5"
						/>
					</button>
					<button
						type="button"
						@click="showMediaPicker = true"
						:title="t('admin.postEdit.toolbar.mediaLibrary')"
						:aria-label="t('admin.postEdit.toolbar.mediaLibrary')"
						class="toolbar-btn"
					>
						<Icon icon="lucide:images" class="w-3.5 h-3.5" />
					</button>
					<input
						id="image-upload-input"
						type="file"
						accept="image/*"
						class="hidden"
						@change="handleFileInput"
					/>
					<MediaPickerModal
						:open="showMediaPicker"
						@close="showMediaPicker = false"
						@select="insertFromLibrary"
					/>
				</div>

				<div class="relative" @dragover="onDragOver" @drop="onDrop">
					<div v-if="showPreview" class="grid grid-cols-2 gap-4">
						<textarea
							id="post-content"
							ref="textareaRef"
							v-model="formData.content"
							rows="15"
							required
							:placeholder="t('admin.postEdit.contentPlaceholder')"
							class="w-full font-mono text-sm px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
							@paste="onPaste"
						/>
						<div
							class="prose prose-sm dark:prose-invert max-w-none overflow-y-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
						>
							<!-- Preview must render the SAME way the public article does
                   (markdown -> segments -> sanitized HTML), otherwise the
                   editor shows raw markdown source and misleads the author.
                   MarkdownContent (auto-imported) is exactly the component
                   /posts/[slug] uses. -->
							<MarkdownContent
								:content="formData.content || ''"
								:image-metadata="existingPost?.image_metadata"
							/>
						</div>
					</div>
					<textarea
						v-else
						id="post-content"
						ref="textareaRef"
						v-model="formData.content"
						rows="15"
						required
						:placeholder="t('admin.postEdit.contentPlaceholder')"
						class="w-full font-mono text-sm px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
						@paste="onPaste"
					/>
					<div
						v-if="isUploading"
						class="absolute inset-0 flex items-center justify-center bg-white/80 dark:bg-gray-900/80 rounded-xl"
					>
						<div class="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
							<Icon icon="lucide:loader-2" class="w-5 h-5 animate-spin" />
							{{ t("admin.postEdit.uploading") }}
						</div>
					</div>
					<div v-if="uploadError" role="alert" class="mt-2 text-xs text-red-500">
						{{ uploadError }}
					</div>
				</div>

				<p class="text-xs text-gray-600 dark:text-gray-300 mt-2">
					{{ t("admin.postEdit.contentHint") }}
				</p>
				<div
					v-if="aiReviewResult"
					data-testid="ai-review-result"
					class="mt-3 rounded-xl border border-sky-200 bg-sky-50/60 p-4 dark:border-sky-900/40 dark:bg-sky-900/20"
				>
					<div class="flex items-start justify-between gap-3">
						<div class="min-w-0">
							<p class="text-xs font-semibold text-sky-700 dark:text-sky-300">
								{{ t("admin.postEdit.aiReviewTitle") }}
							</p>
							<p
								class="mt-1 whitespace-pre-wrap break-words text-sm text-gray-700 dark:text-gray-200"
							>
								{{ aiReviewResult.summary }}
							</p>
						</div>
						<button
							type="button"
							data-testid="close-ai-review"
							class="shrink-0 rounded-lg px-2 py-1 text-xs font-medium text-gray-500 hover:bg-white/70 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800/70 dark:hover:text-gray-200 transition-colors"
							@click="clearAIReview"
						>
							{{ t("admin.postEdit.aiReviewClose") }}
						</button>
					</div>
					<p
						v-if="!aiReviewResult.suggestions.length"
						class="mt-2 text-sm text-gray-600 dark:text-gray-300"
					>
						{{ t("admin.postEdit.aiReviewEmpty") }}
					</p>
					<ul v-else class="mt-3 space-y-2">
						<li
							v-for="(item, index) in aiReviewResult.suggestions"
							:key="index"
							class="rounded-lg border border-sky-100 bg-white/70 p-3 dark:border-sky-900/30 dark:bg-gray-900/40"
						>
							<div class="flex flex-wrap items-center gap-2 text-xs">
								<span
									:class="[
										'rounded-full px-2 py-0.5 font-medium',
										aiReviewPriorityClass(item.priority),
									]"
								>
									{{ aiReviewPriorityLabel(item.priority) }}
								</span>
								<span class="text-gray-500 dark:text-gray-400">{{ item.category }}</span>
							</div>
							<p class="mt-1 text-sm font-medium text-gray-800 dark:text-gray-100">
								{{ item.issue }}
							</p>
							<p class="mt-1 text-sm text-gray-600 dark:text-gray-300">
								{{ item.suggestion }}
							</p>
						</li>
					</ul>
				</div>
				<p
					v-if="aiReviewError"
					data-testid="ai-review-error"
					role="alert"
					class="mt-2 text-xs text-red-600 dark:text-red-400"
				>
					{{ aiReviewError }}
				</p>
			</div>

			<div
				class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5 space-y-4"
			>
				<div class="flex items-start gap-3">
					<input
						id="published"
						v-model="formData.published"
						type="checkbox"
						class="w-5 h-5 rounded border-gray-300 text-blue-600 focus:ring-blue-500 mt-0.5"
					/>
					<label for="published" class="cursor-pointer">
						<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
							{{
								formData.published
									? t("admin.postEdit.publishedOn")
									: t("admin.postEdit.saveAsDraft")
							}}
						</span>
						<!-- A published post with a future publish_at is scheduled — mirror
                 the list page's Scheduled chip so the two surfaces agree. -->
						<span
							v-if="isScheduledFuture"
							class="ml-2 text-xs px-2 py-0.5 rounded-full bg-amber-100 dark:bg-amber-900/40 text-amber-700 dark:text-amber-300"
						>
							{{ t("admin.postEdit.scheduledBadge") }}
						</span>
					</label>
				</div>

				<div class="flex items-start gap-3">
					<input
						id="pinned"
						v-model="formData.pinned"
						type="checkbox"
						class="w-5 h-5 rounded border-gray-300 text-amber-600 focus:ring-amber-500 mt-0.5"
					/>
					<label for="pinned" class="cursor-pointer">
						<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
							{{ formData.pinned ? t("admin.postEdit.pinned") : t("admin.postEdit.pin") }}
						</span>
					</label>
				</div>

				<!-- Per-post comments toggle: closing the door keeps the
             existing conversation visible but stops new comments on this post
             (privacy, stale content, high-noise threads). -->
				<div class="flex items-start gap-3">
					<input
						id="comments-enabled"
						v-model="formData.comments_enabled"
						type="checkbox"
						class="w-5 h-5 rounded border-gray-300 text-emerald-600 focus:ring-emerald-500 mt-0.5"
					/>
					<label for="comments-enabled" class="cursor-pointer">
						<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
							{{
								formData.comments_enabled
									? t("admin.postEdit.commentsEnabled")
									: t("admin.postEdit.commentsDisabled")
							}}
						</span>
					</label>
				</div>

				<div class="flex items-start gap-3">
					<input
						id="publish_at"
						v-model="formData.publish_at"
						type="datetime-local"
						class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					/>
					<label
						for="publish_at"
						class="text-sm font-medium text-gray-700 dark:text-gray-300 pt-1.5 whitespace-nowrap"
					>
						{{ t("admin.postEdit.schedulePublish") }}
					</label>
				</div>

				<!-- Scheduled-publish notification note: the blog has
             no background scheduler, so a scheduled post goes live silently —
             followers/Web Push subscribers are NOT notified when publish_at
             crosses. Tell the operator up front so they can notify manually
             (the editor's notify button) instead of discovering the gap after
             the fact. -->
				<p
					v-if="formData.published && formData.publish_at"
					class="flex items-start gap-2 text-xs text-amber-700 dark:text-amber-400"
					role="note"
				>
					<Icon
						icon="lucide:info"
						class="w-3.5 h-3.5 mt-0.5 shrink-0"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("admin.postEdit.scheduledNoNotifyHint") }}
				</p>

				<div class="flex items-start gap-3">
					<input
						id="cover_image"
						v-model="formData.cover_image"
						type="text"
						:placeholder="t('admin.postEdit.coverImagePlaceholder')"
						class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					/>
					<button
						type="button"
						class="shrink-0 px-2.5 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 text-gray-500 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
						:title="t('admin.postEdit.toolbar.coverFromLibrary')"
						:aria-label="t('admin.postEdit.toolbar.coverFromLibrary')"
						@click="showCoverPicker = true"
					>
						<Icon icon="lucide:images" class="w-4 h-4" />
					</button>
					<label
						for="cover_image"
						class="text-sm font-medium text-gray-700 dark:text-gray-300 pt-1.5 whitespace-nowrap"
					>
						{{ t("admin.postEdit.coverImage") }}
					</label>
					<MediaPickerModal
						:open="showCoverPicker"
						@close="showCoverPicker = false"
						@select="insertCoverFromLibrary"
					/>
				</div>

				<div
					data-testid="post-audio-editor"
					class="rounded-xl border border-gray-200 dark:border-gray-700 p-3 space-y-2"
				>
					<div class="flex items-center justify-between gap-2">
						<label for="audio_url" class="text-sm font-medium text-gray-700 dark:text-gray-300">
							{{ t("admin.postEdit.audio.title") }}
						</label>
						<button
							v-if="formData.audio_url"
							type="button"
							data-testid="audio-remove"
							class="text-xs text-red-600 hover:underline dark:text-red-400"
							@click="clearAudio"
						>
							{{ t("admin.postEdit.audio.remove") }}
						</button>
					</div>
					<p class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.postEdit.audio.hint") }}
					</p>
					<div class="flex flex-wrap items-center gap-2">
						<input
							id="audio_url"
							v-model="formData.audio_url"
							type="text"
							:placeholder="t('admin.postEdit.audio.placeholder')"
							class="min-w-0 flex-1 px-3 py-2 rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
						/>
						<label
							class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-gray-200 px-3 py-2 text-xs text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
						>
							<Icon icon="lucide:upload" class="w-3.5 h-3.5" />
							{{
								isAudioUploading ? t("admin.postEdit.uploading") : t("admin.postEdit.audio.upload")
							}}
							<input
								data-testid="audio-file-input"
								type="file"
								accept="audio/mpeg,audio/mp4,audio/ogg,audio/wav,audio/x-m4a,audio/x-wav,.mp3,.m4a,.ogg,.wav"
								class="sr-only"
								:disabled="isAudioUploading"
								@change="onAudioFileChange"
							/>
						</label>
					</div>
					<p v-if="audioUploadError" role="alert" class="text-xs text-red-600 dark:text-red-400">
						{{ audioUploadError }}
					</p>
					<audio
						v-if="formData.audio_url"
						controls
						preload="metadata"
						:src="formData.audio_url"
						class="w-full"
						:aria-label="t('admin.postEdit.audio.playerLabel')"
					></audio>
					<div
						v-if="formData.audio_url"
						class="flex flex-wrap items-center gap-2 text-xs text-gray-600 dark:text-gray-300"
					>
						<label for="audio_duration_seconds">
							{{ t("admin.postEdit.audio.duration") }}
						</label>
						<input
							id="audio_duration_seconds"
							v-model.number="formData.audio_duration_seconds"
							type="number"
							min="1"
							max="86400"
							class="w-24 rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-gray-900 dark:text-gray-100"
						/>
					</div>
					<textarea
						v-if="formData.audio_url"
						v-model="formData.audio_transcript"
						rows="4"
						:placeholder="t('admin.postEdit.audio.transcriptPlaceholder')"
						:aria-label="t('admin.postEdit.audio.transcript')"
						class="w-full rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					></textarea>
				</div>
			</div>

			<!-- Per-post reading trend: a compact 30-day
           sparkline so the operator can tell a gaining post from a decaying
           one at a glance. The card renders only for existing posts (new
           drafts have no views); a failed fetch shows an inline retry instead
           of blocking editing — analytics is garnish, not a gate. -->
			<div
				v-if="currentPostId"
				class="mt-6 border border-gray-200 dark:border-gray-700 rounded-xl p-4"
			>
				<template v-if="viewsTrend && !viewsTrendFailed">
					<div class="flex items-baseline justify-between mb-2">
						<span class="text-sm font-medium text-gray-900 dark:text-gray-100">
							{{ t("admin.postEdit.readingTrend.title") }}
						</span>
						<span class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.postEdit.readingTrend.total", { total: viewsTrend.total }) }}
						</span>
					</div>
					<div class="flex items-end gap-[2px] h-12" aria-hidden="true">
						<div
							v-for="point in viewsTrend.series"
							:key="point.day"
							class="flex-1 rounded-sm bg-blue-500/70 dark:bg-blue-400/60"
							:title="`${point.day}: ${point.views}`"
							:style="{ height: `${Math.max(2, (point.views / trendMax) * 100)}%` }"
						/>
					</div>
					<p class="mt-1 text-[10px] text-gray-600 dark:text-gray-300">
						{{ t("admin.postEdit.readingTrend.hint") }}
					</p>
				</template>
				<div v-else-if="viewsTrendFailed" class="flex items-center justify-between">
					<span class="text-sm text-red-600 dark:text-red-400">
						{{ t("admin.postEdit.readingTrend.failed") }}
					</span>
					<button
						type="button"
						class="text-xs text-blue-600 dark:text-blue-400 hover:underline"
						@click="loadViewsTrend"
					>
						{{ t("common.action.retry") }}
					</button>
				</div>
			</div>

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

		<section
			v-if="currentPostId && previewable"
			class="mt-6 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
		>
			<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
				<h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
					{{ t("admin.postEdit.previewLinksTitle") }}
				</h2>
				<button
					v-if="previewLinks.length > 0"
					type="button"
					:disabled="previewLinksBusy"
					class="text-xs text-red-600 dark:text-red-400 hover:underline disabled:opacity-50"
					@click="revokeAllPreviewLinks"
				>
					{{ t("admin.postEdit.revokeAllPreviewLinks") }}
				</button>
			</div>

			<p v-if="previewLinksLoading" class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.previewLinksLoading") }}
			</p>
			<template v-else>
				<p v-if="previewLinksError" role="alert" class="text-sm text-red-600 dark:text-red-400">
					{{ previewLinksError }}
				</p>
				<p v-else-if="previewLinks.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.postEdit.previewLinksEmpty") }}
				</p>
				<ul v-if="previewLinks.length > 0" class="space-y-2">
					<li
						v-for="link in previewLinks"
						:key="link.id"
						class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
					>
						<div class="text-xs text-gray-600 dark:text-gray-400">
							<span>{{
								t("admin.postEdit.previewLinkCreatedAt", {
									time: formatApiTime(link.created_at),
								})
							}}</span>
							<span class="mx-1">·</span>
							<span>{{
								t("admin.postEdit.previewLinkExpiresAt", {
									time: formatApiTime(link.expires_at),
								})
							}}</span>
						</div>
						<button
							type="button"
							:disabled="previewLinksBusy"
							class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
							@click="revokePreviewLink(link.id)"
						>
							{{ t("admin.postEdit.revokePreviewLink") }}
						</button>
					</li>
				</ul>
				<p
					v-if="previewLinksMessage"
					role="status"
					class="mt-2 text-xs text-green-600 dark:text-green-400"
				>
					{{ previewLinksMessage }}
				</p>
			</template>
		</section>

		<section
			v-if="currentPostId"
			class="mt-6 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
		>
			<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
				<h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
					{{ t("admin.postEdit.translationsTitle") }}
				</h2>
			</div>
			<p class="text-xs text-gray-500 dark:text-gray-400 mb-3">
				{{ t("admin.postEdit.translationsHint") }}
			</p>
			<p v-if="translations.length === 0" class="text-sm text-gray-500 dark:text-gray-400 mb-3">
				{{ t("admin.postEdit.translationsEmpty") }}
			</p>
			<ul v-else class="space-y-2 mb-3">
				<li
					v-for="translation in translations"
					:key="translation.id"
					class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
				>
					<div class="flex flex-wrap items-center gap-2 text-sm">
						<NuxtLink
							:to="`/admin/posts/${translation.id}`"
							class="font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
						>
							{{ translation.title }}
						</NuxtLink>
						<span
							class="text-xs px-2 py-0.5 rounded-full bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
						>
							{{ translationLanguageLabel(translation.language) }}
						</span>
						<span class="text-xs text-gray-500 dark:text-gray-400">
							{{ translationStatusLabel(translation.status) }}
						</span>
						<span
							v-if="translation.ai_assisted"
							class="text-xs px-2 py-0.5 rounded-full bg-violet-50 dark:bg-violet-900/30 text-violet-700 dark:text-violet-300"
						>
							{{ t("admin.postEdit.aiAssistedBadge") }}
						</span>
					</div>
					<button
						type="button"
						:disabled="translationBusy"
						class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
						@click="unlinkTranslationAction"
					>
						{{ t("admin.postEdit.translationUnlink") }}
					</button>
				</li>
			</ul>
			<div class="flex flex-wrap items-center gap-2">
				<label for="translation-link-slug" class="sr-only">
					{{ t("admin.postEdit.translationSlugPlaceholder") }}
				</label>
				<input
					id="translation-link-slug"
					v-model="linkTranslationSlug"
					type="text"
					:placeholder="t('admin.postEdit.translationSlugPlaceholder')"
					class="flex-1 min-w-48 px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-950 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent"
				/>
				<button
					type="button"
					:disabled="translationBusy || !linkTranslationSlug.trim()"
					class="px-4 py-2 text-sm font-medium rounded-xl border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50"
					@click="linkTranslationAction"
				>
					{{ t("admin.postEdit.linkTranslation") }}
				</button>
			</div>
			<div v-if="!hasTargetTranslation" class="mt-3 flex flex-wrap items-center gap-2">
				<button
					type="button"
					:disabled="translationBusy"
					class="px-4 py-2 text-sm font-medium rounded-xl bg-blue-500 text-white hover:bg-blue-600 disabled:opacity-50"
					@click="createTranslationAction"
				>
					{{
						t("admin.postEdit.createTranslation", {
							language: translationLanguageLabel(targetTranslationLanguage),
						})
					}}
				</button>
				<button
					v-if="aiTranslationEnabled"
					type="button"
					data-testid="create-ai-translation"
					:disabled="translationBusy"
					class="px-4 py-2 text-sm font-medium rounded-xl border border-violet-300 dark:border-violet-700 text-violet-700 dark:text-violet-300 hover:bg-violet-50 dark:hover:bg-violet-950/30 disabled:opacity-50"
					@click="createAITranslationAction"
				>
					{{
						aiTranslationPending
							? t("admin.postEdit.creatingAiTranslation")
							: t("admin.postEdit.createAiTranslation", {
									language: translationLanguageLabel(targetTranslationLanguage),
								})
					}}
				</button>
			</div>
			<p
				v-if="aiTranslationEnabled && !hasTargetTranslation"
				class="mt-2 text-xs text-gray-500 dark:text-gray-400"
			>
				{{ t("admin.postEdit.aiTranslationHint") }}
			</p>
			<p v-if="translationError" role="alert" class="mt-3 text-sm text-red-600 dark:text-red-400">
				{{ translationError }}
			</p>
		</section>
	</div>
</template>
