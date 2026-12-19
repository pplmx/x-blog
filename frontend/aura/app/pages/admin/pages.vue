<!--
  Admin Pages Page
  Static pages CMS: create, publish/unpublish, edit, translate and delete the
  admin-curated pages served publicly at /pages/{slug} (privacy, terms,
  contact, ...). Mirrors the admin series page (slug auto-generation from the
  title, inline row editing, confirm-before-delete) and the post editor's
  content-language/translation controls.
-->
<script setup lang="ts">
import { ref } from "vue";
import type {
	AdminPageDetail,
	AdminPageImportPreview,
	AdminPageInput,
	AdminPagePreviewLinkSummary,
	AdminPageRevisionDiff,
	AdminPageRevisionSummary,
	AdminPageTranslationItem,
} from "~~/api/admin/pages";
import {
	createAdminPage,
	createAdminPagePreviewLink,
	createPageTranslationDraft,
	deleteAdminPage,
	diffAdminPageRevision,
	fetchAdminPageMarkdown,
	fetchAdminPageRevisions,
	importAdminPage,
	linkPageTranslation,
	listAdminPagePreviewLinks,
	previewAdminPageImport,
	restoreAdminPageRevision,
	revokeAdminPagePreviewLink,
	revokeAllAdminPagePreviewLinks,
	unlinkPageTranslation,
	updateAdminPage,
	useAdminPages,
} from "~~/api/admin/pages";
import type { ContentLanguage } from "~~/api/contracts/shared";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.pages.seoTitle")) });

const languageFilter = ref<"" | ContentLanguage>("");
const pagesQuery = () => ({ language: languageFilter.value || undefined });
const { data: pages, pending, error, refresh } = await useAdminPages(pagesQuery);
const isProcessing = ref(false);
const actionError = ref<string | null>(null);
const exportingId = ref<number | null>(null);
const exportError = ref<string | null>(null);

const pageImportInput = ref<HTMLInputElement | null>(null);
const pageImportFile = ref<File | null>(null);
const pageImportPreview = ref<AdminPageImportPreview | null>(null);
const pageImportError = ref<string | null>(null);
const pageImportBusy = ref(false);
const pageImportNotice = ref<string | null>(null);

const editingId = ref<number | null>(null);

const newForm = ref<{
	title: string;
	slug: string;
	content: string;
	published: boolean;
	language: "" | ContentLanguage;
}>({ title: "", slug: "", content: "", published: false, language: "" });
const editingForm = ref<{
	title: string;
	slug: string;
	content: string;
	published: boolean;
	language: ContentLanguage;
}>({ title: "", slug: "", content: "", published: false, language: "zh" });

const translationBusy = ref(false);
const translationError = ref<string | null>(null);
const linkTranslationSlug = ref("");

const revisionsOpen = ref(false);
const revisionsLoading = ref(false);
const revisionsError = ref<string | null>(null);
const revisions = ref<AdminPageRevisionSummary[]>([]);
const revisionMessage = ref<string | null>(null);
const revisionFailed = ref(false);
const diffOpen = ref(false);
const diffLoading = ref(false);
const diffError = ref<string | null>(null);
const diffRevisionId = ref<number | null>(null);
const revisionDiff = ref<AdminPageRevisionDiff | null>(null);
const restoringId = ref<number | null>(null);
let diffRequestSeq = 0;

const previewLinks = ref<AdminPagePreviewLinkSummary[]>([]);
const previewLinksLoading = ref(false);
const previewLinksError = ref<string | null>(null);
const previewLinksMessage = ref<string | null>(null);
const previewLinksBusy = ref(false);
const previewLinkLoading = ref(false);
const previewLinkMessage = ref<string | null>(null);
const previewLinkFailed = ref(false);
let previewLinkTimer: ReturnType<typeof setTimeout> | null = null;
let previewLinksRequestSeq = 0;

const editingPage = computed(
	() => pages.value?.find((page) => page.id === editingId.value) ?? null,
);
const previewable = computed(() => !!editingPage.value && !editingPage.value.published);
const editingTranslations = computed<AdminPageTranslationItem[]>(
	() => editingPage.value?.translations ?? [],
);
const translationTargetLanguage = computed<ContentLanguage>(() =>
	editingForm.value.language === "zh" ? "en" : "zh",
);
const hasTargetTranslation = computed(() =>
	editingTranslations.value.some((item) => item.language === translationTargetLanguage.value),
);

function getErrorMessage(e: unknown): string {
	// Shared admin error surfacing: the backend envelope's human
	// message first, then a local non-HTTP error's own message, else the
	// localized fallback — never ofetch's technical "[POST] ...: xxx" string.
	return apiErrorMessage(e, t("admin.pages.operationFailed"));
}

function languageLabel(language: string | undefined): string {
	return language === "en" ? t("admin.pages.languageEn") : t("admin.pages.languageZh");
}

function translationStatusLabel(status: string): string {
	return status === "published"
		? t("admin.pages.translationStatusPublished")
		: t("admin.pages.translationStatusDraft");
}

function resetRevisionState() {
	diffRequestSeq += 1;
	revisionsOpen.value = false;
	revisionsLoading.value = false;
	revisionsError.value = null;
	revisions.value = [];
	revisionMessage.value = null;
	revisionFailed.value = false;
	closeRevisionDiff();
	restoringId.value = null;
}

function closeRevisionDiff() {
	diffRequestSeq += 1;
	diffOpen.value = false;
	diffLoading.value = false;
	diffError.value = null;
	diffRevisionId.value = null;
	revisionDiff.value = null;
}

function formatRevisionTime(iso: string): string {
	const parsed = parseApiDate(iso);
	return parsed ? parsed.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US") : iso;
}

function resetPreviewLinkState() {
	previewLinksRequestSeq += 1;
	previewLinks.value = [];
	previewLinksLoading.value = false;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	previewLinksBusy.value = false;
	previewLinkLoading.value = false;
	previewLinkMessage.value = null;
	previewLinkFailed.value = false;
	if (previewLinkTimer) {
		clearTimeout(previewLinkTimer);
		previewLinkTimer = null;
	}
}

async function loadPreviewLinks(pageId = editingId.value) {
	if (pageId === null) {
		previewLinks.value = [];
		previewLinksLoading.value = false;
		previewLinksError.value = null;
		return;
	}
	const seq = ++previewLinksRequestSeq;
	previewLinksLoading.value = true;
	previewLinksError.value = null;
	try {
		const response = await listAdminPagePreviewLinks(pageId);
		if (seq !== previewLinksRequestSeq || editingId.value !== pageId) return;
		previewLinks.value = response.items ?? [];
	} catch {
		if (seq !== previewLinksRequestSeq || editingId.value !== pageId) return;
		previewLinks.value = [];
		previewLinksError.value = t("admin.pages.previewLinksLoadFailed");
	} finally {
		if (seq === previewLinksRequestSeq) previewLinksLoading.value = false;
	}
}

async function revokePreviewLink(linkId: number) {
	const pageId = editingId.value;
	if (!pageId || previewLinksBusy.value) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		await revokeAdminPagePreviewLink(pageId, linkId);
		previewLinksMessage.value = t("admin.pages.previewLinkRevoked");
		await loadPreviewLinks(pageId);
	} catch {
		previewLinksError.value = t("admin.pages.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function revokeAllPreviewLinks() {
	const pageId = editingId.value;
	if (!pageId || previewLinksBusy.value || previewLinks.value.length === 0) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		const result = await revokeAllAdminPagePreviewLinks(pageId);
		previewLinksMessage.value = t("admin.pages.previewLinksRevoked", {
			n: result.revoked,
		});
		await loadPreviewLinks(pageId);
	} catch {
		previewLinksError.value = t("admin.pages.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function copyPreviewLink() {
	const pageId = editingId.value;
	if (!pageId || !previewable.value || previewLinkLoading.value) return;
	if (previewLinkTimer) clearTimeout(previewLinkTimer);
	previewLinkMessage.value = null;
	previewLinkFailed.value = false;
	previewLinkLoading.value = true;
	try {
		const link = await createAdminPagePreviewLink(pageId);
		if (!navigator.clipboard) throw new Error("clipboard unavailable");
		await navigator.clipboard.writeText(new URL(link.path, window.location.origin).toString());
		previewLinkMessage.value = t("admin.pages.previewLinkCopied");
		previewLinkTimer = setTimeout(() => {
			previewLinkMessage.value = null;
		}, 4000);
		void loadPreviewLinks(pageId);
	} catch {
		previewLinkFailed.value = true;
		previewLinkMessage.value = t("admin.pages.previewLinkFailed");
	} finally {
		previewLinkLoading.value = false;
	}
}

async function loadRevisions() {
	const pageId = editingId.value;
	if (pageId === null) return;
	revisionsLoading.value = true;
	revisionsError.value = null;
	try {
		const data = await fetchAdminPageRevisions(pageId);
		if (editingId.value !== pageId) return;
		revisions.value = data;
	} catch {
		if (editingId.value !== pageId) return;
		revisionsError.value = t("admin.pages.revisionLoadError");
	} finally {
		if (editingId.value === pageId) revisionsLoading.value = false;
	}
}

async function toggleRevisions() {
	if (revisionsOpen.value) {
		revisionsOpen.value = false;
		closeRevisionDiff();
		return;
	}
	revisionsOpen.value = true;
	revisionMessage.value = null;
	await loadRevisions();
}

async function handleCompareRevision(revId: number) {
	const pageId = editingId.value;
	if (pageId === null) return;
	const seq = ++diffRequestSeq;
	diffOpen.value = true;
	diffRevisionId.value = revId;
	diffLoading.value = true;
	diffError.value = null;
	revisionDiff.value = null;
	try {
		const result = await diffAdminPageRevision(pageId, revId);
		if (seq !== diffRequestSeq) return;
		revisionDiff.value = result;
	} catch (e) {
		if (seq !== diffRequestSeq) return;
		diffError.value = apiErrorMessage(e, t("admin.pages.revisionDiffError"));
	} finally {
		if (seq === diffRequestSeq) diffLoading.value = false;
	}
}

async function handleRestoreRevision(revId: number) {
	const pageId = editingId.value;
	if (pageId === null || restoringId.value !== null) return;
	if (
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(t("admin.pages.revisionRestoreConfirm"))
	) {
		return;
	}
	restoringId.value = revId;
	revisionMessage.value = null;
	try {
		const restored = await restoreAdminPageRevision(pageId, revId);
		if (editingId.value !== pageId) return;
		editingForm.value = {
			title: restored.title,
			slug: restored.slug,
			content: restored.content,
			published: restored.published,
			language: restored.language ?? "zh",
		};
		revisionMessage.value = t("admin.pages.revisionRestored");
		revisionFailed.value = false;
		closeRevisionDiff();
		await refresh();
		await loadRevisions();
		if (restored.published) {
			previewLinksRequestSeq += 1;
			previewLinks.value = [];
			previewLinksLoading.value = false;
			previewLinksError.value = null;
			previewLinksMessage.value = null;
		} else {
			await loadPreviewLinks(pageId);
		}
	} catch (e) {
		if (editingId.value !== pageId) return;
		revisionMessage.value = apiErrorMessage(e, t("admin.pages.revisionRestoreError"));
		revisionFailed.value = true;
	} finally {
		restoringId.value = null;
	}
}

function pageImportGroupLabel(): string {
	if (!pageImportPreview.value?.translation_group) return t("admin.pages.importGroupNone");
	return pageImportPreview.value.joins_existing_translation_group
		? t("admin.pages.importGroupJoin")
		: t("admin.pages.importGroupNew");
}

function choosePageImport() {
	pageImportInput.value?.click();
}

function resetPageImport() {
	pageImportFile.value = null;
	pageImportPreview.value = null;
	pageImportError.value = null;
	if (pageImportInput.value) pageImportInput.value.value = "";
}

async function onPageImportFile(event: Event) {
	const file = (event.target as HTMLInputElement).files?.[0] ?? null;
	pageImportFile.value = file;
	pageImportPreview.value = null;
	pageImportError.value = null;
	pageImportNotice.value = null;
	if (!file) return;
	pageImportBusy.value = true;
	try {
		pageImportPreview.value = await previewAdminPageImport(file);
	} catch (e) {
		pageImportError.value = apiErrorMessage(e, t("admin.pages.importPreviewFailed"));
	} finally {
		pageImportBusy.value = false;
	}
}

async function confirmPageImport() {
	const file = pageImportFile.value;
	if (!file || !pageImportPreview.value || pageImportBusy.value) return;
	pageImportBusy.value = true;
	pageImportError.value = null;
	try {
		await importAdminPage(file);
		resetPageImport();
		pageImportNotice.value = t("admin.pages.imported");
		await refresh();
	} catch (e) {
		pageImportError.value = apiErrorMessage(e, t("admin.pages.importFailed"));
	} finally {
		pageImportBusy.value = false;
	}
}

// Same CJK-safe slug fallback as the series manager and post editor: a
// pure-CJK title can't ASCII-slugify, so it gets a deterministic hash slug
// instead of blocking the save.
function generateSlug(title: string): string {
	let slug = title
		.toLowerCase()
		.replace(/[^a-z0-9\s-]/g, "")
		.replace(/\s+/g, "-")
		.replace(/-+/g, "-")
		.replace(/^-+|-+$/g, "")
		.trim();
	if (!slug || /^\d+$/.test(slug)) {
		let hash = 0;
		for (let i = 0; i < title.length; i += 1) {
			hash = (hash * 31 + title.charCodeAt(i)) & 0x7fffffff;
		}
		slug = `page-${hash.toString(36)}`;
	}
	return slug;
}

async function handleCreate() {
	if (isProcessing.value) return; // single-flight — Enter in the form can fire
	if (!newForm.value.title.trim()) return;
	isProcessing.value = true;
	actionError.value = null;
	try {
		const payload: AdminPageInput = {
			title: newForm.value.title.trim(),
			slug: newForm.value.slug.trim() || generateSlug(newForm.value.title.trim()),
			content: newForm.value.content,
			published: newForm.value.published,
		};
		if (newForm.value.language) payload.language = newForm.value.language;
		await createAdminPage(payload);
		newForm.value = {
			title: "",
			slug: "",
			content: "",
			published: false,
			language: "",
		};
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

async function exportPage(p: AdminPageDetail) {
	if (exportingId.value !== null) return;
	exportError.value = null;
	exportingId.value = p.id;
	try {
		const markdown = await fetchAdminPageMarkdown(p.id);
		const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
		const url = URL.createObjectURL(blob);
		const anchor = document.createElement("a");
		anchor.href = url;
		anchor.download = `${p.slug || `page-${p.id}`}.md`;
		document.body.appendChild(anchor);
		anchor.click();
		anchor.remove();
		URL.revokeObjectURL(url);
	} catch (e) {
		exportError.value = apiErrorMessage(e, t("admin.pages.exportFailed"));
	} finally {
		exportingId.value = null;
	}
}

function startEdit(p: AdminPageDetail) {
	resetRevisionState();
	resetPreviewLinkState();
	editingId.value = p.id;
	editingForm.value = {
		title: p.title,
		slug: p.slug,
		content: p.content,
		published: p.published,
		language: p.language ?? "zh",
	};
	translationError.value = null;
	linkTranslationSlug.value = "";
	if (!p.published) void loadPreviewLinks(p.id);
}

/** Abandon an in-progress edit. A mis-clicked Edit must not trap the operator
 * into committing or deleting — Cancel (and Escape) restores the row. */
function cancelEdit() {
	editingId.value = null;
	translationError.value = null;
	linkTranslationSlug.value = "";
	resetRevisionState();
	resetPreviewLinkState();
}

async function confirmEdit(id: number) {
	if (isProcessing.value) return; // single-flight
	if (!editingForm.value.title.trim()) return;
	isProcessing.value = true;
	actionError.value = null;
	try {
		await updateAdminPage(id, {
			title: editingForm.value.title.trim(),
			slug: editingForm.value.slug.trim() || generateSlug(editingForm.value.title.trim()),
			content: editingForm.value.content,
			published: editingForm.value.published,
			language: editingForm.value.language,
		});
		editingId.value = null;
		resetRevisionState();
		resetPreviewLinkState();
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

/** Flip just the published flag without opening the full editor. */
async function togglePublished(p: { id: number; published: boolean }) {
	if (isProcessing.value) return;
	isProcessing.value = true;
	actionError.value = null;
	try {
		await updateAdminPage(p.id, { published: !p.published });
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

async function handleDelete(id: number) {
	if (isProcessing.value) return; // single-flight
	if (!confirm(t("admin.pages.confirmDelete"))) return;
	isProcessing.value = true;
	actionError.value = null;
	try {
		await deleteAdminPage(id);
		if (editingId.value === id) cancelEdit();
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

async function linkTranslationAction(id: number) {
	const slug = linkTranslationSlug.value.trim();
	if (!id || !slug || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		await linkPageTranslation(id, slug);
		linkTranslationSlug.value = "";
		await refresh();
	} catch (e) {
		translationError.value = apiErrorMessage(e, t("admin.pages.translationLinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function unlinkTranslationAction(id: number) {
	if (!id || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		await unlinkPageTranslation(id);
		await refresh();
	} catch (e) {
		translationError.value = apiErrorMessage(e, t("admin.pages.translationUnlinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function createTranslationAction(id: number) {
	if (!id || translationBusy.value || hasTargetTranslation.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		await createPageTranslationDraft(id, translationTargetLanguage.value);
		await refresh();
	} catch (e) {
		translationError.value = apiErrorMessage(e, t("admin.pages.createTranslationFailed"));
	} finally {
		translationBusy.value = false;
	}
}
</script>

<template>
	<div>
		<div class="mb-8">
			<h1
				class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
			>
				{{ t("admin.pages.title") }}
			</h1>
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
				{{ t("admin.pages.summary", { n: pages?.length || 0 }) }}
			</p>
		</div>

		<!-- Action error feedback -->
		<div
			v-if="actionError"
			role="alert"
			class="mb-6 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
		>
			{{ actionError }}
		</div>
		<p
			v-if="exportError"
			role="alert"
			data-testid="page-export-error"
			class="mb-6 text-sm text-red-600 dark:text-red-400"
		>
			{{ exportError }}
		</p>

		<!-- Page Markdown import -->
		<div
			class="bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800 p-6 mb-6"
		>
			<div class="flex flex-wrap items-center gap-3">
				<input
					ref="pageImportInput"
					data-testid="page-import-input"
					type="file"
					accept=".md,.markdown,text/markdown,text/plain"
					class="sr-only"
					@change="onPageImportFile"
				/>
				<button
					type="button"
					data-testid="page-import-choose"
					:disabled="pageImportBusy"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
					@click="choosePageImport"
				>
					{{ pageImportBusy ? t("admin.pages.importing") : t("admin.pages.import") }}
				</button>
				<span v-if="pageImportFile" class="text-sm text-gray-500 dark:text-gray-400">
					{{ pageImportFile.name }}
				</span>
			</div>
			<p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
				{{ t("admin.pages.importHint") }}
			</p>
			<p
				v-if="pageImportError"
				role="alert"
				data-testid="page-import-error"
				class="mt-3 text-sm text-red-600 dark:text-red-400"
			>
				{{ pageImportError }}
			</p>
			<div
				v-if="pageImportPreview"
				data-testid="page-import-preview"
				class="mt-3 rounded-xl border border-gray-100 dark:border-gray-800 bg-gray-50 dark:bg-gray-950/40 p-4 text-sm"
			>
				<p class="font-medium text-gray-900 dark:text-gray-100">
					{{ t("admin.pages.importPreviewTitle") }}
				</p>
				<dl class="mt-2 grid gap-1 sm:grid-cols-2">
					<div class="flex gap-2">
						<dt class="text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.importTitleLabel") }}
						</dt>
						<dd class="text-gray-900 dark:text-gray-100">{{ pageImportPreview.title }}</dd>
					</div>
					<div class="flex gap-2">
						<dt class="text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.importSlugLabel") }}
						</dt>
						<dd class="text-gray-900 dark:text-gray-100">{{ pageImportPreview.slug }}</dd>
					</div>
					<div class="flex gap-2">
						<dt class="text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.importLanguageLabel") }}
						</dt>
						<dd class="text-gray-900 dark:text-gray-100">
							{{ languageLabel(pageImportPreview.language) }}
						</dd>
					</div>
					<div class="flex gap-2">
						<dt class="text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.importGroupLabel") }}
						</dt>
						<dd class="text-gray-900 dark:text-gray-100">{{ pageImportGroupLabel() }}</dd>
					</div>
				</dl>
				<div class="mt-3 flex flex-wrap items-center gap-2">
					<button
						type="button"
						data-testid="page-import-confirm"
						:disabled="pageImportBusy"
						class="px-4 py-2 rounded-lg text-sm font-medium bg-blue-500 text-white hover:bg-blue-600 disabled:opacity-50 transition-colors"
						@click="confirmPageImport"
					>
						{{ t("admin.pages.importConfirm") }}
					</button>
					<button
						type="button"
						data-testid="page-import-cancel"
						:disabled="pageImportBusy"
						class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50 transition-colors"
						@click="resetPageImport"
					>
						{{ t("admin.pages.cancel") }}
					</button>
				</div>
			</div>
			<p
				v-if="pageImportNotice"
				role="status"
				data-testid="page-import-notice"
				class="mt-3 text-sm text-green-600 dark:text-green-400"
			>
				{{ pageImportNotice }}
			</p>
		</div>

		<!-- Create form -->
		<div
			class="bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800 p-6 mb-6"
		>
			<h2 class="text-lg font-medium text-gray-900 dark:text-gray-100 mb-4">
				{{ t("admin.pages.createTitle") }}
			</h2>
			<form class="space-y-4" @submit.prevent="handleCreate">
				<div class="grid gap-4 sm:grid-cols-3">
					<div>
						<label class="block text-sm text-gray-600 dark:text-gray-300 mb-1" for="page-title">
							{{ t("admin.pages.titleLabel") }}
						</label>
						<input
							id="page-title"
							v-model="newForm.title"
							type="text"
							:placeholder="t('admin.pages.titlePlaceholder')"
							class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label class="block text-sm text-gray-600 dark:text-gray-300 mb-1" for="page-slug">
							{{ t("admin.pages.slugLabel") }}
						</label>
						<input
							id="page-slug"
							v-model="newForm.slug"
							type="text"
							:placeholder="t('admin.pages.slugPlaceholder')"
							class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label class="block text-sm text-gray-600 dark:text-gray-300 mb-1" for="page-language">
							{{ t("admin.pages.languageLabel") }}
						</label>
						<select
							id="page-language"
							v-model="newForm.language"
							name="language"
							class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						>
							<option value="">{{ t("admin.pages.defaultLanguage") }}</option>
							<option value="zh">{{ t("admin.pages.languageZh") }}</option>
							<option value="en">{{ t("admin.pages.languageEn") }}</option>
						</select>
						<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.languageHint") }}
						</p>
					</div>
				</div>
				<div>
					<label class="block text-sm text-gray-600 dark:text-gray-300 mb-1" for="page-content">
						{{ t("admin.pages.contentLabel") }}
					</label>
					<textarea
						id="page-content"
						v-model="newForm.content"
						rows="6"
						:placeholder="t('admin.pages.contentPlaceholder')"
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors font-mono text-sm"
					/>
				</div>
				<label
					class="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-200 cursor-pointer"
				>
					<input id="page-publish" v-model="newForm.published" type="checkbox" class="rounded" />
					{{ t("admin.pages.publishLabel") }}
				</label>
				<button
					type="submit"
					:disabled="!newForm.title.trim() || isProcessing"
					class="px-6 py-3 bg-blue-500 text-white rounded-xl font-medium hover:bg-blue-600 disabled:opacity-50 transition-colors"
				>
					{{ t("admin.pages.create") }}
				</button>
			</form>
		</div>

		<!-- Language filter -->
		<div class="mb-4 flex items-center gap-3">
			<label for="page-language-filter" class="text-sm text-gray-600 dark:text-gray-300">
				{{ t("admin.pages.languageLabel") }}
			</label>
			<select
				id="page-language-filter"
				v-model="languageFilter"
				name="page-language-filter"
				class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
			>
				<option value="">{{ t("admin.pages.allLanguages") }}</option>
				<option value="zh">{{ t("admin.pages.languageZh") }}</option>
				<option value="en">{{ t("admin.pages.languageEn") }}</option>
			</select>
		</div>

		<!-- Pages list -->
		<div v-if="pending" class="text-center py-12">
			<Icon icon="lucide:loader-2" class="w-5 h-5 animate-spin inline-block mr-2" />
			{{ t("admin.pages.loading") }}
		</div>
		<div v-else-if="error" class="text-center py-12 text-gray-500">
			<p role="alert">{{ t("admin.pages.loadFailed") }}</p>
			<!-- A transient fetch failure must not be a dead end (sibling admin lists
           all offer retry): the failed list is hidden, so this button is the
           only way back to the content without a full reload. -->
			<button
				type="button"
				class="mt-4 px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
				@click="() => refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>
		<div v-else-if="!pages?.length" class="text-center py-12 text-gray-500">
			{{ t("admin.pages.empty") }}
		</div>
		<div v-else class="space-y-3">
			<div
				v-for="p in pages"
				:key="p.id"
				class="bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800 p-4"
			>
				<div class="flex items-center justify-between gap-4">
					<div class="min-w-0">
						<div class="flex flex-wrap items-center gap-2">
							<NuxtLink
								v-if="p.published"
								:to="`/pages/${p.slug}`"
								target="_blank"
								rel="noopener"
								class="font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 truncate"
							>
								{{ p.title }}
							</NuxtLink>
							<span v-else class="font-medium text-gray-900 dark:text-gray-100 truncate">{{
								p.title
							}}</span>
							<span
								class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium shrink-0 bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300"
							>
								{{ languageLabel(p.language) }}
							</span>
							<span
								:class="
									p.published
										? 'bg-green-100 dark:bg-green-900/30 text-green-700 dark:text-green-400'
										: 'bg-gray-100 dark:bg-gray-800 text-gray-500 dark:text-gray-400'
								"
								class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium shrink-0"
							>
								{{ p.published ? t("admin.pages.published") : t("admin.pages.draft") }}
							</span>
							<span
								v-if="(p.translations?.length ?? 0) > 0"
								class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium shrink-0 bg-emerald-50 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-300"
							>
								{{ t("admin.pages.translationCount", { n: p.translations?.length ?? 0 }) }}
							</span>
						</div>
						<p class="text-xs text-gray-500 dark:text-gray-400 mt-1">/pages/{{ p.slug }}</p>
					</div>
					<div class="flex items-center gap-2 shrink-0">
						<button
							type="button"
							:disabled="isProcessing"
							class="px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
							@click="togglePublished(p)"
						>
							{{ p.published ? t("admin.pages.unpublish") : t("admin.pages.publish") }}
						</button>
						<button
							type="button"
							class="px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
							@click="editingId === p.id ? cancelEdit() : startEdit(p)"
						>
							{{ editingId === p.id ? t("admin.pages.cancel") : t("admin.pages.edit") }}
						</button>
						<button
							type="button"
							:disabled="exportingId !== null"
							class="px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
							@click="exportPage(p)"
						>
							{{ exportingId === p.id ? t("admin.pages.exporting") : t("admin.pages.export") }}
						</button>
						<button
							type="button"
							:disabled="isProcessing"
							class="px-3 py-1.5 rounded-lg text-sm font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
							@click="handleDelete(p.id)"
						>
							{{ t("admin.pages.delete") }}
						</button>
					</div>
				</div>

				<!-- Inline editor -->
				<div
					v-if="editingId === p.id"
					class="mt-4 space-y-4 border-t border-gray-100 dark:border-gray-800 pt-4"
				>
					<div class="grid gap-4 sm:grid-cols-3">
						<div>
							<label
								class="block text-sm text-gray-600 dark:text-gray-300 mb-1"
								:for="`edit-page-title-${p.id}`"
							>
								{{ t("admin.pages.titleLabel") }}
							</label>
							<input
								:id="`edit-page-title-${p.id}`"
								v-model="editingForm.title"
								type="text"
								class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
							/>
						</div>
						<div>
							<label
								class="block text-sm text-gray-600 dark:text-gray-300 mb-1"
								:for="`edit-page-slug-${p.id}`"
							>
								{{ t("admin.pages.slugLabel") }}
							</label>
							<input
								:id="`edit-page-slug-${p.id}`"
								v-model="editingForm.slug"
								type="text"
								class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
							/>
						</div>
						<div>
							<label
								class="block text-sm text-gray-600 dark:text-gray-300 mb-1"
								:for="`edit-page-language-${p.id}`"
							>
								{{ t("admin.pages.languageLabel") }}
							</label>
							<select
								:id="`edit-page-language-${p.id}`"
								v-model="editingForm.language"
								name="language"
								class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
							>
								<option value="zh">{{ t("admin.pages.languageZh") }}</option>
								<option value="en">{{ t("admin.pages.languageEn") }}</option>
							</select>
						</div>
					</div>
					<div>
						<label
							class="block text-sm text-gray-600 dark:text-gray-300 mb-1"
							:for="`edit-page-content-${p.id}`"
						>
							{{ t("admin.pages.contentLabel") }}
						</label>
						<textarea
							:id="`edit-page-content-${p.id}`"
							v-model="editingForm.content"
							rows="8"
							class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors font-mono text-sm"
						/>
					</div>
					<div class="flex items-center gap-4">
						<label
							class="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-200 cursor-pointer"
						>
							<input
								:id="`edit-page-publish-${p.id}`"
								v-model="editingForm.published"
								type="checkbox"
								class="rounded"
							/>
							{{ t("admin.pages.publishLabel") }}
						</label>
						<button
							type="button"
							class="px-4 py-2 bg-blue-500 text-white rounded-lg text-sm font-medium hover:bg-blue-600 disabled:opacity-50 transition-colors"
							:disabled="!editingForm.title.trim() || isProcessing"
							@click="confirmEdit(p.id)"
						>
							{{ t("admin.pages.save") }}
						</button>
						<button
							type="button"
							class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
							@click="cancelEdit"
						>
							{{ t("admin.pages.cancel") }}
						</button>
					</div>

					<div class="border-t border-gray-100 dark:border-gray-800 pt-4">
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
							{{ t("admin.pages.translationsTitle") }}
						</h3>
						<p class="text-xs text-gray-500 dark:text-gray-400 mt-1">
							{{ t("admin.pages.translationsHint") }}
						</p>
						<p
							v-if="editingTranslations.length === 0"
							class="text-sm text-gray-500 dark:text-gray-400 mt-3"
						>
							{{ t("admin.pages.translationsEmpty") }}
						</p>
						<ul v-else class="space-y-2 mt-3">
							<li
								v-for="translation in editingTranslations"
								:key="translation.id"
								class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
							>
								<div class="flex flex-wrap items-center gap-2 text-sm">
									<span class="font-medium text-gray-900 dark:text-gray-100">
										{{ translation.title }}
									</span>
									<span class="text-xs text-gray-500 dark:text-gray-400">
										/pages/{{ translation.slug }}
									</span>
									<span
										class="text-xs px-2 py-0.5 rounded-full bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
									>
										{{ languageLabel(translation.language) }}
									</span>
									<span class="text-xs text-gray-500 dark:text-gray-400">
										{{ translationStatusLabel(translation.status) }}
									</span>
								</div>
							</li>
						</ul>
						<div class="mt-3 flex flex-wrap items-center gap-2">
							<label :for="`edit-page-translation-slug-${p.id}`" class="sr-only">
								{{ t("admin.pages.translationSlugPlaceholder") }}
							</label>
							<input
								:id="`edit-page-translation-slug-${p.id}`"
								v-model="linkTranslationSlug"
								type="text"
								:placeholder="t('admin.pages.translationSlugPlaceholder')"
								class="flex-1 min-w-48 px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-950 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent"
							/>
							<button
								type="button"
								:disabled="translationBusy || !linkTranslationSlug.trim()"
								class="px-4 py-2 text-sm font-medium rounded-xl border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50"
								@click="linkTranslationAction(p.id)"
							>
								{{ t("admin.pages.linkTranslation") }}
							</button>
						</div>
						<div class="mt-3 flex flex-wrap items-center gap-2">
							<button
								v-if="!hasTargetTranslation"
								type="button"
								:disabled="translationBusy"
								class="px-4 py-2 text-sm font-medium rounded-xl bg-blue-500 text-white hover:bg-blue-600 disabled:opacity-50"
								@click="createTranslationAction(p.id)"
							>
								{{
									t("admin.pages.createTranslation", {
										language: languageLabel(translationTargetLanguage),
									})
								}}
							</button>
							<button
								v-if="p.translation_group_key"
								type="button"
								:disabled="translationBusy"
								class="px-4 py-2 text-sm font-medium rounded-xl border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
								@click="unlinkTranslationAction(p.id)"
							>
								{{ t("admin.pages.translationUnlink") }}
							</button>
						</div>
						<p
							v-if="translationError"
							role="alert"
							class="mt-3 text-sm text-red-600 dark:text-red-400"
						>
							{{ translationError }}
						</p>
					</div>

					<div
						v-if="previewable"
						data-testid="page-preview-links"
						class="border-t border-gray-100 dark:border-gray-800 pt-4"
					>
						<div class="flex flex-wrap items-center justify-between gap-3">
							<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
								{{ t("admin.pages.previewLinksTitle") }}
							</h3>
							<div class="flex flex-wrap items-center gap-2">
								<button
									type="button"
									data-testid="page-preview-create"
									:disabled="previewLinkLoading"
									class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-900/20 disabled:opacity-50 transition-colors"
									@click="copyPreviewLink"
								>
									<Icon
										:icon="previewLinkLoading ? 'lucide:loader-2' : 'lucide:link'"
										class="w-3.5 h-3.5"
										:class="{ 'animate-spin': previewLinkLoading }"
									/>
									{{ t("admin.pages.copyPreviewLink") }}
								</button>
								<button
									v-if="previewLinks.length > 0"
									type="button"
									data-testid="page-preview-revoke-all"
									:disabled="previewLinksBusy"
									class="text-xs text-red-600 dark:text-red-400 hover:underline disabled:opacity-50"
									@click="revokeAllPreviewLinks"
								>
									{{ t("admin.pages.revokeAllPreviewLinks") }}
								</button>
							</div>
						</div>
						<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.previewLinksHint") }}
						</p>
						<p
							v-if="previewLinkMessage"
							data-testid="page-preview-message"
							:role="previewLinkFailed ? 'alert' : 'status'"
							class="mt-2 text-sm"
							:class="
								previewLinkFailed
									? 'text-red-600 dark:text-red-400'
									: 'text-green-600 dark:text-green-400'
							"
						>
							{{ previewLinkMessage }}
						</p>
						<p
							v-if="previewLinksError"
							role="alert"
							class="mt-2 text-sm text-red-600 dark:text-red-400"
						>
							{{ previewLinksError }}
						</p>
						<p v-if="previewLinksLoading" class="mt-2 text-sm text-gray-500 dark:text-gray-400">
							{{ t("admin.pages.previewLinksLoading") }}
						</p>
						<template v-else>
							<p
								v-if="previewLinks.length === 0"
								class="mt-2 text-sm text-gray-500 dark:text-gray-400"
							>
								{{ t("admin.pages.previewLinksEmpty") }}
							</p>
							<ul v-else class="mt-2 space-y-2">
								<li
									v-for="link in previewLinks"
									:key="link.id"
									data-testid="page-preview-link-row"
									class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
								>
									<div class="text-xs text-gray-600 dark:text-gray-400">
										<span>{{
											t("admin.pages.previewLinkCreatedAt", {
												time: formatRevisionTime(link.created_at),
											})
										}}</span>
										<span class="mx-1">·</span>
										<span>{{
											t("admin.pages.previewLinkExpiresAt", {
												time: formatRevisionTime(link.expires_at),
											})
										}}</span>
									</div>
									<button
										type="button"
										data-testid="page-preview-revoke"
										:disabled="previewLinksBusy"
										class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
										@click="revokePreviewLink(link.id)"
									>
										{{ t("admin.pages.revokePreviewLink") }}
									</button>
								</li>
							</ul>
							<p
								v-if="previewLinksMessage"
								data-testid="page-preview-list-message"
								role="status"
								class="mt-2 text-xs text-green-600 dark:text-green-400"
							>
								{{ previewLinksMessage }}
							</p>
						</template>
					</div>

					<div class="border-t border-gray-100 dark:border-gray-800 pt-4">
						<button
							type="button"
							data-testid="page-revision-toggle"
							class="w-full flex items-center justify-between text-sm font-semibold text-gray-900 dark:text-gray-100"
							@click="toggleRevisions"
						>
							<span class="flex items-center gap-2">
								<Icon icon="lucide:history" class="w-4 h-4 text-amber-500" />
								{{ t("admin.pages.revisionHistory") }}
							</span>
							<Icon
								:icon="revisionsOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'"
								class="w-4 h-4 text-gray-400"
							/>
						</button>
						<div v-if="revisionsOpen" class="mt-3 space-y-3">
							<div
								v-if="revisionMessage"
								data-testid="page-revision-message"
								:role="revisionFailed ? 'alert' : 'status'"
								:class="
									revisionFailed
										? 'text-sm text-red-600 dark:text-red-400'
										: 'text-sm text-green-600 dark:text-green-400'
								"
							>
								{{ revisionMessage }}
							</div>
							<div
								v-if="revisionsError"
								role="alert"
								class="text-sm text-red-600 dark:text-red-400"
							>
								{{ revisionsError }}
							</div>
							<div v-if="revisionsLoading" class="flex items-center gap-2 text-sm text-gray-500">
								<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
								{{ t("admin.pages.revisionLoading") }}
							</div>
							<ul v-else-if="revisions.length > 0" class="space-y-2">
								<li
									v-for="rev in revisions"
									:key="rev.id"
									data-testid="page-revision-row"
									class="flex items-center justify-between gap-3 px-3 py-2 rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800"
								>
									<div class="min-w-0">
										<p class="text-sm font-medium text-gray-800 dark:text-gray-200 truncate">
											{{ rev.title }}
										</p>
										<p class="text-xs text-gray-500 dark:text-gray-400">
											{{ formatRevisionTime(rev.created_at) }}
										</p>
									</div>
									<div class="flex shrink-0 items-center gap-1">
										<button
											type="button"
											data-testid="page-revision-compare"
											:disabled="diffLoading && diffRevisionId === rev.id"
											class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/20 transition-colors disabled:opacity-50"
											@click="handleCompareRevision(rev.id)"
										>
											<Icon icon="lucide:git-compare" class="w-3.5 h-3.5" />
											{{ t("admin.pages.revisionCompare") }}
										</button>
										<button
											type="button"
											data-testid="page-revision-restore"
											:disabled="restoringId !== null"
											class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-amber-600 hover:bg-amber-50 dark:hover:bg-amber-900/20 disabled:opacity-50 transition-colors"
											@click="handleRestoreRevision(rev.id)"
										>
											<Icon
												:icon="restoringId === rev.id ? 'lucide:loader-2' : 'lucide:rotate-ccw'"
												class="w-3.5 h-3.5"
												:class="{ 'animate-spin': restoringId === rev.id }"
											/>
											{{ t("admin.pages.revisionRestore") }}
										</button>
									</div>
								</li>
							</ul>
							<p v-else class="text-sm text-gray-500 dark:text-gray-400">
								{{ t("admin.pages.revisionEmpty") }}
							</p>

							<div
								v-if="diffOpen"
								data-testid="page-revision-diff"
								class="overflow-hidden rounded-xl border border-blue-100 bg-white dark:border-blue-900/40 dark:bg-gray-900"
							>
								<div
									class="flex items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-800"
								>
									<div class="min-w-0">
										<p class="text-sm font-semibold text-gray-700 dark:text-gray-200">
											{{ t("admin.pages.revisionDiffTitle") }}
										</p>
										<div
											v-if="revisionDiff"
											data-testid="page-revision-diff-summary"
											class="mt-0.5 flex items-center gap-3 text-xs font-medium"
										>
											<span class="text-green-600 dark:text-green-400">
												{{
													t("admin.pages.revisionDiffAdded", {
														n: revisionDiff.added,
													})
												}}
											</span>
											<span class="text-red-600 dark:text-red-400">
												{{
													t("admin.pages.revisionDiffRemoved", {
														n: revisionDiff.removed,
													})
												}}
											</span>
										</div>
									</div>
									<button
										type="button"
										data-testid="page-revision-diff-close"
										class="shrink-0 inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 transition-colors"
										@click="closeRevisionDiff"
									>
										<Icon icon="lucide:x" class="w-3.5 h-3.5" />
										{{ t("common.action.close") }}
									</button>
								</div>
								<div
									v-if="diffLoading"
									data-testid="page-revision-diff-loading"
									class="flex items-center gap-2 px-4 py-3 text-sm text-gray-500"
								>
									<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
									{{ t("admin.pages.revisionDiffLoading") }}
								</div>
								<div
									v-else-if="diffError"
									data-testid="page-revision-diff-error"
									role="alert"
									class="px-4 py-3 text-sm text-red-600 dark:text-red-400"
								>
									{{ diffError }}
								</div>
								<template v-else-if="revisionDiff">
									<p
										v-if="revisionDiff.truncated"
										data-testid="page-revision-diff-truncated"
										class="border-b border-amber-100 bg-amber-50 px-4 py-2 text-xs text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
									>
										{{ t("admin.pages.revisionDiffTruncated") }}
									</p>
									<p
										v-if="revisionDiff.lines.length === 0"
										data-testid="page-revision-diff-empty"
										class="px-4 py-3 text-sm text-gray-500 dark:text-gray-400"
									>
										{{ t("admin.pages.revisionDiffEmpty") }}
									</p>
									<div v-else class="overflow-x-auto font-mono text-xs leading-5">
										<div
											v-for="(line, index) in revisionDiff.lines"
											:key="index"
											data-testid="page-revision-diff-line"
											:data-kind="line.kind"
											class="flex"
											:class="
												line.kind === 'add'
													? 'bg-green-50 text-green-900 dark:bg-green-900/20 dark:text-green-200'
													: line.kind === 'remove'
														? 'bg-red-50 text-red-900 dark:bg-red-900/20 dark:text-red-200'
														: 'text-gray-600 dark:text-gray-300'
											"
										>
											<span
												class="w-9 shrink-0 select-none pr-2 text-right text-gray-400 dark:text-gray-500"
											>
												{{ line.old_line ?? "" }}
											</span>
											<span
												class="w-9 shrink-0 select-none pr-2 text-right text-gray-400 dark:text-gray-500"
											>
												{{ line.new_line ?? "" }}
											</span>
											<span
												class="w-4 shrink-0 select-none text-center text-gray-400 dark:text-gray-500"
											>
												{{ line.kind === "add" ? "+" : line.kind === "remove" ? "-" : " " }}
											</span>
											<span class="min-w-0 whitespace-pre-wrap break-words px-1">{{
												line.text || " "
											}}</span>
										</div>
									</div>
								</template>
							</div>
						</div>
					</div>
				</div>
			</div>
		</div>
	</div>
</template>
