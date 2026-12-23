<script setup lang="ts">
import { computed } from "vue";

import type { AdminCommentActivity } from "~~/api/admin/stats";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ activity: AdminCommentActivity }>();
const { t } = useLang();

const commentMax = computed(() =>
	Math.max(1, ...(props.activity.series.map((d) => d.count) ?? [])),
);
function commentPct(count: number): number {
	return Math.round((count / commentMax.value) * 100);
}
function commentDayShort(iso: string): string {
	const [, m, d] = iso.split("-");
	return `${Number(m)}/${Number(d)}`;
}
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
	>
		<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2">
			<Icon icon="lucide:message-square" class="w-5 h-5 text-emerald-500" />
			{{ t("admin.dashboard.comments.title") }}
			<span class="ml-auto text-sm font-normal text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.comments.total", { n: activity.total }) }}
			</span>
		</h3>
		<div class="flex items-end gap-1 h-24">
			<div
				v-for="point in activity.series"
				:key="point.day"
				class="flex-1 flex items-end justify-center h-full group"
				:title="`${point.day} · ${point.count}`"
			>
				<div
					class="w-full rounded-t bg-gradient-to-t from-emerald-500 to-teal-400 group-hover:from-emerald-600 group-hover:to-teal-500 transition-colors"
					:style="{ height: commentPct(point.count) + '%' }"
				/>
			</div>
		</div>
		<div class="flex justify-between text-[10px] text-gray-600 dark:text-gray-300 mt-1">
			<span>{{ commentDayShort(activity.series[0]?.day ?? "") }}</span>
			<span>{{ commentDayShort(activity.series[activity.series.length - 1]?.day ?? "") }}</span>
		</div>
		<div
			v-if="activity.top_posts.length"
			class="mt-4 pt-4 border-t border-gray-100 dark:border-gray-800"
		>
			<p class="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">
				{{ t("admin.dashboard.comments.topTitle") }}
			</p>
			<ul class="space-y-1">
				<li
					v-for="cp in activity.top_posts"
					:key="cp.id"
					class="flex items-center justify-between gap-3 text-sm"
				>
					<NuxtLink
						:to="`/admin/posts/${cp.id}`"
						class="truncate text-gray-700 dark:text-gray-300 hover:text-blue-600"
					>
						{{ cp.title }}
					</NuxtLink>
					<span class="text-gray-600 dark:text-gray-300 text-xs flex items-center gap-1 shrink-0">
						<Icon icon="lucide:message-square" class="w-3.5 h-3.5" />
						{{ cp.count }}
					</span>
				</li>
			</ul>
		</div>
	</div>
</template>
