<script setup lang="ts">
import { computed } from "vue";

const props = defineProps<{
	audioUrl: string;
	transcript?: string | null;
	durationSeconds?: number | null;
}>();

const { t } = useLang();

const durationLabel = computed(() => {
	const total = props.durationSeconds;
	if (!total || total <= 0) return "";
	const hours = Math.floor(total / 3600);
	const minutes = Math.floor((total % 3600) / 60);
	const seconds = Math.floor(total % 60);
	return hours > 0
		? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
		: `${minutes}:${String(seconds).padStart(2, "0")}`;
});
</script>

<template>
	<section
		data-testid="post-audio"
		class="my-8 rounded-2xl border border-gray-100 bg-gray-50/70 p-5 sm:p-6 dark:border-gray-800 dark:bg-gray-900/40"
	>
		<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
			<h2 class="flex items-center gap-2 text-sm font-semibold text-gray-900 dark:text-gray-100">
				<Icon icon="lucide:headphones" class="h-4 w-4 text-blue-600 dark:text-blue-400" />
				{{ t("post.audio.title") }}
				<span
					v-if="durationLabel"
					data-testid="post-audio-duration"
					class="text-xs font-normal text-gray-500 dark:text-gray-400"
				>
					{{ durationLabel }}
				</span>
			</h2>
			<a
				href="/rss/podcast.xml"
				type="application/rss+xml"
				class="inline-flex items-center gap-1.5 text-xs text-gray-500 transition-colors hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
				:title="t('post.audio.podcast')"
			>
				<Icon icon="lucide:rss" class="h-3.5 w-3.5" />
				{{ t("post.audio.podcast") }}
			</a>
		</div>
		<audio
			controls
			preload="metadata"
			:src="audioUrl"
			class="w-full"
			:aria-label="t('post.audio.playerLabel')"
		></audio>
		<details
			v-if="transcript"
			data-testid="post-audio-transcript"
			class="mt-4 rounded-xl border border-gray-200 bg-white/80 p-3 dark:border-gray-700 dark:bg-gray-900/60"
		>
			<summary class="cursor-pointer text-sm font-medium text-gray-700 dark:text-gray-200">
				{{ t("post.audio.transcript") }}
			</summary>
			<div class="prose-config mt-3 text-sm">
				<MarkdownContent :content="transcript" />
			</div>
		</details>
	</section>
</template>
