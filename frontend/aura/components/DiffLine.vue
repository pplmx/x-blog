<script setup lang="ts">
defineProps<{
	line: {
		kind: string;
		old_line?: number | null;
		new_line?: number | null;
		text?: string | null;
	};
}>();
</script>

<template>
	<div
		class="diff-line flex"
		:data-kind="line.kind"
		:class="[
			`diff-${line.kind}`,
			line.kind === 'add'
				? 'bg-green-50 text-green-900 dark:bg-green-900/20 dark:text-green-200'
				: line.kind === 'remove'
					? 'bg-red-50 text-red-900 dark:bg-red-900/20 dark:text-red-200'
					: 'text-gray-600 dark:text-gray-300',
		]"
	>
		<span class="w-9 shrink-0 select-none pr-2 text-right text-gray-400 dark:text-gray-500">
			{{ line.old_line ?? "" }}
		</span>
		<span class="w-9 shrink-0 select-none pr-2 text-right text-gray-400 dark:text-gray-500">
			{{ line.new_line ?? "" }}
		</span>
		<span class="w-4 shrink-0 select-none text-center text-gray-400 dark:text-gray-500">
			{{ line.kind === "add" ? "+" : line.kind === "remove" ? "-" : " " }}
		</span>
		<span class="min-w-0 whitespace-pre-wrap break-words px-1">{{ line.text || " " }}</span>
	</div>
</template>
