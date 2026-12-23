<script setup lang="ts">
import { computed } from "vue";

import type { AdminFeedbackStats } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ stats: AdminFeedbackStats }>();
const { t } = useLang();

const feedbackHelpfulRate = computed(() => {
	const total = props.stats.total_votes ?? 0;
	return total > 0 ? Math.round(((props.stats.helpful_count ?? 0) / total) * 100) : 0;
});
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2">
			<Icon icon="lucide:thumbs-up" class="w-5 h-5 text-indigo-500" />
			{{ t("admin.dashboard.feedback.title") }}
		</h3>
		<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
			{{ t("admin.dashboard.feedback.note") }}
		</p>
		<div
			v-if="stats.total_votes > 0"
			class="flex flex-wrap items-center gap-4 mb-4 text-sm text-gray-700 dark:text-gray-300"
		>
			<span class="font-semibold text-gray-900 dark:text-gray-100">
				{{ t("admin.dashboard.feedback.rate", { n: feedbackHelpfulRate }) }}
			</span>
			<span>
				{{
					t("admin.dashboard.feedback.counts", {
						helpful: stats.helpful_count,
						unhelpful: stats.unhelpful_count,
					})
				}}
			</span>
		</div>
		<div v-if="stats.low_rated.length" class="space-y-3">
			<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200">
				{{ t("admin.dashboard.feedback.lowRated") }}
			</h4>
			<div
				v-for="item in stats.low_rated"
				:key="item.id"
				class="flex items-center justify-between gap-3"
			>
				<NuxtLink
					:to="`/admin/posts/${item.id}`"
					class="text-sm text-blue-600 dark:text-blue-400 hover:underline truncate"
				>
					{{ item.title }}
				</NuxtLink>
				<span class="text-xs text-gray-600 dark:text-gray-300 shrink-0">
					{{
						t("admin.dashboard.feedback.voteCounts", {
							helpful: item.helpful_count,
							unhelpful: item.unhelpful_count,
						})
					}}
				</span>
			</div>
		</div>
		<p v-else class="text-sm text-gray-600 dark:text-gray-300">
			{{ t("admin.dashboard.feedback.empty") }}
		</p>
	</div>
</template>
