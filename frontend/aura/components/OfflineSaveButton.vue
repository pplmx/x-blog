<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import { useOfflinePosts } from "~~/composables/useOfflinePosts";

const props = withDefaults(
	defineProps<{
		slug: string;
		title: string;
		disabled?: boolean;
	}>(),
	{ disabled: false },
);

const { t } = useLang();
const { isSaved, isAvailable, isPending, savePost, removePost, refreshPostAvailability } =
	useOfflinePosts();
const error = ref<string | null>(null);

const saved = computed(() => isSaved(props.slug));
const available = computed(() => isAvailable(props.slug));
const pending = computed(() => isPending(props.slug));

onMounted(() => {
	void refreshPostAvailability(props.slug);
});
watch(
	() => props.slug,
	(slug) => {
		error.value = null;
		void refreshPostAvailability(slug);
	},
);

const label = computed(() => {
	if (pending.value) return t("components.offlineSave.saving");
	if (saved.value && available.value) return t("components.offlineSave.saved");
	if (saved.value) return t("components.offlineSave.resave");
	return t("components.offlineSave.save");
});

const title = computed(() => {
	if (pending.value) return t("components.offlineSave.saving");
	if (saved.value && available.value) return t("components.offlineSave.savedTitle");
	if (saved.value) return t("components.offlineSave.resaveTitle");
	return t("components.offlineSave.saveTitle");
});

async function handleClick() {
	if (props.disabled || pending.value) return;
	error.value = null;
	if (saved.value && available.value) {
		await removePost(props.slug);
		return;
	}
	const ok = await savePost({ slug: props.slug, title: props.title });
	if (!ok) error.value = t("components.offlineSave.failed");
}
</script>

<template>
	<span class="inline-flex flex-wrap items-center gap-2">
		<button
			type="button"
			data-testid="offline-save-button"
			:title="title"
			:aria-label="label"
			:aria-pressed="saved && available ? 'true' : 'false'"
			:aria-busy="pending ? 'true' : 'false'"
			:disabled="disabled || pending"
			class="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl text-sm font-medium border transition-all duration-200 disabled:opacity-60 disabled:cursor-not-allowed"
			:class="
				saved && available
					? 'border-sky-200 dark:border-sky-800 bg-sky-50 dark:bg-sky-900/20 text-sky-700 dark:text-sky-300'
					: 'border-gray-200 dark:border-gray-700 text-gray-500 dark:text-gray-400 hover:bg-sky-50 dark:hover:bg-sky-900/20 hover:text-sky-600 dark:hover:text-sky-300 hover:border-sky-200 dark:hover:border-sky-800'
			"
			@click.stop="handleClick"
		>
			<Icon
				:icon="
					pending
						? 'lucide:loader-2'
						: saved && available
							? 'lucide:wifi-off'
							: saved
								? 'lucide:refresh-cw'
								: 'lucide:download'
				"
				class="w-4 h-4"
				:class="{ 'animate-spin': pending }"
			/>
			{{ label }}
		</button>
		<span v-if="error" role="alert" class="text-xs text-red-600 dark:text-red-400">{{
			error
		}}</span>
	</span>
</template>
