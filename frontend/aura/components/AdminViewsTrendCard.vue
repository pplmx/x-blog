<script setup lang="ts">
import { computed } from "vue";

import type { AdminViewsTrend } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ trend: AdminViewsTrend }>();
const { t } = useLang();

const trendMax = computed(() => Math.max(1, ...(props.trend.series.map((s) => s.views) ?? [])));
function trendPct(views: number): number {
	return Math.round((views / trendMax.value) * 100);
}
function trendDayShort(iso: string): string {
	// "2026-08-22" → "8/22" (locale-agnostic compact axis label).
	const [, m, d] = iso.split("-");
	return `${Number(m)}/${Number(d)}`;
}
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2">
			<Icon icon="lucide:trending-up" class="w-5 h-5 text-blue-500" />
			{{ t("admin.dashboard.trend.title") }}
			<span class="ml-auto text-sm font-normal text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.trend.total", { n: trend.total }) }}
			</span>
		</h3>
		<div class="flex items-end gap-1 h-24">
			<div
				v-for="point in trend.series"
				:key="point.day"
				class="flex-1 flex items-end justify-center h-full group"
				:title="`${point.day} · ${point.views}`"
			>
				<div
					class="w-full rounded-t bg-gradient-to-t from-blue-500 to-indigo-400 group-hover:from-blue-600 group-hover:to-indigo-500 transition-colors"
					:style="{ height: trendPct(point.views) + '%' }"
				/>
			</div>
		</div>
		<div class="flex justify-between text-[10px] text-gray-600 dark:text-gray-300 mt-1">
			<span>{{ trendDayShort(trend.series[0]?.day ?? "") }}</span>
			<span>{{ trendDayShort(trend.series[trend.series.length - 1]?.day ?? "") }}</span>
		</div>
		<div
			v-if="trend.top_posts.length"
			class="mt-4 pt-4 border-t border-gray-100 dark:border-gray-800"
		>
			<p class="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">
				{{ t("admin.dashboard.trend.topTitle") }}
			</p>
			<ul class="space-y-1">
				<li
					v-for="tp in trend.top_posts"
					:key="tp.id"
					class="flex items-center justify-between gap-3 text-sm"
				>
					<NuxtLink
						:to="`/admin/posts/${tp.id}`"
						class="truncate text-gray-700 dark:text-gray-300 hover:text-blue-600"
					>
						{{ tp.title }}
					</NuxtLink>
					<span class="text-gray-600 dark:text-gray-300 text-xs flex items-center gap-1 shrink-0">
						<Icon icon="lucide:eye" class="w-3.5 h-3.5" />
						{{ tp.views }}
					</span>
				</li>
			</ul>
		</div>
	</div>
</template>
