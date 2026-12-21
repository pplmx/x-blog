<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(
	defineProps<{
		currentPage: number;
		totalPages: number;
		pageLabel: string;
		prevLabel: string;
		nextLabel: string;
		disabled?: boolean;
		variant?: "soft" | "outline" | "comments";
		compact?: boolean;
		pageRoleStatus?: boolean;
		prevTestId?: string;
		nextTestId?: string;
		pageTestId?: string;
	}>(),
	{
		disabled: false,
		variant: "soft",
		compact: false,
		pageRoleStatus: false,
	},
);

const emit = defineEmits<{ change: [page: number] }>();

const buttonClass = computed(() => {
	if (props.compact) {
		return "px-3 py-1 text-xs rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40";
	}
	if (props.variant === "outline") {
		return "rounded-lg border border-gray-200 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-40 disabled:cursor-not-allowed dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800 transition-colors";
	}
	if (props.variant === "comments") {
		return "px-4 py-2 text-sm bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 rounded-lg hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-40 disabled:cursor-not-allowed";
	}
	return "px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors";
});

const pageClass = computed(() =>
	props.compact
		? "text-xs text-gray-500 dark:text-gray-400"
		: "text-sm text-gray-500 dark:text-gray-400",
);

function goTo(page: number) {
	if (props.disabled || page < 1 || page > props.totalPages || page === props.currentPage) return;
	emit("change", page);
}
</script>

<template>
	<div v-if="totalPages > 1" class="flex items-center gap-2">
		<button
			type="button"
			:data-testid="prevTestId"
			:disabled="disabled || currentPage <= 1"
			:class="buttonClass"
			@click="goTo(currentPage - 1)"
		>
			{{ prevLabel }}
		</button>
		<span
			:data-testid="pageTestId"
			:role="pageRoleStatus ? 'status' : undefined"
			:class="pageClass"
		>
			{{ pageLabel }}
		</span>
		<button
			type="button"
			:data-testid="nextTestId"
			:disabled="disabled || currentPage >= totalPages"
			:class="buttonClass"
			@click="goTo(currentPage + 1)"
		>
			{{ nextLabel }}
		</button>
	</div>
</template>
