<script setup lang="ts">
import { computed } from "vue";

import type { ContentLanguage } from "~~/api/public/posts";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useLang } from "~~/composables/useLang";

const { t } = useLang();
const { language, setLanguage } = useContentLanguageFilter();

const options = computed<Array<{ value: ContentLanguage | undefined; label: string }>>(() => [
	{ value: undefined, label: t("languageFilter.all") },
	{ value: "zh", label: t("languageFilter.zh") },
	{ value: "en", label: t("languageFilter.en") },
]);
</script>

<template>
	<div
		class="inline-flex items-center gap-0.5 rounded-full border border-gray-200 bg-white p-0.5 dark:border-gray-700 dark:bg-gray-900"
		role="group"
		:aria-label="t('languageFilter.label')"
	>
		<button
			v-for="option in options"
			:key="option.value ?? 'all'"
			type="button"
			:aria-pressed="language === option.value"
			class="rounded-full px-3 py-1 text-xs font-medium transition-colors"
			:class="
				language === option.value
					? 'bg-blue-600 text-white shadow-sm'
					: 'text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800'
			"
			@click="setLanguage(option.value)"
		>
			{{ option.label }}
		</button>
	</div>
</template>
