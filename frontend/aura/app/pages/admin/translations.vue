<!--
  Admin Translation Health Page.

  Reviews every post translation group for missing zh/en counterparts,
  visibility/status mismatches between paired posts, and stale pairs whose
  update times differ by at least the backend's documented drift threshold.
  Clean groups are excluded by the API (but counted in coverage). Actions reuse
  the existing post editor link and `createTranslationDraft` endpoint so the
  translation invariants stay in the backend translation service.
-->
<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { createTranslationDraft } from "~~/api/admin/posts";
import {
	getTranslationHealth,
	type TranslationHealthGroup,
	type TranslationHealthIssue,
	type TranslationHealthResponse,
} from "~~/api/admin/translations";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.translations.seoTitle")) });

type FilterKey = "all" | TranslationHealthIssue;
type Language = "zh" | "en";

const filters = computed<{ key: FilterKey; labelKey: string }[]>(() => [
	{ key: "all", labelKey: "admin.translations.filterAll" },
	{ key: "missing_counterpart", labelKey: "admin.translations.issue.missing_counterpart" },
	{ key: "visibility_mismatch", labelKey: "admin.translations.issue.visibility_mismatch" },
	{ key: "drift", labelKey: "admin.translations.issue.drift" },
]);

const data = ref<TranslationHealthResponse | null>(null);
const loading = ref(false);
const error = ref(false);
const filter = ref<FilterKey>("all");
const busyGroups = ref<Set<string>>(new Set());
const actionError = ref<string | null>(null);

let requestSeq = 0;
async function load(): Promise<void> {
	const seq = ++requestSeq;
	loading.value = true;
	error.value = false;
	actionError.value = null;
	try {
		const result = await getTranslationHealth();
		if (seq !== requestSeq) return;
		data.value = result;
	} catch {
		if (seq !== requestSeq) return;
		data.value = null;
		error.value = true;
	} finally {
		if (seq === requestSeq) loading.value = false;
	}
}

onMounted(() => {
	void load();
});

const findings = computed(() => data.value?.findings ?? []);
const thresholdHours = computed(() => data.value?.drift_threshold_hours ?? 24);

const coverageCards = computed(() => {
	const c = data.value?.coverage;
	if (!c) return [];
	return [
		{
			key: "total_groups",
			labelKey: "admin.translations.coverage.totalGroups",
			value: c.total_groups,
		},
		{
			key: "total_posts",
			labelKey: "admin.translations.coverage.totalPosts",
			value: c.total_posts,
		},
		{
			key: "complete_groups",
			labelKey: "admin.translations.coverage.completeGroups",
			value: c.complete_groups,
		},
		{
			key: "healthy_groups",
			labelKey: "admin.translations.coverage.healthyGroups",
			value: c.healthy_groups,
		},
		{
			key: "flagged_groups",
			labelKey: "admin.translations.coverage.flaggedGroups",
			value: c.flagged_groups,
		},
		{
			key: "missing_counterpart_groups",
			labelKey: "admin.translations.coverage.missingCounterpart",
			value: c.missing_counterpart_groups,
		},
		{
			key: "visibility_mismatch_groups",
			labelKey: "admin.translations.coverage.visibilityMismatch",
			value: c.visibility_mismatch_groups,
		},
		{ key: "drift_groups", labelKey: "admin.translations.coverage.drift", value: c.drift_groups },
	];
});

function countForFilter(key: FilterKey): number {
	if (key === "all") return findings.value.length;
	return findings.value.filter((finding) => finding.issues.includes(key)).length;
}

function groupKey(finding: TranslationHealthGroup): string {
	return finding.group_key ?? `post-${finding.posts[0]?.id ?? "none"}`;
}

const displayedFindings = computed(() =>
	findings.value
		.filter((finding) => filter.value === "all" || finding.issues.includes(filter.value))
		.map((finding) => ({ key: groupKey(finding), finding })),
);

function languageLabel(language: string): string {
	return t(`admin.translations.language.${language}`);
}

function statusLabel(status: string): string {
	return t(`admin.translations.status.${status}`);
}

function issueLabel(issue: string): string {
	return t(`admin.translations.issue.${issue}`);
}

function formatDate(value: string | null | undefined): string {
	if (!value) return "—";
	const date = parseApiDate(value);
	if (!date) return "—";
	return date.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
	});
}

function driftLabel(seconds: number | null | undefined): string {
	if (seconds === null || seconds === undefined) return "—";
	const days = Math.round(seconds / 86400);
	const hours = Math.max(1, Math.round(seconds / 3600));
	const duration =
		days >= 2
			? t("admin.translations.driftDays", { days })
			: t("admin.translations.driftHours", { hours });
	return t("admin.translations.driftLabel", { duration });
}

function issueChipClass(issue: TranslationHealthIssue): string {
	if (issue === "missing_counterpart") {
		return "bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200";
	}
	if (issue === "visibility_mismatch") {
		return "bg-red-100 dark:bg-red-900/40 text-red-700 dark:text-red-300";
	}
	return "bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300";
}

function createSourcePost(finding: TranslationHealthGroup, target: Language) {
	return finding.posts.find((post) => post.language !== target) ?? finding.posts[0] ?? null;
}

async function createMissing(finding: TranslationHealthGroup, target: Language): Promise<void> {
	const key = groupKey(finding);
	if (busyGroups.value.has(key)) return;
	const source = createSourcePost(finding, target);
	if (!source) return;
	busyGroups.value.add(key);
	actionError.value = null;
	try {
		const created = await createTranslationDraft(source.id, target);
		await navigateTo(`/admin/posts/${created.id}`);
	} catch (e) {
		actionError.value = apiErrorMessage(e, t("admin.translations.createFailed"));
	} finally {
		busyGroups.value.delete(key);
	}
}
</script>

<template>
	<div>
		<header class="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
			<div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
					{{ t("admin.translations.title") }}
				</h1>
				<p class="mt-1 max-w-3xl text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.translations.description", { hours: thresholdHours }) }}
				</p>
			</div>
			<button
				type="button"
				data-testid="translations-refresh"
				:disabled="loading"
				class="inline-flex items-center gap-2 self-start rounded-lg border border-gray-200 dark:border-gray-700 px-3 py-1.5 text-sm text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
				@click="load"
			>
				<Icon icon="lucide:refresh-cw" class="h-4 w-4" :class="{ 'animate-spin': loading }" />
				{{ loading ? t("admin.translations.refreshing") : t("admin.translations.refresh") }}
			</button>
		</header>

		<div
			v-if="data"
			data-testid="translations-coverage"
			class="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8"
		>
			<div
				v-for="card in coverageCards"
				:key="card.key"
				data-testid="coverage-card"
				:data-coverage-key="card.key"
				class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2"
			>
				<p class="text-xs text-gray-500 dark:text-gray-400">{{ t(card.labelKey) }}</p>
				<p class="mt-1 text-xl font-semibold text-gray-900 dark:text-gray-100">{{ card.value }}</p>
			</div>
		</div>

		<p
			v-if="actionError"
			role="alert"
			data-testid="translations-action-error"
			class="mb-4 rounded-xl bg-red-50 dark:bg-red-900/30 p-3 text-sm text-red-700 dark:text-red-400"
		>
			{{ actionError }}
		</p>

		<div
			v-if="loading && !data"
			role="status"
			data-testid="translations-loading"
			class="flex items-center justify-center gap-2 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-12 text-sm text-gray-500 dark:text-gray-400"
		>
			<Icon icon="lucide:loader-circle" class="h-4 w-4 animate-spin" />
			{{ t("admin.translations.loading") }}
		</div>

		<div
			v-else-if="error"
			data-testid="translations-error"
			class="mb-4 flex flex-wrap items-center gap-3 rounded-xl bg-red-50 dark:bg-red-900/30 p-3 text-sm text-red-700 dark:text-red-400"
		>
			<p role="alert">{{ t("admin.translations.loadFailed") }}</p>
			<button
				type="button"
				data-testid="translations-retry"
				class="rounded-lg border border-red-200 dark:border-red-800 px-2 py-1 text-xs font-medium text-red-600 dark:text-red-400 hover:bg-red-100 dark:hover:bg-red-900/30 transition-colors"
				@click="load"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<template v-else-if="data">
			<div
				role="group"
				:aria-label="t('admin.translations.filterLabel')"
				class="mb-4 flex flex-wrap items-center gap-2"
			>
				<button
					v-for="item in filters"
					:key="item.key"
					type="button"
					:data-testid="`translations-filter-${item.key}`"
					:aria-pressed="filter === item.key"
					class="rounded-full px-3 py-1 text-xs font-medium transition-colors"
					:class="
						filter === item.key
							? 'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-900'
							: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-700'
					"
					@click="filter = item.key"
				>
					{{ t(item.labelKey) }} ({{ countForFilter(item.key) }})
				</button>
			</div>

			<div
				v-if="findings.length === 0"
				data-testid="translations-empty"
				class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-12 text-center text-sm text-gray-500 dark:text-gray-400"
			>
				{{ t("admin.translations.empty") }}
			</div>

			<div
				v-else-if="displayedFindings.length === 0"
				data-testid="translations-empty-filter"
				class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-12 text-center text-sm text-gray-500 dark:text-gray-400"
			>
				{{ t("admin.translations.emptyFilter") }}
			</div>

			<div v-else class="space-y-4">
				<article
					v-for="item in displayedFindings"
					:key="item.key"
					data-testid="translation-finding"
					:data-group-key="item.finding.group_key ?? ''"
					class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				>
					<header class="mb-3 flex flex-wrap items-center gap-2">
						<span
							v-for="issue in item.finding.issues"
							:key="issue"
							data-testid="translation-issue"
							class="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
							:class="issueChipClass(issue)"
						>
							{{ issueLabel(issue) }}
						</span>
						<span
							v-if="item.finding.drift_seconds != null && item.finding.issues.includes('drift')"
							class="text-xs text-gray-500 dark:text-gray-400"
						>
							{{ driftLabel(item.finding.drift_seconds) }}
						</span>
						<span
							v-if="item.finding.missing_languages.length > 0"
							class="text-xs text-gray-500 dark:text-gray-400"
						>
							{{
								t("admin.translations.missingLanguages", {
									languages: item.finding.missing_languages.map(languageLabel).join(", "),
								})
							}}
						</span>
						<span
							v-if="item.finding.group_key"
							class="ml-auto font-mono text-[11px] text-gray-400 dark:text-gray-500"
						>
							{{ t("admin.translations.groupKey") }}: {{ item.finding.group_key }}
						</span>
					</header>

					<ul class="divide-y divide-gray-100 dark:divide-gray-700/60">
						<li
							v-for="post in item.finding.posts"
							:key="post.id"
							data-testid="translation-post"
							class="flex flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:justify-between"
						>
							<div class="min-w-0">
								<NuxtLink
									:to="post.editor_path"
									data-testid="translation-post-link"
									class="font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
								>
									{{ post.title }}
								</NuxtLink>
								<p class="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
									<span class="font-mono">{{ post.slug }}</span>
									· {{ languageLabel(post.language) }} · {{ statusLabel(post.status) }}
								</p>
								<p class="mt-0.5 text-xs text-gray-400 dark:text-gray-500">
									{{ t("admin.translations.updatedAt") }}: {{ formatDate(post.updated_at) }} ·
									{{ t("admin.translations.createdAt") }}: {{ formatDate(post.created_at) }}
									<template v-if="post.publish_at">
										· {{ t("admin.translations.publishAt") }}: {{ formatDate(post.publish_at) }}
									</template>
								</p>
							</div>
							<NuxtLink
								:to="post.editor_path"
								data-testid="translation-open-post"
								class="shrink-0 self-start rounded-lg border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
							>
								{{ t("admin.translations.openPost") }}
							</NuxtLink>
						</li>
					</ul>

					<div
						v-if="item.finding.missing_languages.length > 0"
						class="mt-3 flex flex-wrap items-center gap-2 border-t border-gray-100 dark:border-gray-700/60 pt-3"
					>
						<button
							v-for="missing in item.finding.missing_languages"
							:key="missing"
							type="button"
							data-testid="create-translation"
							:disabled="busyGroups.has(item.key)"
							class="rounded-lg bg-blue-50 dark:bg-blue-900/30 px-3 py-1.5 text-xs font-medium text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
							@click="createMissing(item.finding, missing)"
						>
							{{
								busyGroups.has(item.key)
									? t("admin.translations.creating")
									: t("admin.translations.createDraft", { language: languageLabel(missing) })
							}}
						</button>
					</div>
				</article>
			</div>
		</template>
	</div>
</template>
