<script setup lang="ts">
withDefaults(
	defineProps<{
		actionError?: string | null;
		mergeSuccess?: string | null;
	}>(),
	{
		actionError: null,
		mergeSuccess: null,
	},
);
</script>

<template>
	<div
		v-if="actionError"
		role="alert"
		class="mb-6 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
	>
		{{ actionError }}
	</div>
	<div
		v-if="mergeSuccess"
		role="status"
		data-testid="taxonomy-merge-success"
		class="mb-6 px-4 py-3 rounded-xl border border-green-200 dark:border-green-800 bg-green-50 dark:bg-green-900/20 text-sm text-green-700 dark:text-green-300"
	>
		{{ mergeSuccess }}
	</div>
</template>
