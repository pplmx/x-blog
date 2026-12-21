<script setup lang="ts">
const props = withDefaults(
	defineProps<{
		loading: boolean;
		label: string;
		loadingLabel: string;
		errorText?: string;
		retryOnError?: boolean;
	}>(),
	{
		errorText: undefined,
		retryOnError: false,
	},
);

const emit = defineEmits<{ click: [] }>();

const { t } = useLang();
</script>

<template>
	<div class="mt-6 flex flex-col items-center gap-2">
		<button
			type="button"
			:disabled="loading"
			class="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
			@click="emit('click')"
		>
			<Icon
				v-if="props.loading"
				icon="lucide:loader-2"
				class="w-4 h-4 animate-spin"
				aria-hidden="true"
				role="presentation"
			/>
			{{ loading ? loadingLabel : retryOnError && errorText ? t("common.action.retry") : label }}
		</button>
		<p v-if="errorText" class="text-sm text-red-600 dark:text-red-400">
			{{ errorText }}
		</p>
	</div>
</template>
