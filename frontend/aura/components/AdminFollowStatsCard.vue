<script setup lang="ts">
import { computed } from "vue";

import type { AdminFollowStats } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ stats: AdminFollowStats }>();
const { t } = useLang();

const max = computed(() =>
	Math.max(
		1,
		...(props.stats.top_series.map((s) => s.count) ?? []),
		...(props.stats.top_categories.map((c) => c.count) ?? []),
	),
);
function pct(count: number): number {
	return Math.round((count / max.value) * 100);
}
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2">
			<Icon icon="lucide:heart" class="w-5 h-5 text-rose-500" />
			{{ t("admin.dashboard.follows.title") }}
		</h3>
		<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
			{{ t("admin.dashboard.follows.note") }}
		</p>

		<div class="grid gap-4 sm:grid-cols-2 mb-4">
			<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
				<div class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ stats.total_series_follows }}
				</div>
				<div class="text-xs text-gray-600 dark:text-gray-300 mt-1">
					{{ t("admin.dashboard.follows.totalSeries") }}
				</div>
			</div>
			<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
				<div class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ stats.total_category_follows }}
				</div>
				<div class="text-xs text-gray-600 dark:text-gray-300 mt-1">
					{{ t("admin.dashboard.follows.totalCategories") }}
				</div>
			</div>
		</div>

		<div class="grid gap-6 lg:grid-cols-2">
			<div>
				<h4 class="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">
					{{ t("admin.dashboard.follows.topSeries") }}
				</h4>
				<div v-if="stats.top_series.length" class="space-y-3">
					<div v-for="s in stats.top_series" :key="s.id" class="flex items-center gap-3">
						<span class="text-sm text-gray-800 dark:text-gray-200 w-32 truncate" :title="s.title">
							{{ s.title }}
						</span>
						<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
							<div
								class="bg-rose-500 h-2 rounded-full transition-all"
								:style="{ width: pct(s.count) + '%' }"
							/>
						</div>
						<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{
							s.count
						}}</span>
					</div>
				</div>
				<p v-else class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.follows.emptySeries") }}
				</p>
			</div>
			<div>
				<h4 class="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">
					{{ t("admin.dashboard.follows.topCategories") }}
				</h4>
				<div v-if="stats.top_categories.length" class="space-y-3">
					<div v-for="c in stats.top_categories" :key="c.id" class="flex items-center gap-3">
						<span class="text-sm text-gray-800 dark:text-gray-200 w-32 truncate">{{ c.name }}</span>
						<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
							<div
								class="bg-rose-500 h-2 rounded-full transition-all"
								:style="{ width: pct(c.count) + '%' }"
							/>
						</div>
						<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{
							c.count
						}}</span>
					</div>
				</div>
				<p v-else class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.follows.emptyCategories") }}
				</p>
			</div>
		</div>
	</div>
</template>
