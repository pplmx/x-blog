<script setup lang="ts">
import { computed } from "vue";

import type { AdminSearchStats } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ stats: AdminSearchStats }>();
const { t } = useLang();

const topSearches = computed(() => props.stats.top_terms ?? []);
const zeroResultSearches = computed(() => props.stats.zero_result_terms ?? []);
const max = computed(() => Math.max(1, ...topSearches.value.map((s) => s.count)));
function pct(count: number): number {
	return Math.round((count / max.value) * 100);
}
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2">
			<Icon icon="lucide:search" class="w-5 h-5 text-sky-500" />
			{{ t("admin.dashboard.searches.title") }}
		</h3>
		<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
			{{ t("admin.dashboard.searches.note") }}
		</p>

		<div v-if="topSearches.length" class="space-y-3">
			<div v-for="s in topSearches" :key="s.query" class="flex items-center gap-3">
				<span class="text-sm text-gray-800 dark:text-gray-200 w-48 truncate" :title="s.query">
					{{ s.query }}
				</span>
				<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
					<div
						class="bg-sky-500 h-2 rounded-full transition-all"
						:style="{ width: pct(s.count) + '%' }"
					/>
				</div>
				<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{ s.count }}</span>
			</div>
		</div>
		<p v-else class="text-sm text-gray-600 dark:text-gray-300">
			{{ t("admin.dashboard.searches.empty") }}
		</p>

		<div class="mt-5 pt-4 border-t border-gray-100 dark:border-gray-800">
			<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-1">
				{{ t("admin.dashboard.searches.zeroTitle") }}
			</h4>
			<p class="text-xs text-gray-600 dark:text-gray-300 mb-3">
				{{ t("admin.dashboard.searches.zeroNote") }}
			</p>
			<ul v-if="zeroResultSearches.length" class="space-y-2">
				<li
					v-for="s in zeroResultSearches"
					:key="s.query"
					class="flex items-center justify-between gap-3 text-sm"
				>
					<span class="text-gray-800 dark:text-gray-200 truncate" :title="s.query">
						{{ s.query }}
					</span>
					<span class="text-gray-600 dark:text-gray-300 shrink-0">
						{{ t("admin.dashboard.searches.zeroCount", { n: s.zero_count }) }}
					</span>
				</li>
			</ul>
			<p v-else class="text-sm text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.searches.zeroEmpty") }}
			</p>
		</div>
	</div>
</template>
