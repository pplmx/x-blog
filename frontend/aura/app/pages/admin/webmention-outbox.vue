<script setup lang="ts">
import type {
	WebmentionCandidateItem,
	WebmentionOutboxFilters,
	WebmentionOutboxListResponse,
	WebmentionOutboxStatus,
} from "~~/api/admin/webmentionOutbox";
import {
	deleteAdminWebmention,
	getAdminWebmentionCandidates,
	getAdminWebmentionOutbox,
	resendAdminWebmentions,
	retryFailedAdminWebmentions,
	sendAdminWebmention,
	sendAdminWebmentionDeleteNotices,
} from "~~/api/admin/webmentionOutbox";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";
import { experimentEnabled } from "~~/utils/experiments";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
useHead({ title: computed(() => t("admin.webmentionOutbox.seoTitle")) });

const runtime = useRuntimeConfig();
const enabled = experimentEnabled(
	(runtime.public as Record<string, unknown>).webmentionOutboxEnabled,
);

type StatusFilter = WebmentionOutboxStatus | "all";
const PAGE_SIZE = 20;
const statusFilter = ref<StatusFilter>("all");
const postFilterInput = ref("");
const currentPage = ref(1);
const data = ref<WebmentionOutboxListResponse | null>(null);
const loading = ref(true);
const error = ref<string | null>(null);
const actionError = ref<string | null>(null);
const actionNotice = ref<string | null>(null);
const sending = ref(false);
const busyId = ref<number | null>(null);
const postIdInput = ref("");
const targetInput = ref("");
const confirmed = ref(false);
const resendPostIdInput = ref("");
const resendConfirmed = ref(false);
const resending = ref(false);
const retryFailedPostIdInput = ref("");
const retryFailedConfirmed = ref(false);
const retryFailedSending = ref(false);
const deleteNoticesPostIdInput = ref("");
const deleteNoticesConfirmed = ref(false);
const deleteNoticesSending = ref(false);
const removingId = ref<number | null>(null);
const candidates = ref<WebmentionCandidateItem[]>([]);
const candidatesLoading = ref(false);
const candidatesError = ref<string | null>(null);
const candidatesPostId = ref<number | null>(null);
const candidatesPostSlug = ref("");
let candidateSeq = 0;
let loadSeq = 0;

const items = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.total ?? 0);
const totalPages = computed(() => data.value?.total_pages ?? 0);

async function loadHistory(page = currentPage.value) {
	if (!enabled) {
		loading.value = false;
		return;
	}
	const seq = ++loadSeq;
	loading.value = true;
	try {
		const postId = parsePostFilter();
		const filters: WebmentionOutboxFilters = {
			status: statusFilter.value,
			page,
			limit: PAGE_SIZE,
		};
		if (postId !== undefined) filters.post_id = postId;
		const result = await getAdminWebmentionOutbox(filters);
		if (seq !== loadSeq) return;
		if (result.total_pages > 0 && page > result.total_pages) {
			currentPage.value = result.total_pages;
			await loadHistory(result.total_pages);
			return;
		}
		data.value = result;
		error.value = null;
	} catch (err) {
		if (seq !== loadSeq) return;
		error.value = apiErrorMessage(err, t("admin.webmentionOutbox.loadFailed"));
	} finally {
		if (seq === loadSeq) loading.value = false;
	}
}

onMounted(() => {
	if (!enabled) {
		loading.value = false;
		return;
	}
	void loadHistory(1);
});

function parsePostFilter(): number | undefined {
	const value = Number(postFilterInput.value);
	return Number.isInteger(value) && value > 0 ? value : undefined;
}

async function applyPostFilter() {
	const postId = parsePostFilter();
	postFilterInput.value = postId === undefined ? "" : String(postId);
	currentPage.value = 1;
	await loadHistory(1);
}

async function applyStatus(status: StatusFilter) {
	if (statusFilter.value === status) return;
	statusFilter.value = status;
	currentPage.value = 1;
	await loadHistory(1);
}

function goToPage(page: number) {
	if (loading.value || page < 1 || page > totalPages.value) return;
	currentPage.value = page;
	void loadHistory(page);
}

function parseTarget(): string | null {
	const value = targetInput.value.trim();
	try {
		const parsed = new URL(value);
		if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) return null;
		return value;
	} catch {
		return null;
	}
}

function reportDelivery(row: {
	status: string;
	response_status?: number | null;
	last_error?: string | null;
}) {
	if (row.status === "sent") {
		actionError.value = null;
		actionNotice.value = t("admin.webmentionOutbox.sent", {
			status: row.response_status ?? 200,
		});
		return true;
	}
	actionError.value = t("admin.webmentionOutbox.deliveryFailed", {
		error: row.last_error || "unknown",
	});
	return false;
}

async function submitSend() {
	if (!enabled || sending.value) return;
	actionError.value = null;
	actionNotice.value = null;
	const postId = Number(postIdInput.value);
	if (!Number.isInteger(postId) || postId <= 0) {
		actionError.value = t("admin.webmentionOutbox.invalidPostId");
		return;
	}
	const targetUrl = parseTarget();
	if (!targetUrl) {
		actionError.value = t("admin.webmentionOutbox.invalidTarget");
		return;
	}
	if (!confirmed.value) {
		actionError.value = t("admin.webmentionOutbox.confirmRequired");
		return;
	}
	sending.value = true;
	try {
		const row = await sendAdminWebmention(postId, targetUrl);
		if (reportDelivery(row)) {
			postIdInput.value = "";
			targetInput.value = "";
		}
		confirmed.value = false;
		statusFilter.value = "all";
		currentPage.value = 1;
		await loadHistory(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		sending.value = false;
	}
}

async function loadCandidates() {
	if (!enabled || candidatesLoading.value) return;
	actionError.value = null;
	const postId = Number(postIdInput.value);
	if (!Number.isInteger(postId) || postId <= 0) {
		actionError.value = t("admin.webmentionOutbox.invalidPostId");
		return;
	}
	const seq = ++candidateSeq;
	candidatesLoading.value = true;
	candidatesError.value = null;
	candidates.value = [];
	candidatesPostId.value = null;
	candidatesPostSlug.value = "";
	try {
		const result = await getAdminWebmentionCandidates(postId);
		if (seq !== candidateSeq) return;
		candidates.value = result.items;
		candidatesPostId.value = result.post_id;
		candidatesPostSlug.value = result.post_slug;
	} catch (err) {
		if (seq !== candidateSeq) return;
		candidatesError.value = apiErrorMessage(err, t("admin.webmentionOutbox.candidatesFailed"));
	} finally {
		if (seq === candidateSeq) candidatesLoading.value = false;
	}
}

function chooseCandidate(target: string) {
	targetInput.value = target;
}

watch(postIdInput, () => {
	const current = Number(postIdInput.value);
	if (
		(candidatesPostId.value !== null && current !== candidatesPostId.value) ||
		!Number.isInteger(current) ||
		current <= 0
	) {
		candidateSeq += 1;
		candidates.value = [];
		candidatesError.value = null;
		candidatesPostId.value = null;
		candidatesPostSlug.value = "";
		candidatesLoading.value = false;
	}
});

async function submitResend() {
	if (!enabled || resending.value) return;
	actionError.value = null;
	actionNotice.value = null;
	const postId = Number(resendPostIdInput.value);
	if (!Number.isInteger(postId) || postId <= 0) {
		actionError.value = t("admin.webmentionOutbox.invalidPostId");
		return;
	}
	if (!resendConfirmed.value) {
		actionError.value = t("admin.webmentionOutbox.resendConfirmRequired");
		return;
	}
	resending.value = true;
	try {
		const result = await resendAdminWebmentions(postId);
		actionNotice.value =
			result.attempted === 0
				? t("admin.webmentionOutbox.resendEmpty")
				: t("admin.webmentionOutbox.resent", {
						sent: result.sent,
						failed: result.failed,
					});
		resendPostIdInput.value = "";
		resendConfirmed.value = false;
		statusFilter.value = "all";
		currentPage.value = 1;
		await loadHistory(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		resending.value = false;
	}
}

async function submitDeleteNotices() {
	if (!enabled || deleteNoticesSending.value) return;
	actionError.value = null;
	actionNotice.value = null;
	const postId = Number(deleteNoticesPostIdInput.value);
	if (!Number.isInteger(postId) || postId <= 0) {
		actionError.value = t("admin.webmentionOutbox.invalidPostId");
		return;
	}
	if (!deleteNoticesConfirmed.value) {
		actionError.value = t("admin.webmentionOutbox.deleteNoticesConfirmRequired");
		return;
	}
	deleteNoticesSending.value = true;
	try {
		const result = await sendAdminWebmentionDeleteNotices(postId);
		actionNotice.value =
			result.attempted === 0
				? t("admin.webmentionOutbox.deleteNoticesEmpty")
				: t("admin.webmentionOutbox.deleteNoticesSent", {
						sent: result.sent,
						failed: result.failed,
					});
		deleteNoticesPostIdInput.value = "";
		deleteNoticesConfirmed.value = false;
		statusFilter.value = "all";
		currentPage.value = 1;
		await loadHistory(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		deleteNoticesSending.value = false;
	}
}

async function submitRetryFailed() {
	if (!enabled || retryFailedSending.value) return;
	actionError.value = null;
	actionNotice.value = null;
	const postId = Number(retryFailedPostIdInput.value);
	if (!Number.isInteger(postId) || postId <= 0) {
		actionError.value = t("admin.webmentionOutbox.invalidPostId");
		return;
	}
	if (!retryFailedConfirmed.value) {
		actionError.value = t("admin.webmentionOutbox.retryFailedConfirmRequired");
		return;
	}
	retryFailedSending.value = true;
	try {
		const result = await retryFailedAdminWebmentions(postId);
		actionNotice.value =
			result.attempted === 0
				? t("admin.webmentionOutbox.retryFailedEmpty")
				: t("admin.webmentionOutbox.retryFailedDone", {
						sent: result.sent,
						failed: result.failed,
					});
		retryFailedPostIdInput.value = "";
		retryFailedConfirmed.value = false;
		statusFilter.value = "all";
		currentPage.value = 1;
		await loadHistory(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		retryFailedSending.value = false;
	}
}

async function removeRow(row: { id: number; target_url: string }) {
	if (removingId.value !== null || busyId.value !== null) return;
	if (!confirm(t("admin.webmentionOutbox.removeConfirm", { target: row.target_url }))) return;
	removingId.value = row.id;
	actionError.value = null;
	actionNotice.value = null;
	try {
		await deleteAdminWebmention(row.id);
		actionNotice.value = t("admin.webmentionOutbox.removed");
		await loadHistory(currentPage.value);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		removingId.value = null;
	}
}

async function retrySend(row: { id: number; post_id: number; target_url: string }) {
	if (busyId.value !== null) return;
	busyId.value = row.id;
	actionError.value = null;
	actionNotice.value = null;
	try {
		const updated = await sendAdminWebmention(row.post_id, row.target_url);
		reportDelivery(updated);
		statusFilter.value = "all";
		currentPage.value = 1;
		await loadHistory(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentionOutbox.operationFailed"));
	} finally {
		busyId.value = null;
	}
}

function formatTimestamp(value: string | null | undefined): string {
	const parsed = parseApiDate(value ?? null);
	if (!parsed) return "—";
	return parsed.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
	});
}

function statusLabel(status: string): string {
	return t(`admin.webmentionOutbox.status.${status}`);
}
</script>

<template>
	<div>
		<header class="mb-6">
			<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
				{{ t("admin.webmentionOutbox.title") }}
			</h1>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.webmentionOutbox.subtitle") }}
			</p>
		</header>

		<div
			v-if="!enabled"
			role="status"
			class="rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 p-5 text-sm text-amber-800 dark:text-amber-200"
		>
			{{ t("admin.webmentionOutbox.disabled") }}
		</div>

		<template v-else>
			<form
				class="mb-5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				@submit.prevent="submitSend"
			>
				<h2 class="text-base font-semibold text-gray-900 dark:text-white">
					{{ t("admin.webmentionOutbox.formTitle") }}
				</h2>
				<div class="mt-3 grid gap-3 sm:grid-cols-[10rem_1fr]">
					<label class="block text-sm text-gray-700 dark:text-gray-200">
						<span class="mb-1 block">{{ t("admin.webmentionOutbox.postIdLabel") }}</span>
						<input
							v-model="postIdInput"
							data-testid="outbox-post-id"
							type="number"
							min="1"
							step="1"
							:placeholder="t('admin.webmentionOutbox.postIdPlaceholder')"
							class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900"
						/>
					</label>
					<label class="block text-sm text-gray-700 dark:text-gray-200">
						<span class="mb-1 block">{{ t("admin.webmentionOutbox.targetLabel") }}</span>
						<input
							v-model="targetInput"
							data-testid="outbox-target"
							type="url"
							:placeholder="t('admin.webmentionOutbox.targetPlaceholder')"
							class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900"
						/>
					</label>
				</div>
				<div class="mt-3">
					<button
						type="button"
						data-testid="candidates-load"
						:disabled="candidatesLoading"
						class="rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-40 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800 transition-colors"
						@click="loadCandidates"
					>
						{{
							candidatesLoading
								? t("admin.webmentionOutbox.candidatesScanning")
								: t("admin.webmentionOutbox.candidatesScan")
						}}
					</button>
					<p
						v-if="candidatesError"
						data-testid="candidates-error"
						class="mt-2 text-xs text-red-600 dark:text-red-400"
						role="alert"
					>
						{{ candidatesError }}
					</p>
					<div v-else-if="candidates.length" class="mt-2">
						<p class="text-xs text-gray-500 dark:text-gray-400">
							{{
								t("admin.webmentionOutbox.candidatesFound", {
									slug: candidatesPostSlug,
									count: candidates.length,
								})
							}}
						</p>
						<ul class="mt-2 space-y-1">
							<li v-for="item in candidates" :key="item.target_url">
								<button
									type="button"
									data-testid="candidate-target"
									:data-target="item.target_url"
									class="flex w-full items-center justify-between gap-2 rounded-lg border border-gray-200 px-3 py-1.5 text-left text-xs text-gray-700 hover:border-blue-300 hover:bg-blue-50 dark:border-gray-700 dark:text-gray-200 dark:hover:border-blue-800 dark:hover:bg-blue-950/30"
									@click="chooseCandidate(item.target_url)"
								>
									<span class="truncate font-mono">{{ item.target_url }}</span>
									<span
										v-if="item.outbox_status"
										class="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] text-gray-600 dark:bg-gray-700 dark:text-gray-300"
									>
										{{ statusLabel(item.outbox_status) }} · {{ item.attempts }}
									</span>
								</button>
							</li>
						</ul>
					</div>
					<p
						v-else-if="candidatesPostId !== null"
						data-testid="candidates-empty"
						class="mt-2 text-xs text-gray-500 dark:text-gray-400"
					>
						{{ t("admin.webmentionOutbox.candidatesEmpty") }}
					</p>
				</div>
				<label class="mt-3 flex items-start gap-2 text-xs text-gray-600 dark:text-gray-300">
					<input v-model="confirmed" type="checkbox" class="mt-0.5" />
					<span>{{ t("admin.webmentionOutbox.confirmLabel") }}</span>
				</label>
				<button
					type="submit"
					:disabled="sending || !confirmed"
					class="mt-3 px-4 py-2 rounded-lg text-sm font-medium bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-40 transition-colors"
				>
					{{ sending ? t("admin.webmentionOutbox.sending") : t("admin.webmentionOutbox.send") }}
				</button>
			</form>

			<form
				data-testid="delete-notices-form"
				class="mb-5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				@submit.prevent="submitDeleteNotices"
			>
				<h2 class="text-base font-semibold text-gray-900 dark:text-white">
					{{ t("admin.webmentionOutbox.deleteNoticesTitle") }}
				</h2>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentionOutbox.deleteNoticesHint") }}
				</p>
				<div class="mt-3 grid gap-3 sm:grid-cols-[10rem_1fr]">
					<label class="block text-sm text-gray-700 dark:text-gray-200">
						<span class="mb-1 block">{{ t("admin.webmentionOutbox.postIdLabel") }}</span>
						<input
							v-model="deleteNoticesPostIdInput"
							data-testid="delete-notices-post-id"
							type="number"
							min="1"
							step="1"
							:placeholder="t('admin.webmentionOutbox.postIdPlaceholder')"
							class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900"
						/>
					</label>
				</div>
				<label class="mt-3 flex items-start gap-2 text-xs text-gray-600 dark:text-gray-300">
					<input
						v-model="deleteNoticesConfirmed"
						data-testid="delete-notices-confirm"
						type="checkbox"
						class="mt-0.5"
					/>
					<span>{{ t("admin.webmentionOutbox.deleteNoticesConfirmLabel") }}</span>
				</label>
				<button
					type="submit"
					data-testid="delete-notices-submit"
					:disabled="deleteNoticesSending || !deleteNoticesConfirmed"
					class="mt-3 px-4 py-2 rounded-lg text-sm font-medium bg-amber-600 text-white hover:bg-amber-700 disabled:opacity-40 transition-colors"
				>
					{{
						deleteNoticesSending
							? t("admin.webmentionOutbox.deleteNoticesSending")
							: t("admin.webmentionOutbox.deleteNoticesSend")
					}}
				</button>
			</form>

			<form
				data-testid="resend-form"
				class="mb-5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				@submit.prevent="submitResend"
			>
				<h2 class="text-base font-semibold text-gray-900 dark:text-white">
					{{ t("admin.webmentionOutbox.resendTitle") }}
				</h2>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentionOutbox.resendHint") }}
				</p>
				<div class="mt-3 grid gap-3 sm:grid-cols-[10rem_1fr]">
					<label class="block text-sm text-gray-700 dark:text-gray-200">
						<span class="mb-1 block">{{ t("admin.webmentionOutbox.postIdLabel") }}</span>
						<input
							v-model="resendPostIdInput"
							data-testid="resend-post-id"
							type="number"
							min="1"
							step="1"
							:placeholder="t('admin.webmentionOutbox.postIdPlaceholder')"
							class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900"
						/>
					</label>
				</div>
				<label class="mt-3 flex items-start gap-2 text-xs text-gray-600 dark:text-gray-300">
					<input
						v-model="resendConfirmed"
						data-testid="resend-confirm"
						type="checkbox"
						class="mt-0.5"
					/>
					<span>{{ t("admin.webmentionOutbox.resendConfirmLabel") }}</span>
				</label>
				<button
					type="submit"
					data-testid="resend-submit"
					:disabled="resending || !resendConfirmed"
					class="mt-3 px-4 py-2 rounded-lg text-sm font-medium bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-40 transition-colors"
				>
					{{
						resending ? t("admin.webmentionOutbox.resending") : t("admin.webmentionOutbox.resend")
					}}
				</button>
			</form>

			<form
				data-testid="retry-failed-form"
				class="mb-5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				@submit.prevent="submitRetryFailed"
			>
				<h2 class="text-base font-semibold text-gray-900 dark:text-white">
					{{ t("admin.webmentionOutbox.retryFailedTitle") }}
				</h2>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentionOutbox.retryFailedHint") }}
				</p>
				<div class="mt-3 grid gap-3 sm:grid-cols-[10rem_1fr]">
					<label class="block text-sm text-gray-700 dark:text-gray-200">
						<span class="mb-1 block">{{ t("admin.webmentionOutbox.postIdLabel") }}</span>
						<input
							v-model="retryFailedPostIdInput"
							data-testid="retry-failed-post-id"
							type="number"
							min="1"
							step="1"
							:placeholder="t('admin.webmentionOutbox.postIdPlaceholder')"
							class="w-full px-3 py-2 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900"
						/>
					</label>
				</div>
				<label class="mt-3 flex items-start gap-2 text-xs text-gray-600 dark:text-gray-300">
					<input
						v-model="retryFailedConfirmed"
						data-testid="retry-failed-confirm"
						type="checkbox"
						class="mt-0.5"
					/>
					<span>{{ t("admin.webmentionOutbox.retryFailedConfirmLabel") }}</span>
				</label>
				<button
					type="submit"
					data-testid="retry-failed-submit"
					:disabled="retryFailedSending || !retryFailedConfirmed"
					class="mt-3 px-4 py-2 rounded-lg text-sm font-medium bg-indigo-600 text-white hover:bg-indigo-700 disabled:opacity-40 transition-colors"
				>
					{{
						retryFailedSending
							? t("admin.webmentionOutbox.retryFailedSending")
							: t("admin.webmentionOutbox.retryFailed")
					}}
				</button>
			</form>

			<p
				v-if="actionNotice"
				role="status"
				class="mb-4 rounded-lg bg-green-50 dark:bg-green-950/30 px-4 py-2 text-sm text-green-700 dark:text-green-300"
			>
				{{ actionNotice }}
			</p>
			<p
				v-if="actionError"
				role="alert"
				class="mb-4 rounded-lg bg-red-50 dark:bg-red-950/30 px-4 py-2 text-sm text-red-700 dark:text-red-300"
			>
				{{ actionError }}
			</p>

			<div
				class="mb-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
			>
				<div class="flex flex-wrap items-center gap-2">
					<label class="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-300">
						<span class="sr-only">{{ t("admin.webmentionOutbox.filterPostLabel") }}</span>
						<input
							v-model="postFilterInput"
							data-testid="outbox-filter-post"
							type="number"
							min="1"
							step="1"
							:aria-label="t('admin.webmentionOutbox.filterPostLabel')"
							:placeholder="t('admin.webmentionOutbox.filterPostPlaceholder')"
							class="w-32 rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-sm dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100"
							@change="applyPostFilter"
							@keydown.enter.prevent="applyPostFilter"
						/>
					</label>
					<button
						v-for="status in ['all', 'sent', 'failed'] as const"
						:key="status"
						type="button"
						class="px-3 py-1.5 text-sm rounded-lg border transition-colors"
						:class="
							statusFilter === status
								? 'border-blue-500 bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-200 font-medium'
								: 'border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700'
						"
						:aria-pressed="statusFilter === status"
						@click="applyStatus(status)"
					>
						{{ t(`admin.webmentionOutbox.filters.${status}`) }}
					</button>
					<button
						type="button"
						class="ml-auto px-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700 disabled:opacity-40"
						:disabled="loading"
						@click="loadHistory(currentPage)"
					>
						{{ t("admin.webmentionOutbox.refresh") }}
					</button>
				</div>
				<p v-if="total > 0" class="mt-3 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentionOutbox.total", { count: total }) }}
				</p>
			</div>

			<div
				v-if="loading"
				role="status"
				class="py-16 text-center text-sm text-gray-500 dark:text-gray-400"
			>
				{{ t("admin.webmentionOutbox.loading") }}
			</div>
			<div v-else-if="error" role="alert" class="py-16 text-center">
				<p class="mb-4 text-sm text-red-600 dark:text-red-400">{{ error }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800"
					@click="loadHistory(currentPage)"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>
			<div
				v-else-if="items.length === 0"
				class="py-16 text-center rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-sm text-gray-500 dark:text-gray-400"
			>
				{{ t("admin.webmentionOutbox.empty") }}
			</div>
			<div
				v-else
				class="overflow-x-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800"
			>
				<table class="w-full text-sm">
					<thead>
						<tr
							class="text-left text-xs uppercase tracking-wide text-gray-500 dark:text-gray-400 border-b border-gray-200 dark:border-gray-700"
						>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.updated") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.post") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.target") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.status") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.attempts") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentionOutbox.columns.actions") }}</th>
						</tr>
					</thead>
					<tbody>
						<tr
							v-for="row in items"
							:key="row.id"
							class="border-b border-gray-100 dark:border-gray-700/60 last:border-0 align-top"
						>
							<td class="px-4 py-3 whitespace-nowrap text-gray-500 dark:text-gray-400">
								{{ formatTimestamp(row.last_attempt_at) }}
							</td>
							<td class="px-4 py-3">
								<NuxtLink
									:to="`/admin/posts/${row.post_id}`"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{
										row.post_title ||
										row.post_slug ||
										t("admin.webmentionOutbox.postFallback", { id: row.post_id })
									}}
								</NuxtLink>
							</td>
							<td class="px-4 py-3 max-w-xs">
								<a
									:href="row.target_url"
									target="_blank"
									rel="noopener noreferrer nofollow"
									class="block text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 break-words"
								>
									{{ row.target_url }}
								</a>
								<span
									v-if="row.endpoint_url"
									class="mt-1 block text-xs text-gray-500 dark:text-gray-400 break-all"
								>
									{{ t("admin.webmentionOutbox.columns.endpoint") }}: {{ row.endpoint_url }}
								</span>
							</td>
							<td class="px-4 py-3">
								<span
									class="inline-flex rounded-full px-2 py-0.5 text-xs font-medium"
									:class="
										row.status === 'sent'
											? 'bg-green-100 text-green-700 dark:bg-green-950/40 dark:text-green-300'
											: 'bg-red-100 text-red-700 dark:bg-red-950/40 dark:text-red-300'
									"
								>
									{{ statusLabel(row.status) }}
								</span>
								<p v-if="row.response_status" class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("admin.webmentionOutbox.responseStatus", { status: row.response_status }) }}
								</p>
								<p
									v-if="row.last_error"
									class="mt-1 text-xs text-red-600 dark:text-red-400 break-words"
								>
									{{ row.last_error }}
								</p>
							</td>
							<td class="px-4 py-3 whitespace-nowrap text-gray-600 dark:text-gray-300">
								{{ row.attempts }}
							</td>
							<td class="px-4 py-3">
								<button
									v-if="row.status === 'failed'"
									type="button"
									class="px-2.5 py-1 text-xs font-medium rounded-lg border border-blue-300 dark:border-blue-700 text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-950/30 disabled:opacity-40"
									:disabled="busyId !== null || removingId !== null"
									@click="retrySend(row)"
								>
									{{
										busyId === row.id
											? t("admin.webmentionOutbox.sending")
											: t("admin.webmentionOutbox.retry")
									}}
								</button>
								<button
									type="button"
									data-testid="outbox-remove"
									class="ml-1 px-2.5 py-1 text-xs font-medium rounded-lg border border-red-200 dark:border-red-900/60 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 disabled:opacity-40"
									:disabled="removingId !== null || busyId !== null"
									@click="removeRow(row)"
								>
									{{
										removingId === row.id
											? t("admin.webmentionOutbox.removing")
											: t("admin.webmentionOutbox.remove")
									}}
								</button>
							</td>
						</tr>
					</tbody>
				</table>
			</div>

			<div v-if="totalPages > 1" class="mt-4 flex items-center justify-end gap-2">
				<button
					type="button"
					:disabled="loading || currentPage <= 1"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40"
					@click="goToPage(currentPage - 1)"
				>
					{{ t("admin.webmentionOutbox.prevPage") }}
				</button>
				<span class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentionOutbox.pageOf", { page: currentPage, total: totalPages }) }}
				</span>
				<button
					type="button"
					:disabled="loading || currentPage >= totalPages"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40"
					@click="goToPage(currentPage + 1)"
				>
					{{ t("admin.webmentionOutbox.nextPage") }}
				</button>
			</div>
		</template>
	</div>
</template>
