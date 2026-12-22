<script setup lang="ts">
import type { ExternalReference } from "~~/utils/references";

defineProps<{
	references: ExternalReference[];
}>();

const { t } = useLang();
</script>

<template>
	<section
		v-if="references.length"
		data-testid="post-references"
		class="mt-10 pt-6 border-t border-gray-100 dark:border-gray-800"
		:aria-label="t('post.references.title')"
	>
		<h2 class="text-base font-semibold text-gray-900 dark:text-gray-100 flex items-center gap-2">
			<Icon icon="lucide:external-link" class="w-4 h-4 text-gray-500" />
			{{ t("post.references.title") }}
		</h2>
		<ol class="mt-3 space-y-2 text-sm">
			<li
				v-for="(reference, index) in references"
				:key="reference.href"
				class="flex flex-wrap items-baseline gap-x-2 gap-y-1"
			>
				<span class="text-gray-500 dark:text-gray-400 tabular-nums text-xs">{{ index + 1 }}.</span>
				<a
					data-testid="post-reference-link"
					:href="reference.href"
					target="_blank"
					rel="noopener noreferrer nofollow"
					class="text-blue-600 dark:text-blue-400 hover:underline break-words"
				>
					{{ reference.label }}
				</a>
				<span class="text-xs text-gray-500 dark:text-gray-400">{{ reference.host }}</span>
			</li>
		</ol>
	</section>
</template>
