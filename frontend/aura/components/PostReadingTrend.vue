<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { getAdminPostViewsTrend, type PostViewsTrend } from "~~/api/admin/posts";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{ postId: number | null }>();

const { t } = useLang();

const viewsTrend = ref<PostViewsTrend | null>(null);
const viewsTrendFailed = ref(false);
const latestRequest = useLatestRequest();

async function loadViewsTrend() {
	const id = props.postId;
	const token = latestRequest.start();
	if (id == null) {
		viewsTrend.value = null;
		viewsTrendFailed.value = false;
		return;
	}
	viewsTrendFailed.value = false;
	try {
		const trend = await getAdminPostViewsTrend(id, 30);
		if (!latestRequest.isCurrent(token)) return;
		viewsTrend.value = trend;
	} catch {
		if (!latestRequest.isCurrent(token)) return;
		viewsTrend.value = null;
		viewsTrendFailed.value = true;
	}
}

watch(
	() => props.postId,
	() => void loadViewsTrend(),
	{ immediate: true },
);

const trendMax = computed(() =>
	Math.max(1, ...(viewsTrend.value?.series.map((d) => d.views) ?? [])),
);
</script>

<template>
	<div v-if="postId" class="mt-6 border border-gray-200 dark:border-gray-700 rounded-xl p-4">
		<template v-if="viewsTrend && !viewsTrendFailed">
			<div class="flex items-baseline justify-between mb-2">
				<span class="text-sm font-medium text-gray-900 dark:text-gray-100">
					{{ t("admin.postEdit.readingTrend.title") }}
				</span>
				<span class="text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.postEdit.readingTrend.total", { total: viewsTrend.total }) }}
				</span>
			</div>
			<div class="flex items-end gap-[2px] h-12" aria-hidden="true">
				<div
					v-for="point in viewsTrend.series"
					:key="point.day"
					class="flex-1 rounded-sm bg-blue-500/70 dark:bg-blue-400/60"
					:title="`${point.day}: ${point.views}`"
					:style="{ height: `${Math.max(2, (point.views / trendMax) * 100)}%` }"
				/>
			</div>
			<p class="mt-1 text-[10px] text-gray-600 dark:text-gray-300">
				{{ t("admin.postEdit.readingTrend.hint") }}
			</p>
		</template>
		<div v-else-if="viewsTrendFailed" class="flex items-center justify-between">
			<span class="text-sm text-red-600 dark:text-red-400">
				{{ t("admin.postEdit.readingTrend.failed") }}
			</span>
			<button
				type="button"
				class="text-xs text-blue-600 dark:text-blue-400 hover:underline"
				@click="loadViewsTrend"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>
	</div>
</template>
