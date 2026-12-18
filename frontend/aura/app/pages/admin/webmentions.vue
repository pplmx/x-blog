<script setup lang="ts">
import type {
	AdminWebmentionItem,
	AdminWebmentionListResponse,
	WebmentionStatus,
} from "~~/api/admin/webmentions";
import { getAdminWebmentions, moderateAdminWebmention } from "~~/api/admin/webmentions";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";
import { experimentEnabled } from "~~/utils/experiments";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
useHead({ title: computed(() => t("admin.webmentions.seoTitle")) });

const runtime = useRuntimeConfig();
const enabled = experimentEnabled((runtime.public as Record<string, unknown>).webmentionEnabled);

type StatusFilter = WebmentionStatus | "all";
const PAGE_SIZE = 20;
const statusFilter = ref<StatusFilter>("pending");
const currentPage = ref(1);
const data = ref<AdminWebmentionListResponse | null>(null);
const loading = ref(true);
const error = ref<string | null>(null);
const actionError = ref<string | null>(null);
const actionNotice = ref<string | null>(null);
const busyId = ref<number | null>(null);
const rejectReasons = ref<Record<number, string>>({});
let loadSeq = 0;

const items = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.total ?? 0);
const totalPages = computed(() => data.value?.total_pages ?? 0);

function isNotFound(err: unknown): boolean {
	const status =
		(err as { statusCode?: unknown; status?: unknown } | undefined)?.statusCode ??
		(err as { status?: unknown } | undefined)?.status;
	return status === 404;
}

async function loadReviews(page = currentPage.value) {
	if (!enabled) {
		loading.value = false;
		return;
	}
	const seq = ++loadSeq;
	loading.value = true;
	try {
		const result = await getAdminWebmentions({
			status: statusFilter.value,
			page,
			limit: PAGE_SIZE,
		});
		if (seq !== loadSeq) return;
		if (result.total_pages > 0 && page > result.total_pages) {
			currentPage.value = result.total_pages;
			await loadReviews(result.total_pages);
			return;
		}
		data.value = result;
		error.value = null;
	} catch (err) {
		if (seq !== loadSeq) return;
		error.value = isNotFound(err)
			? t("admin.webmentions.disabled")
			: apiErrorMessage(err, t("admin.webmentions.loadFailed"));
	} finally {
		if (seq === loadSeq) loading.value = false;
	}
}

onMounted(() => {
	if (!enabled) {
		loading.value = false;
		return;
	}
	void loadReviews(1);
});

async function applyStatus(status: StatusFilter) {
	if (statusFilter.value === status) return;
	statusFilter.value = status;
	currentPage.value = 1;
	actionError.value = null;
	actionNotice.value = null;
	await loadReviews(1);
}

function goToPage(page: number) {
	if (loading.value || page < 1 || page > totalPages.value) return;
	currentPage.value = page;
	void loadReviews(page);
}

async function moderate(row: AdminWebmentionItem, action: "approve" | "reject") {
	if (busyId.value !== null) return;
	busyId.value = row.id;
	actionError.value = null;
	actionNotice.value = null;
	try {
		const reason =
			action === "reject" ? rejectReasons.value[row.id]?.trim() || undefined : undefined;
		await moderateAdminWebmention(row.id, action, reason);
		actionNotice.value = t(
			action === "approve" ? "admin.webmentions.approved" : "admin.webmentions.rejected",
			{ id: row.id },
		);
		delete rejectReasons.value[row.id];
		await loadReviews(currentPage.value);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.webmentions.operationFailed"));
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

function sourceHost(url: string): string {
	try {
		return new URL(url).host;
	} catch {
		return url;
	}
}

function statusLabel(status: WebmentionStatus): string {
	return t(`admin.webmentions.status.${status}`);
}
</script>

<template>
	<div>
		<header class="mb-6">
			<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
				{{ t("admin.webmentions.title") }}
			</h1>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.webmentions.subtitle") }}
			</p>
		</header>

		<div
			v-if="!enabled"
			class="rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 p-5 text-sm text-amber-800 dark:text-amber-200"
			role="status"
		>
			{{ t("admin.webmentions.disabled") }}
		</div>

		<template v-else>
			<div
				class="mb-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
			>
				<div class="flex flex-wrap items-center gap-2">
					<button
						v-for="status in ['pending', 'approved', 'rejected', 'all'] as const"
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
						{{ t(`admin.webmentions.filters.${status}`) }}
					</button>
					<button
						type="button"
						class="ml-auto px-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors disabled:opacity-40"
						:disabled="loading"
						@click="loadReviews(currentPage)"
					>
						{{ t("admin.webmentions.refresh") }}
					</button>
				</div>
				<p v-if="total > 0" class="mt-3 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentions.total", { count: total }) }}
				</p>
			</div>

			<p
				v-if="actionNotice"
				class="mb-4 rounded-lg bg-green-50 dark:bg-green-950/30 px-4 py-2 text-sm text-green-700 dark:text-green-300"
				role="status"
			>
				{{ actionNotice }}
			</p>
			<p
				v-if="actionError"
				class="mb-4 rounded-lg bg-red-50 dark:bg-red-950/30 px-4 py-2 text-sm text-red-700 dark:text-red-300"
				role="alert"
			>
				{{ actionError }}
			</p>

			<div
				v-if="loading"
				class="py-16 text-center text-gray-500 dark:text-gray-400 text-sm"
				role="status"
			>
				{{ t("admin.webmentions.loading") }}
			</div>

			<div v-else-if="error" class="py-16 text-center" role="alert">
				<Icon
					icon="lucide:alert-circle"
					class="w-12 h-12 mx-auto mb-4 text-gray-300 dark:text-gray-600"
				/>
				<p class="mb-4 text-sm text-red-600 dark:text-red-400">{{ error }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="loadReviews(currentPage)"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<div
				v-else-if="items.length === 0"
				class="py-16 text-center rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800"
			>
				<Icon icon="lucide:at-sign" class="w-12 h-12 mx-auto text-gray-300 dark:text-gray-600" />
				<p class="mt-4 text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentions.empty") }}
				</p>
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
							<th class="px-4 py-3">{{ t("admin.webmentions.columns.received") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentions.columns.post") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentions.columns.source") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentions.columns.status") }}</th>
							<th class="px-4 py-3">{{ t("admin.webmentions.columns.moderation") }}</th>
						</tr>
					</thead>
					<tbody>
						<tr
							v-for="row in items"
							:key="row.id"
							class="border-b border-gray-100 dark:border-gray-700/60 last:border-0 align-top"
						>
							<td class="px-4 py-3 whitespace-nowrap text-gray-500 dark:text-gray-400">
								{{ formatTimestamp(row.created_at) }}
							</td>
							<td class="px-4 py-3">
								<NuxtLink
									:to="`/admin/posts/${row.post_id}`"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ row.post_title || row.post_slug || `#${row.post_id}` }}
								</NuxtLink>
							</td>
							<td class="px-4 py-3 max-w-xs">
								<a
									:href="row.source_url"
									target="_blank"
									rel="noopener noreferrer nofollow ugc"
									class="block font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 break-words"
								>
									{{ row.source_title || sourceHost(row.source_url) }}
								</a>
								<span class="mt-1 block text-xs text-gray-500 dark:text-gray-400 break-all">
									{{ row.source_url }}
								</span>
								<span
									v-if="row.source_ip"
									class="mt-1 block text-[11px] text-gray-400 dark:text-gray-500"
								>
									{{ row.source_ip }}
								</span>
							</td>
							<td class="px-4 py-3 whitespace-nowrap">
								<span
									class="inline-flex rounded-full px-2 py-0.5 text-xs font-medium"
									:class="
										row.status === 'approved'
											? 'bg-green-100 text-green-700 dark:bg-green-950/40 dark:text-green-300'
											: row.status === 'rejected'
												? 'bg-red-100 text-red-700 dark:bg-red-950/40 dark:text-red-300'
												: 'bg-amber-100 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300'
									"
								>
									{{ statusLabel(row.status) }}
								</span>
								<p v-if="row.reject_reason" class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("admin.webmentions.rejectReason", { reason: row.reject_reason }) }}
								</p>
							</td>
							<td class="px-4 py-3 min-w-48">
								<label class="block">
									<span class="sr-only">{{ t("admin.webmentions.reasonLabel") }}</span>
									<input
										v-model="rejectReasons[row.id]"
										type="text"
										maxlength="200"
										:placeholder="t('admin.webmentions.reasonPlaceholder')"
										class="mb-2 w-full px-2 py-1 text-xs rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
									/>
								</label>
								<div class="flex flex-wrap gap-1.5">
									<button
										v-if="row.status !== 'approved'"
										type="button"
										class="px-2.5 py-1 text-xs font-medium rounded-lg bg-green-600 text-white hover:bg-green-700 disabled:opacity-40"
										:disabled="busyId !== null"
										@click="moderate(row, 'approve')"
									>
										{{ t("admin.webmentions.approve") }}
									</button>
									<button
										v-if="row.status !== 'rejected'"
										type="button"
										class="px-2.5 py-1 text-xs font-medium rounded-lg bg-red-600 text-white hover:bg-red-700 disabled:opacity-40"
										:disabled="busyId !== null"
										@click="moderate(row, 'reject')"
									>
										{{ t("admin.webmentions.reject") }}
									</button>
								</div>
							</td>
						</tr>
					</tbody>
				</table>
			</div>

			<div v-if="totalPages > 1" class="mt-4 flex items-center justify-end gap-2">
				<button
					type="button"
					:disabled="loading || currentPage <= 1"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
					@click="goToPage(currentPage - 1)"
				>
					{{ t("admin.webmentions.prevPage") }}
				</button>
				<span class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.webmentions.pageOf", { page: currentPage, total: totalPages }) }}
				</span>
				<button
					type="button"
					:disabled="loading || currentPage >= totalPages"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
					@click="goToPage(currentPage + 1)"
				>
					{{ t("admin.webmentions.nextPage") }}
				</button>
			</div>
		</template>
	</div>
</template>
