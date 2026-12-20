<!--
  Admin Audit Log Page
  Paginated, filterable view of security-sensitive admin mutations. Action
  keys are localized through the admin.audit locale bundle.
-->
<script setup lang="ts">
import type { AdminAuditLogFilters, AdminAuditLogQuery } from "~~/api/admin/audit";
import { AUDIT_ACTIONS, exportAdminAuditLogs, useAdminAuditLogs } from "~~/api/admin/audit";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.audit.seoTitle")) });

const currentPage = ref(1);
const pageSize = 20;
const actionFilter = ref("");
const targetFilter = ref("");
const actorFilter = ref("");
const dateFrom = ref("");
const dateTo = ref("");
const exporting = ref(false);
const exportNotice = ref("");
const exportError = ref("");

function activeFilters(): AdminAuditLogFilters {
	const actor = String(actorFilter.value ?? "").trim();
	const actorId = actor ? Number.parseInt(actor, 10) : undefined;
	return {
		action: actionFilter.value || undefined,
		target: targetFilter.value.trim() || undefined,
		actor_id:
			typeof actorId === "number" && Number.isFinite(actorId) && actorId > 0 ? actorId : undefined,
		date_from: dateFrom.value || undefined,
		date_to: dateTo.value || undefined,
	};
}

const queryParams = computed<AdminAuditLogQuery>(() => ({
	page: currentPage.value,
	limit: pageSize,
	...activeFilters(),
}));

const { data, pending, error, refresh } = await useAdminAuditLogs(() => queryParams.value);
const items = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.pagination?.total ?? 0);
const totalPages = computed(() => data.value?.pagination?.total_pages ?? 0);

function applyFilters() {
	currentPage.value = 1;
}

function resetFilters() {
	actionFilter.value = "";
	targetFilter.value = "";
	actorFilter.value = "";
	dateFrom.value = "";
	dateTo.value = "";
	currentPage.value = 1;
}

function goToPage(page: number) {
	if (pending.value || page < 1 || page > totalPages.value) return;
	currentPage.value = page;
}

function actionLabel(action: string): string {
	const key = `admin.audit.actions.${action}`;
	const label = t(key);
	return label === key ? action : label;
}

function roleLabel(role: string | null | undefined): string {
	if (!role) return t("admin.audit.roles.unknown");
	const key = `admin.audit.roles.${role}`;
	const label = t(key);
	return label === key ? role : label;
}

function formatTimestamp(value: string | null | undefined): string {
	if (!value) return "—";
	const parsed = parseApiDate(value);
	if (!parsed) return "—";
	return parsed.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
		second: "2-digit",
	});
}

function metadataText(metadata: Record<string, unknown> | null | undefined): string {
	if (!metadata || Object.keys(metadata).length === 0) return "—";
	return JSON.stringify(metadata);
}

async function downloadAuditExport() {
	if (exporting.value) return;
	exporting.value = true;
	exportNotice.value = "";
	exportError.value = "";
	try {
		const data = await exportAdminAuditLogs(activeFilters());
		const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
		const urlObj = URL.createObjectURL(blob);
		const link = document.createElement("a");
		link.href = urlObj;
		link.download = `x-blog-audit-${new Date().toISOString().slice(0, 10)}.json`;
		document.body.appendChild(link);
		link.click();
		link.remove();
		URL.revokeObjectURL(urlObj);
		exportNotice.value = data.truncated
			? t("admin.audit.exportTruncated", { returned: data.returned, total: data.total })
			: t("admin.audit.exported", { count: data.returned });
	} catch (e) {
		exportError.value = apiErrorMessage(e, t("admin.audit.exportFailed"));
	} finally {
		exporting.value = false;
	}
}
</script>

<template>
	<div>
		<header class="mb-6 flex flex-wrap items-start justify-between gap-3">
			<div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
					{{ t("admin.audit.title") }}
				</h1>
				<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.audit.subtitle") }}
				</p>
			</div>
			<button
				type="button"
				data-testid="audit-export"
				:disabled="exporting || total === 0"
				class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 px-3 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-40 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800 transition-colors"
				@click="downloadAuditExport"
			>
				<Icon
					:icon="exporting ? 'lucide:loader-2' : 'lucide:download'"
					class="w-4 h-4"
					:class="{ 'animate-spin': exporting }"
				/>
				{{ exporting ? t("admin.audit.exporting") : t("admin.audit.exportJson") }}
			</button>
		</header>
		<p
			v-if="exportNotice"
			data-testid="audit-export-notice"
			class="mb-4 text-xs text-emerald-600 dark:text-emerald-400"
			role="status"
		>
			{{ exportNotice }}
		</p>
		<p
			v-if="exportError"
			data-testid="audit-export-error"
			class="mb-4 text-xs text-red-600 dark:text-red-400"
			role="alert"
		>
			{{ exportError }}
		</p>

		<div
			class="mb-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
		>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.audit.filters.action") }}
					<select
						id="audit-action-filter"
						v-model="actionFilter"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
						@change="applyFilters"
					>
						<option value="">{{ t("admin.audit.filters.allActions") }}</option>
						<option v-for="action in AUDIT_ACTIONS" :key="action" :value="action">
							{{ actionLabel(action) }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.audit.filters.target") }}
					<input
						id="audit-target-filter"
						v-model="targetFilter"
						type="search"
						maxlength="200"
						:placeholder="t('admin.audit.filters.targetPlaceholder')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
						@change="applyFilters"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.audit.filters.actorId") }}
					<input
						id="audit-actor-filter"
						v-model="actorFilter"
						type="number"
						min="1"
						inputmode="numeric"
						:placeholder="t('admin.audit.filters.actorIdPlaceholder')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
						@change="applyFilters"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.audit.filters.dateFrom") }}
					<input
						id="audit-date-from"
						v-model="dateFrom"
						type="date"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
						@change="applyFilters"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.audit.filters.dateTo") }}
					<input
						id="audit-date-to"
						v-model="dateTo"
						type="date"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
						@change="applyFilters"
					/>
				</label>
				<div class="flex items-end">
					<button
						type="button"
						class="w-full px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
						@click="resetFilters"
					>
						{{ t("admin.audit.filters.reset") }}
					</button>
				</div>
			</div>
			<p v-if="total > 0" class="mt-3 text-xs text-gray-500 dark:text-gray-400">
				{{ t("admin.audit.total", { count: total }) }}
			</p>
		</div>

		<div
			v-if="pending"
			class="py-16 text-center text-gray-500 dark:text-gray-400 text-sm"
			role="status"
		>
			{{ t("admin.audit.loading") }}
		</div>

		<div v-else-if="error" class="py-16 text-center" role="alert">
			<Icon
				icon="lucide:alert-circle"
				class="w-12 h-12 mx-auto mb-4 text-gray-300 dark:text-gray-600"
			/>
			<p class="mb-4 text-sm text-red-600 dark:text-red-400">
				{{ t("admin.audit.loadFailed") }}
			</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="items.length === 0"
			class="py-16 text-center rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800"
		>
			<Icon icon="lucide:history" class="w-12 h-12 mx-auto text-gray-300 dark:text-gray-600" />
			<p class="mt-4 text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.audit.empty") }}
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
						<th class="px-4 py-3">{{ t("admin.audit.columns.time") }}</th>
						<th class="px-4 py-3">{{ t("admin.audit.columns.action") }}</th>
						<th class="px-4 py-3">{{ t("admin.audit.columns.actor") }}</th>
						<th class="px-4 py-3">{{ t("admin.audit.columns.target") }}</th>
						<th class="hidden lg:table-cell px-4 py-3">
							{{ t("admin.audit.columns.metadata") }}
						</th>
					</tr>
				</thead>
				<tbody>
					<tr
						v-for="entry in items"
						:key="entry.id"
						class="border-b border-gray-100 dark:border-gray-700/60 last:border-0 align-top"
					>
						<td class="px-4 py-3 whitespace-nowrap text-gray-500 dark:text-gray-400">
							{{ formatTimestamp(entry.created_at) }}
						</td>
						<td class="px-4 py-3">
							<div class="font-medium text-gray-900 dark:text-gray-100">
								{{ actionLabel(entry.action) }}
							</div>
							<code class="text-[11px] text-gray-500 dark:text-gray-400">
								{{ entry.action }}
							</code>
						</td>
						<td class="px-4 py-3 whitespace-nowrap text-gray-600 dark:text-gray-300">
							<span v-if="entry.actor_id != null">#{{ entry.actor_id }}</span>
							<span v-else>—</span>
							<span class="ml-1 text-xs text-gray-500 dark:text-gray-400">
								({{ roleLabel(entry.actor_role) }})
							</span>
						</td>
						<td class="px-4 py-3 text-gray-700 dark:text-gray-200 break-words">
							{{ entry.target_summary }}
						</td>
						<td class="hidden lg:table-cell px-4 py-3">
							<code class="text-[11px] text-gray-600 dark:text-gray-300 break-all">
								{{ metadataText(entry.metadata) }}
							</code>
						</td>
					</tr>
				</tbody>
			</table>
		</div>

		<div v-if="totalPages > 1" class="mt-4 flex items-center justify-end gap-2">
			<button
				type="button"
				:disabled="pending || currentPage <= 1"
				class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
				@click="goToPage(currentPage - 1)"
			>
				{{ t("admin.audit.prevPage") }}
			</button>
			<span class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.audit.pageOf", { page: currentPage, total: totalPages }) }}
			</span>
			<button
				type="button"
				:disabled="pending || currentPage >= totalPages"
				class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
				@click="goToPage(currentPage + 1)"
			>
				{{ t("admin.audit.nextPage") }}
			</button>
		</div>
	</div>
</template>
