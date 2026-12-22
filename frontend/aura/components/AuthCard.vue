<script setup lang="ts">
withDefaults(
	defineProps<{
		icon: string;
		title: string;
		subtitle?: string;
		headerMargin?: "mb-6" | "mb-8";
	}>(),
	{
		subtitle: undefined,
		headerMargin: "mb-8",
	},
);
</script>

<template>
	<div class="max-w-md mx-auto px-4 py-12">
		<div
			class="bg-white dark:bg-gray-800 rounded-2xl shadow-xl border border-gray-100 dark:border-gray-700 p-8"
		>
			<div class="text-center" :class="headerMargin">
				<div
					class="w-16 h-16 rounded-full bg-gradient-to-r from-blue-500 to-indigo-500 flex items-center justify-center mx-auto mb-4"
				>
					<Icon :icon="icon" class="w-8 h-8 text-white" />
				</div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ title }}
				</h1>
				<p v-if="subtitle" class="text-sm text-gray-500 dark:text-gray-400 mt-1">
					{{ subtitle }}
				</p>
			</div>
			<slot />
		</div>
	</div>
</template>
