<script setup lang="ts">
import { computed } from "vue";

import type { TaxonomyAdminItem } from "~~/composables/useAdminTaxonomy";

const props = defineProps<{
	source: TaxonomyAdminItem | null;
	targetId: number | null;
	targetOptions: TaxonomyAdminItem[];
	selectedTarget: TaxonomyAdminItem | null;
	error: string | null;
	processing: boolean;
	namespace: "admin.categories" | "admin.tags";
}>();

const emit = defineEmits<{
	"change-target": [id: number | null];
	close: [];
	confirm: [];
}>();

const { t } = useLang();

const titleId = computed(() =>
	props.namespace === "admin.categories" ? "category-merge-title" : "tag-merge-title",
);

function onTargetChange(event: Event) {
	const raw = (event.target as HTMLSelectElement).value;
	emit("change-target", raw ? Number(raw) : null);
}
</script>

<template>
	<div
		v-if="source"
		class="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4"
		@click.self="emit('close')"
	>
		<div
			role="dialog"
			aria-modal="true"
			:aria-labelledby="titleId"
			data-testid="taxonomy-merge-dialog"
			class="w-full max-w-md rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800 p-6 shadow-xl"
		>
			<h2 :id="titleId" class="text-lg font-medium text-gray-900 dark:text-gray-100 mb-4">
				{{ t(`${namespace}.mergeTitle`) }}
			</h2>
			<label class="block text-sm text-gray-600 dark:text-gray-400 mb-4">
				<span class="block mb-1">{{ t(`${namespace}.mergeTargetLabel`) }}</span>
				<select
					:value="targetId ?? ''"
					data-testid="taxonomy-merge-target"
					:disabled="processing"
					class="w-full px-3 py-2 rounded-xl border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
					@change="onTargetChange"
				>
					<option value="">{{ t(`${namespace}.mergeTargetPlaceholder`) }}</option>
					<option v-for="option in targetOptions" :key="option.id" :value="option.id">
						{{ option.name }}
					</option>
				</select>
			</label>
			<p
				v-if="selectedTarget"
				data-testid="taxonomy-merge-impact"
				class="mb-4 text-sm text-amber-700 dark:text-amber-300"
			>
				{{
					t(`${namespace}.mergeImpact`, {
						source: source.name,
						source_posts: source.post_count ?? 0,
						target: selectedTarget.name,
						target_posts: selectedTarget.post_count ?? 0,
					})
				}}
			</p>
			<div
				v-if="error"
				role="alert"
				data-testid="taxonomy-merge-error"
				class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
			>
				{{ error }}
			</div>
			<div class="flex justify-end gap-2">
				<button
					type="button"
					:disabled="processing"
					class="px-4 py-2 text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800 rounded-lg transition-colors"
					@click="emit('close')"
				>
					{{ t(`${namespace}.cancel`) }}
				</button>
				<button
					type="button"
					data-testid="taxonomy-merge-confirm"
					:disabled="!targetId || processing"
					class="px-4 py-2 text-sm bg-amber-500 text-white rounded-lg font-medium hover:bg-amber-600 disabled:opacity-50 transition-colors"
					@click="emit('confirm')"
				>
					<Icon
						v-if="processing"
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin inline-block mr-1.5"
						aria-hidden="true"
						role="presentation"
					/>
					{{ processing ? t(`${namespace}.merging`) : t(`${namespace}.mergeConfirm`) }}
				</button>
			</div>
		</div>
	</div>
</template>
