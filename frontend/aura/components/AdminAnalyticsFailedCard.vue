<script setup lang="ts">
import { useLang } from "~~/composables/useLang";

defineProps<{
	titleKey: string;
	retryTestId?: string;
}>();

const emit = defineEmits<{ retry: [] }>();

const { t } = useLang();
</script>

<template>
	<div
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
	>
		<div>
			<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
				{{ t(titleKey) }}
			</h3>
			<p class="text-xs text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.analyticsFailed") }}
			</p>
		</div>
		<button
			type="button"
			:data-testid="retryTestId"
			class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
			@click="emit('retry')"
		>
			{{ t("common.action.retry") }}
		</button>
	</div>
</template>
