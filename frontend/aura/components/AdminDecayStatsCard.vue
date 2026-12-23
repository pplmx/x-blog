<script setup lang="ts">
import type { AdminDecayStats } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

defineProps<{ stats: AdminDecayStats }>();
const { t } = useLang();
</script>

<template>
	<div
		data-testid="decay-card"
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2">
			<Icon icon="lucide:trending-down" class="w-5 h-5 text-rose-500" />
			{{ t("admin.dashboard.decay.title") }}
		</h3>
		<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
			{{ t("admin.dashboard.decay.note") }}
		</p>
		<div class="grid grid-cols-1 md:grid-cols-2 gap-6">
			<div>
				<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-2">
					{{ t("admin.dashboard.decay.decliningTitle") }}
				</h4>
				<div v-if="stats.declining.length" class="space-y-2">
					<div
						v-for="item in stats.declining"
						:key="item.id"
						class="flex items-center justify-between gap-3"
					>
						<NuxtLink
							:to="`/admin/posts/${item.id}`"
							class="text-sm text-blue-600 dark:text-blue-400 hover:underline truncate"
						>
							{{ item.title }}
						</NuxtLink>
						<span class="text-xs text-rose-600 dark:text-rose-400 shrink-0">
							{{ t("admin.dashboard.decay.changePct", { n: item.change_pct }) }} ·
							{{
								t("admin.dashboard.decay.viewsTransition", {
									recent: item.recent_views,
									previous: item.previous_views,
								})
							}}
						</span>
					</div>
				</div>
				<p v-else class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.decay.empty") }}
				</p>
			</div>
			<div>
				<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-2">
					{{ t("admin.dashboard.decay.staleTitle") }}
				</h4>
				<div v-if="stats.stale.length" class="space-y-2">
					<div
						v-for="item in stats.stale"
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
								t("admin.dashboard.decay.staleMeta", {
									days: item.days_since_update,
									views: item.views,
								})
							}}
						</span>
					</div>
				</div>
				<p v-else class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.decay.empty") }}
				</p>
			</div>
		</div>
	</div>
</template>
