<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import { submitPostFeedback } from "~~/api/public/posts";
import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";

const props = withDefaults(
	defineProps<{
		slug: string;
		initialHelpful: number;
		initialUnhelpful: number;
		disabled?: boolean;
	}>(),
	{ disabled: false },
);

type Vote = "helpful" | "unhelpful";

const STORAGE_PREFIX = "xblog_post_feedback:";
const { t } = useLang();

const helpfulCount = ref(props.initialHelpful);
const unhelpfulCount = ref(props.initialUnhelpful);
const voted = ref<Vote | null>(null);
const submitting = ref(false);
const error = ref<string | null>(null);

function storageKey(slug: string): string {
	return `${STORAGE_PREFIX}${slug}`;
}

function readVote(slug: string): Vote | null {
	const value = readStoredValue(storageKey(slug));
	return value === "helpful" || value === "unhelpful" ? value : null;
}

onMounted(() => {
	// Read after hydration so SSR output stays deterministic and never differs
	// from the client's first render.
	voted.value = readVote(props.slug);
});

watch(
	() => props.slug,
	() => {
		helpfulCount.value = props.initialHelpful;
		unhelpfulCount.value = props.initialUnhelpful;
		voted.value = readVote(props.slug);
		error.value = null;
	},
);

watch(
	() => [props.initialHelpful, props.initialUnhelpful] as const,
	([helpful, unhelpful]) => {
		if (voted.value || submitting.value) return;
		helpfulCount.value = helpful;
		unhelpfulCount.value = unhelpful;
	},
);

async function vote(helpful: boolean): Promise<void> {
	if (props.disabled || submitting.value || voted.value) return;
	const choice: Vote = helpful ? "helpful" : "unhelpful";
	error.value = null;
	submitting.value = true;
	try {
		const result = await submitPostFeedback(props.slug, helpful);
		helpfulCount.value = result.helpful_count;
		unhelpfulCount.value = result.unhelpful_count;
		voted.value = choice;
		writeStoredValue(storageKey(props.slug), choice);
	} catch {
		error.value = t("post.feedback.failed");
	} finally {
		submitting.value = false;
	}
}
</script>

<template>
	<section
		data-testid="post-feedback"
		class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800"
		:class="{ 'opacity-60': disabled }"
	>
		<p class="text-sm font-medium text-gray-800 dark:text-gray-200">
			{{ t("post.feedback.prompt") }}
		</p>
		<div class="mt-3 flex flex-wrap items-center gap-3">
			<button
				type="button"
				data-testid="post-feedback-helpful"
				:aria-pressed="voted === 'helpful' ? 'true' : 'false'"
				:disabled="disabled || submitting || voted !== null"
				class="inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed"
				:class="
					voted === 'helpful'
						? 'border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-900/20 text-emerald-700 dark:text-emerald-300'
						: 'border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-emerald-50 dark:hover:bg-emerald-900/20 hover:text-emerald-700 dark:hover:text-emerald-300'
				"
				@click="vote(true)"
			>
				<Icon icon="lucide:thumbs-up" class="w-4 h-4" />
				{{ t("post.feedback.helpful") }}
				<span class="tabular-nums">{{ helpfulCount }}</span>
			</button>
			<button
				type="button"
				data-testid="post-feedback-unhelpful"
				:aria-pressed="voted === 'unhelpful' ? 'true' : 'false'"
				:disabled="disabled || submitting || voted !== null"
				class="inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed"
				:class="
					voted === 'unhelpful'
						? 'border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 text-amber-700 dark:text-amber-300'
						: 'border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-amber-50 dark:hover:bg-amber-900/20 hover:text-amber-700 dark:hover:text-amber-300'
				"
				@click="vote(false)"
			>
				<Icon icon="lucide:thumbs-down" class="w-4 h-4" />
				{{ t("post.feedback.unhelpful") }}
				<span class="tabular-nums">{{ unhelpfulCount }}</span>
			</button>
			<span
				v-if="voted"
				role="status"
				data-testid="post-feedback-thanks"
				class="text-xs text-gray-500 dark:text-gray-400"
			>
				{{ t("post.feedback.thanks") }}
			</span>
		</div>
		<p v-if="error" role="alert" class="mt-2 text-xs text-red-600 dark:text-red-400">
			{{ error }}
		</p>
	</section>
</template>
