<script setup lang="ts">
defineProps<{
	title: string;
	note: string;
	loaded: boolean;
	loadFailed: boolean;
	error: boolean;
	errorText: string;
	empty: boolean;
	emptyText: string;
}>();

const emit = defineEmits<{ retry: [] }>();

const { t } = useLang();
</script>

<template>
	<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
		<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
			{{ title }}
		</h2>
		<p class="text-xs text-gray-400 mb-4">{{ note }}</p>

		<p v-if="!loaded" class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500">
			<Icon
				icon="lucide:loader-2"
				class="w-4 h-4 animate-spin"
				aria-hidden="true"
				role="presentation"
			/>
			{{ t("account.loading") }}
		</p>
		<div
			v-else-if="loadFailed"
			class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
		>
			{{ t("account.loadFailed") }}
			<button
				type="button"
				class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
				@click="emit('retry')"
			>
				{{ t("account.retry") }}
			</button>
		</div>
		<p v-else-if="empty" class="text-sm text-gray-500 dark:text-gray-400">
			{{ emptyText }}
		</p>
		<ul v-else class="space-y-3">
			<slot />
		</ul>
		<p v-if="error" aria-live="polite" class="mt-2 text-sm text-red-500 dark:text-red-400">
			{{ errorText }}
		</p>
	</section>
</template>
