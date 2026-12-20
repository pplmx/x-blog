<!--
  Admin Slug Redirects page: list/filter/search manual and automatic redirects,
  create manual redirects, edit targets/kinds/enabled state, toggle, and delete.
-->
<script setup lang="ts">
import type {
	AdminRedirectsQuery,
	AdminSlugRedirect,
	AdminSlugRedirectCreate,
	RedirectKind,
} from "~~/api/admin/redirects";
import {
	createAdminRedirect,
	deleteAdminRedirect,
	toggleAdminRedirect,
	updateAdminRedirect,
	useAdminRedirects,
} from "~~/api/admin/redirects";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";
import { useDebouncedValue } from "~~/composables/useDebouncedValue";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.redirects.seoTitle")) });

const currentPage = ref(1);
const pageSize = 20;
const searchInput = ref("");
const targetFilter = ref("");
const searchQuery = ref("");
const targetQuery = ref("");
const kindFilter = ref<"" | RedirectKind>("");
const statusFilter = ref<"" | "enabled" | "disabled">("");
const originFilter = ref<"" | "manual" | "automatic">("");

const queryParams = computed<AdminRedirectsQuery>(() => ({
	page: currentPage.value,
	limit: pageSize,
	q: searchQuery.value || undefined,
	target: targetQuery.value || undefined,
	kind: kindFilter.value || undefined,
	enabled: statusFilter.value === "" ? undefined : statusFilter.value === "enabled",
	is_manual: originFilter.value === "" ? undefined : originFilter.value === "manual",
}));
const { schedule: scheduleSearch, cancel: cancelSearch } = useDebouncedValue(
	searchInput,
	(value) => {
		searchQuery.value = value.trim();
		currentPage.value = 1;
	},
);
const { schedule: scheduleTarget, cancel: cancelTarget } = useDebouncedValue(
	targetFilter,
	(value) => {
		targetQuery.value = value.trim();
		currentPage.value = 1;
	},
);

const { data, pending, error, refresh } = await useAdminRedirects(() => queryParams.value);
const items = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.pagination?.total ?? 0);
const totalPages = computed(() => data.value?.pagination?.total_pages ?? 0);

function applyFilters() {
	currentPage.value = 1;
}

function resetFilters() {
	cancelSearch();
	cancelTarget();
	searchInput.value = "";
	targetFilter.value = "";
	searchQuery.value = "";
	targetQuery.value = "";
	kindFilter.value = "";
	statusFilter.value = "";
	originFilter.value = "";
	currentPage.value = 1;
}

function goToPage(page: number) {
	if (pending.value || page < 1 || page > totalPages.value) return;
	currentPage.value = page;
}

function kindLabel(kind: string): string {
	const key = `admin.redirects.kinds.${kind}`;
	const label = t(key);
	return label === key ? kind : label;
}

function formatDate(value: string | null | undefined): string {
	if (!value) return "—";
	const parsed = parseApiDate(value);
	if (!parsed) return "—";
	return parsed.toLocaleDateString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
	});
}

const newRedirect = ref<AdminSlugRedirectCreate>({
	kind: "post",
	old_slug: "",
	new_slug: "",
	enabled: true,
});
const creating = ref(false);
const actionError = ref<string | null>(null);
const busyIds = ref<Set<number>>(new Set());
const editingId = ref<number | null>(null);
const editForm = ref<{
	kind: RedirectKind;
	old_slug: string;
	new_slug: string;
	enabled: boolean;
}>({ kind: "post", old_slug: "", new_slug: "", enabled: true });

async function handleCreate() {
	if (creating.value) return;
	const old_slug = newRedirect.value.old_slug.trim();
	const new_slug = newRedirect.value.new_slug.trim();
	if (!old_slug || !new_slug) {
		actionError.value = t("admin.redirects.requiredError");
		return;
	}
	creating.value = true;
	actionError.value = null;
	try {
		await createAdminRedirect({
			kind: newRedirect.value.kind,
			old_slug,
			new_slug,
			enabled: newRedirect.value.enabled,
		});
		newRedirect.value = { kind: "post", old_slug: "", new_slug: "", enabled: true };
		await refresh();
	} catch (e) {
		actionError.value = apiErrorMessage(e, t("admin.redirects.operationFailed"));
	} finally {
		creating.value = false;
	}
}

function startEdit(row: AdminSlugRedirect) {
	editingId.value = row.id;
	editForm.value = {
		kind: row.kind,
		old_slug: row.old_slug,
		new_slug: row.new_slug,
		enabled: row.enabled,
	};
	actionError.value = null;
}

function cancelEdit() {
	editingId.value = null;
}

async function saveEdit(id: number) {
	if (busyIds.value.has(id)) return;
	const old_slug = editForm.value.old_slug.trim();
	const new_slug = editForm.value.new_slug.trim();
	if (!old_slug || !new_slug) {
		actionError.value = t("admin.redirects.requiredError");
		return;
	}
	busyIds.value.add(id);
	actionError.value = null;
	try {
		await updateAdminRedirect(id, {
			kind: editForm.value.kind,
			old_slug,
			new_slug,
			enabled: editForm.value.enabled,
		});
		editingId.value = null;
		await refresh();
	} catch (e) {
		actionError.value = apiErrorMessage(e, t("admin.redirects.operationFailed"));
	} finally {
		busyIds.value.delete(id);
	}
}

async function handleToggle(row: AdminSlugRedirect) {
	if (busyIds.value.has(row.id)) return;
	const key = row.enabled ? "admin.redirects.confirmDisable" : "admin.redirects.confirmEnable";
	const params = { kind: kindLabel(row.kind), old: row.old_slug, new: row.new_slug };
	if (!window.confirm(t(key, params))) return;
	busyIds.value.add(row.id);
	actionError.value = null;
	try {
		await toggleAdminRedirect(row.id);
		await refresh();
	} catch (e) {
		actionError.value = apiErrorMessage(e, t("admin.redirects.operationFailed"));
	} finally {
		busyIds.value.delete(row.id);
	}
}

async function handleDelete(row: AdminSlugRedirect) {
	if (busyIds.value.has(row.id)) return;
	const params = { kind: kindLabel(row.kind), old: row.old_slug, new: row.new_slug };
	if (!window.confirm(t("admin.redirects.confirmDelete", params))) return;
	busyIds.value.add(row.id);
	actionError.value = null;
	try {
		await deleteAdminRedirect(row.id);
		if (editingId.value === row.id) editingId.value = null;
		await refresh();
	} catch (e) {
		actionError.value = apiErrorMessage(e, t("admin.redirects.operationFailed"));
	} finally {
		busyIds.value.delete(row.id);
	}
}
</script>

<template>
	<div>
		<header class="mb-6">
			<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
				{{ t("admin.redirects.title") }}
			</h1>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.redirects.description") }}
			</p>
		</header>

		<p
			v-if="actionError"
			role="alert"
			class="mb-4 p-3 bg-red-50 dark:bg-red-900/30 text-red-700 dark:text-red-400 rounded-xl text-sm"
		>
			{{ actionError }}
		</p>

		<form
			class="mb-6 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
			@submit.prevent="handleCreate"
		>
			<h2 class="mb-3 text-lg font-medium text-gray-900 dark:text-gray-100">
				{{ t("admin.redirects.createTitle") }}
			</h2>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.fields.kind") }}
					<select
						id="redirect-create-kind"
						v-model="newRedirect.kind"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
					>
						<option value="post">{{ t("admin.redirects.kinds.post") }}</option>
						<option value="page">{{ t("admin.redirects.kinds.page") }}</option>
						<option value="series">{{ t("admin.redirects.kinds.series") }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.fields.oldSlug") }}
					<input
						id="redirect-create-old"
						v-model="newRedirect.old_slug"
						type="text"
						:placeholder="t('admin.redirects.placeholders.oldSlug')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.fields.newSlug") }}
					<input
						id="redirect-create-new"
						v-model="newRedirect.new_slug"
						type="text"
						:placeholder="t('admin.redirects.placeholders.newSlug')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
					/>
				</label>
				<label class="flex items-center gap-2 text-sm text-gray-700 dark:text-gray-200">
					<input id="redirect-create-enabled" v-model="newRedirect.enabled" type="checkbox" />
					{{ t("admin.redirects.fields.enabled") }}
				</label>
				<button
					type="submit"
					:disabled="creating"
					class="px-4 py-2 text-sm font-medium rounded-xl bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50 transition-colors"
				>
					{{ creating ? t("admin.redirects.creating") : t("admin.redirects.create") }}
				</button>
			</div>
		</form>

		<div
			class="mb-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
		>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.filters.search") }}
					<input
						id="redirect-search"
						v-model="searchInput"
						type="search"
						:placeholder="t('admin.redirects.filters.search')"
						:aria-label="t('admin.redirects.filters.search')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
						@input="scheduleSearch"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.filters.targetLabel") }}
					<input
						id="redirect-target-filter"
						v-model="targetFilter"
						type="text"
						:placeholder="t('admin.redirects.placeholders.target')"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
						@input="scheduleTarget"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.fields.kind") }}
					<select
						id="redirect-kind-filter"
						v-model="kindFilter"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
						@change="applyFilters"
					>
						<option value="">{{ t("admin.redirects.filters.allKinds") }}</option>
						<option value="post">{{ t("admin.redirects.kinds.post") }}</option>
						<option value="page">{{ t("admin.redirects.kinds.page") }}</option>
						<option value="series">{{ t("admin.redirects.kinds.series") }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.redirects.filters.statusLabel") }}
					<select
						id="redirect-status-filter"
						v-model="statusFilter"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
						@change="applyFilters"
					>
						<option value="">{{ t("admin.redirects.filters.allStatuses") }}</option>
						<option value="enabled">{{ t("admin.redirects.status.enabled") }}</option>
						<option value="disabled">{{ t("admin.redirects.status.disabled") }}</option>
					</select>
				</label>
				<div class="flex items-end gap-2">
					<label
						class="flex flex-1 flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300"
					>
						{{ t("admin.redirects.filters.originLabel") }}
						<select
							id="redirect-origin-filter"
							v-model="originFilter"
							class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
							@change="applyFilters"
						>
							<option value="">{{ t("admin.redirects.filters.allOrigins") }}</option>
							<option value="manual">{{ t("admin.redirects.origin.manual") }}</option>
							<option value="automatic">{{ t("admin.redirects.origin.automatic") }}</option>
						</select>
					</label>
					<button
						type="button"
						class="px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
						@click="resetFilters"
					>
						{{ t("admin.redirects.filters.reset") }}
					</button>
				</div>
			</div>
			<p v-if="total > 0" class="mt-3 text-xs text-gray-500 dark:text-gray-400">
				{{ t("admin.redirects.total", { count: total }) }}
			</p>
		</div>

		<div
			v-if="pending"
			class="flex items-center justify-center gap-2 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-12 text-sm text-gray-500 dark:text-gray-400"
			role="status"
		>
			<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
			{{ t("admin.redirects.loading") }}
		</div>

		<div
			v-else-if="error"
			class="rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 p-4 text-sm text-red-700 dark:text-red-400 flex flex-wrap items-center gap-3"
		>
			<p role="alert">{{ t("admin.redirects.loadFailed") }}</p>
			<button
				type="button"
				class="px-2 py-1 rounded-lg text-xs font-medium border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-100 dark:hover:bg-red-900/30 transition-colors"
				@click="() => refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="items.length === 0"
			class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-12 text-center text-sm text-gray-500 dark:text-gray-400"
		>
			{{ t("admin.redirects.empty") }}
		</div>

		<template v-else>
			<div
				class="overflow-hidden rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800"
			>
				<table class="w-full text-sm">
					<thead>
						<tr
							class="text-left text-xs uppercase tracking-wide text-gray-500 dark:text-gray-400 border-b border-gray-200 dark:border-gray-700"
						>
							<th class="px-4 py-3">{{ t("admin.redirects.columns.kind") }}</th>
							<th class="px-4 py-3">{{ t("admin.redirects.columns.oldSlug") }}</th>
							<th class="px-4 py-3">{{ t("admin.redirects.columns.newSlug") }}</th>
							<th class="px-4 py-3">{{ t("admin.redirects.columns.origin") }}</th>
							<th class="px-4 py-3">{{ t("admin.redirects.columns.status") }}</th>
							<th class="hidden md:table-cell px-4 py-3">
								{{ t("admin.redirects.columns.createdAt") }}
							</th>
							<th class="px-4 py-3 text-right">{{ t("admin.redirects.columns.actions") }}</th>
						</tr>
					</thead>
					<tbody>
						<tr
							v-for="row in items"
							:key="row.id"
							class="border-b border-gray-100 dark:border-gray-700/60 last:border-0"
						>
							<template v-if="editingId === row.id">
								<td class="px-4 py-2">
									<select
										v-model="editForm.kind"
										:aria-label="t('admin.redirects.fields.kind')"
										class="px-2 py-1 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
									>
										<option value="post">{{ t("admin.redirects.kinds.post") }}</option>
										<option value="page">{{ t("admin.redirects.kinds.page") }}</option>
										<option value="series">{{ t("admin.redirects.kinds.series") }}</option>
									</select>
								</td>
								<td class="px-4 py-2">
									<input
										v-model="editForm.old_slug"
										type="text"
										data-testid="redirect-edit-old"
										:aria-label="t('admin.redirects.fields.oldSlug')"
										class="w-full px-2 py-1 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
									/>
								</td>
								<td class="px-4 py-2">
									<input
										v-model="editForm.new_slug"
										type="text"
										data-testid="redirect-edit-new"
										:aria-label="t('admin.redirects.fields.newSlug')"
										class="w-full px-2 py-1 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200"
									/>
								</td>
								<td class="px-4 py-2 text-xs">
									{{
										row.is_manual
											? t("admin.redirects.origin.manual")
											: t("admin.redirects.origin.automatic")
									}}
								</td>
								<td class="px-4 py-2">
									<label class="inline-flex items-center gap-1 text-xs">
										<input v-model="editForm.enabled" type="checkbox" />
										{{ t("admin.redirects.fields.enabled") }}
									</label>
								</td>
								<td class="hidden md:table-cell px-4 py-2 text-gray-500 dark:text-gray-400">
									{{ formatDate(row.created_at) }}
								</td>
								<td class="px-4 py-2 text-right whitespace-nowrap">
									<button
										type="button"
										:disabled="busyIds.has(row.id)"
										class="text-xs px-2 py-1 rounded-lg bg-blue-50 dark:bg-blue-900/30 text-blue-700 dark:text-blue-300 disabled:opacity-40"
										@click="saveEdit(row.id)"
									>
										{{ t("admin.redirects.save") }}
									</button>
									<button
										type="button"
										class="ml-1 text-xs px-2 py-1 rounded-lg border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300"
										@click="cancelEdit"
									>
										{{ t("admin.redirects.cancel") }}
									</button>
								</td>
							</template>
							<template v-else>
								<td class="px-4 py-3 text-gray-900 dark:text-gray-100">
									{{ kindLabel(row.kind) }}
								</td>
								<td class="px-4 py-3 font-mono text-xs text-gray-700 dark:text-gray-300">
									{{ row.old_slug }}
								</td>
								<td class="px-4 py-3 font-mono text-xs text-gray-700 dark:text-gray-300">
									{{ row.new_slug }}
								</td>
								<td class="px-4 py-3">
									<span
										class="inline-flex items-center text-xs px-2 py-0.5 rounded-full font-medium"
										:class="
											row.is_manual
												? 'bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300'
												: 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300'
										"
									>
										{{
											row.is_manual
												? t("admin.redirects.origin.manual")
												: t("admin.redirects.origin.automatic")
										}}
									</span>
								</td>
								<td class="px-4 py-3">
									<span
										class="inline-flex items-center text-xs px-2 py-0.5 rounded-full font-medium"
										:class="
											row.enabled
												? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300'
												: 'bg-red-100 dark:bg-red-900/40 text-red-700 dark:text-red-300'
										"
									>
										{{
											row.enabled
												? t("admin.redirects.status.enabled")
												: t("admin.redirects.status.disabled")
										}}
									</span>
								</td>
								<td class="hidden md:table-cell px-4 py-3 text-gray-500 dark:text-gray-400">
									{{ formatDate(row.created_at) }}
								</td>
								<td class="px-4 py-3 text-right whitespace-nowrap">
									<button
										type="button"
										:disabled="busyIds.has(row.id)"
										class="text-xs px-2 py-1 rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40"
										@click="startEdit(row)"
									>
										{{ t("admin.redirects.edit") }}
									</button>
									<button
										type="button"
										:disabled="busyIds.has(row.id)"
										class="ml-1 text-xs px-2 py-1 rounded-lg bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-300 disabled:opacity-40"
										@click="handleToggle(row)"
									>
										{{
											busyIds.has(row.id)
												? t("admin.redirects.pending")
												: row.enabled
													? t("admin.redirects.disable")
													: t("admin.redirects.enable")
										}}
									</button>
									<button
										type="button"
										:disabled="busyIds.has(row.id)"
										class="ml-1 text-xs px-2 py-1 rounded-lg bg-red-50 dark:bg-red-900/30 text-red-600 dark:text-red-400 disabled:opacity-40"
										@click="handleDelete(row)"
									>
										{{ t("admin.redirects.delete") }}
									</button>
								</td>
							</template>
						</tr>
					</tbody>
				</table>
			</div>

			<div v-if="totalPages > 1" class="mt-4 flex items-center justify-end gap-2">
				<button
					type="button"
					:disabled="currentPage <= 1"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
					@click="goToPage(currentPage - 1)"
				>
					{{ t("admin.redirects.prevPage") }}
				</button>
				<span class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.redirects.pageOf", { page: currentPage, total: totalPages }) }}
				</span>
				<button
					type="button"
					:disabled="currentPage >= totalPages"
					class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
					@click="goToPage(currentPage + 1)"
				>
					{{ t("admin.redirects.nextPage") }}
				</button>
			</div>
		</template>
	</div>
</template>
