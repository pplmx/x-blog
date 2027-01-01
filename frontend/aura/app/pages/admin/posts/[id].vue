<script setup lang="ts">
import type { AdminPostDetail, AdminPostTranslationItem, PostForm } from "~~/api/admin/posts";
import {
	createPostPreviewLink,
	fetchAdminPostMarkdown,
	restorePostRevision,
	useAdminPost,
} from "~~/api/admin/posts";
import { notifyPushSubscribers } from "~~/api/admin/push";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminSeries } from "~~/api/admin/series";
import { useAdminCategories, useAdminTags } from "~~/api/admin/taxonomy";
import { useAdminAuthors, useCurrentAdmin } from "~~/api/admin/users";
import type { ContentLanguage } from "~~/api/contracts/shared";
import { useSiteInfo } from "~~/api/site";

import { useAdminPostPersistence } from "~~/composables/useAdminPostPersistence";
import { useAdminTitle } from "~~/composables/useSeo";
import { copyToClipboard } from "~~/utils/clipboard";
import { downloadText } from "~~/utils/download";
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

const previewable = computed(() => {
	if (!currentPostId.value) return false;
	if (!formData.value.published) return true;
	const raw = formData.value.publish_at;
	if (!raw) return false;
	// publish_at holds the zone-less local datetime-local value; parse it in
	// the browser timezone (matching the publish payload) rather than as UTC.
	const at = new Date(raw);
	return !Number.isNaN(at.getTime()) && at.getTime() > Date.now();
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
		if (!(await ensureSavedForPostAction())) {
			previewLinkFailed.value = true;
			previewLinkMessage.value = t("admin.postEdit.previewLinkFailed");
			return;
		}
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

const categories = ref<Array<{ id: number; name: string }>>([]);
const tags = ref<Array<{ id: number; name: string }>>([]);
const series = ref<Array<{ id: number; title: string; slug: string }>>([]);
const existingPost = ref<AdminPostDetail | null>(null);

const {
	autoSaveError,
	autoSaveStatus,
	discardOfflineDraft,
	ensureSavedForPostAction,
	finishRevisionRestore,
	formatOfflineDraftTime,
	handleCancel,
	handleSubmit,
	isDirty,
	isSubmitting,
	markLoaded,
	offlineDraft,
	offlineDraftSavedAt,
	prepareForRevisionRestore,
	restoreOfflineDraft,
	runAutosave,
	saveSuccess,
	shouldWaitForAutosaveBeforeAction,
	submitError,
	waitForAutosaveIdle,
} = useAdminPostPersistence({
	isNew,
	postId,
	hydratedId,
	currentPostId,
	formData,
	tags,
	isNotifying,
	t,
	locale,
	navigate: (path, opts) => navigateTo(path, opts as never),
	onPersisted: (kind) => {
		previewLinksPanel.value?.refresh();
		if (kind !== "create") manifestPanel.value?.refresh();
	},
});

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
			markLoaded();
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

// Clearing the series membership drops the order back to 0 (a standalone post
// must not carry a stale position into the payload).
watch(
	() => formData.value.series_id,
	(val) => {
		if (val === undefined || val === null) formData.value.series_order = 0;
	},
);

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
	// Single-flight: set the guard BEFORE the autosave flush awaits so a
	// double-click cannot run two broadcasts. The forced flush bypasses the
	// autosave suppress check while still keeping other autosaves suppressed.
	if (isNotifying.value) return;
	if (!formData.value.published) return;
	notifyMessage.value = null;
	if (!formData.value.slug) {
		notifyFailed.value = true;
		notifyMessage.value = t("admin.postEdit.notifyRequiresSlug");
		return;
	}
	isNotifying.value = true;
	try {
		// Flush unsaved edits BEFORE broadcasting: a notify is a broadcast to every
		// subscriber, so it must never send the in-memory draft.
		if (isDirty.value) {
			if (shouldWaitForAutosaveBeforeAction()) {
				await waitForAutosaveIdle();
			}
			await runAutosave(true);
			if (isDirty.value) {
				notifyFailed.value = true;
				notifyMessage.value = t("admin.postEdit.notifyRequiresSave");
				return;
			}
		}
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

async function restoreRevisionSafely(id: number, revisionId: number) {
	if (!(await prepareForRevisionRestore())) {
		const error = new Error(t("admin.postEdit.autoSaveBusy")) as Error & {
			data?: { detail?: string };
		};
		error.data = { detail: t("admin.postEdit.autoSaveBusy") };
		throw error;
	}
	try {
		return await restorePostRevision(id, revisionId);
	} catch (err) {
		finishRevisionRestore();
		throw err;
	}
}

/** Refresh the editor form and clear any local draft after a revision restore. */
async function handleRevisionRestored() {
	discardOfflineDraft();
	try {
		// Re-fetch the live post so the form reflects the restored state.
		await postRefresh();
	} finally {
		finishRevisionRestore();
	}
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
				:restore-revision="restoreRevisionSafely"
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
