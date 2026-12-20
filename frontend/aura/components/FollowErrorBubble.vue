<script setup lang="ts">
/** Shared transient failure bubble for inline follow/block controls. */
defineProps<{
	message: string;
}>();
</script>

<template>
	<span
		v-if="message"
		role="status"
		aria-live="polite"
		class="absolute top-full left-1/2 z-10 mt-1.5 -translate-x-1/2 whitespace-nowrap pointer-events-none rounded-md border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/40 px-2 py-0.5 text-[10px] font-medium text-red-600 dark:text-red-400 shadow-sm"
	>
		{{ message }}
	</span>
</template>
