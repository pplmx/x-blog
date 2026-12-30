<script setup lang="ts">
import { computed, ref } from "vue";

import type { PostForm } from "~~/api/admin/posts";
import { useLang } from "~~/composables/useLang";

const form = defineModel<PostForm>({ required: true });

const props = defineProps<{
	categories: Array<{ id: number; name: string }>;
	tags: Array<{ id: number; name: string }>;
	series: Array<{ id: number; title: string; slug: string }>;
	authorOptions: Array<{ id: number; label: string }>;
	authorsError?: unknown;
	refreshAuthors: () => unknown;
}>();

const { t } = useLang();

const tagSearch = ref("");
// <input type="number"> v-model yields "" for an empty field (even with
// `.number`); normalize back to 0 so the payload stays numeric.
const seriesOrder = computed<number | "">({
	get: () => form.value.series_order ?? 0,
	set: (value) => {
		form.value.series_order = value === "" ? 0 : Number(value);
	},
});
const visibleEditorTags = computed(() => {
	const q = tagSearch.value.trim().toLowerCase();
	if (!q) return props.tags;
	return props.tags.filter((tag) => tag.name.toLowerCase().includes(q));
});

function toggleTag(tagId: number) {
	const current = form.value.tag_ids || [];
	if (current.includes(tagId)) {
		form.value.tag_ids = current.filter((id) => id !== tagId);
	} else {
		form.value.tag_ids = [...current, tagId];
	}
}
</script>

<template>
	<div class="grid gap-4 sm:grid-cols-2">
		<div
			class="bg-gradient-to-br from-amber-50 dark:from-amber-900/20 to-white dark:to-gray-900 border border-amber-100 dark:border-amber-900/30 rounded-2xl p-5"
		>
			<label
				for="post-author"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
			>
				<Icon icon="lucide:user" class="w-4 h-4 text-amber-500" />
				{{ t("admin.postEdit.author") }}
			</label>
			<select
				id="post-author"
				v-model="form.author_id"
				class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm disabled:opacity-50 disabled:cursor-not-allowed focus:ring-2 focus:ring-amber-500 focus:border-transparent transition-all"
				:disabled="!!authorsError || !authorOptions.length"
			>
				<!-- Only pen-named admins are assignable (the only public writers);
                 "me" is always the default. -->
				<option v-for="a in authorOptions" :key="a.id" :value="a.id">
					{{ a.label }}
				</option>
			</select>
			<button
				v-if="authorsError"
				type="button"
				class="mt-2 text-xs text-red-500 hover:underline"
				@click="refreshAuthors()"
			>
				{{ t("admin.postEdit.authorLoadFailed") }}
			</button>
			<p v-else class="mt-1.5 text-xs text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.authorHint") }}
			</p>
		</div>

		<div
			class="bg-gradient-to-br from-purple-50 dark:from-purple-900/20 to-white dark:to-gray-900 border border-purple-100 dark:border-purple-900/30 rounded-2xl p-5"
		>
			<label
				for="post-category"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
			>
				<Icon icon="lucide:folder" class="w-4 h-4 text-purple-500" />
				{{ t("admin.postEdit.category") }}
			</label>
			<select
				id="post-category"
				v-model="form.category_id"
				class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
			>
				<option :value="undefined">{{ t("admin.postEdit.selectCategory") }}</option>
				<option v-for="cat in categories" :key="cat.id" :value="cat.id">
					{{ cat.name }}
				</option>
			</select>
		</div>

		<div
			class="bg-gradient-to-br from-pink-50 dark:from-pink-900/20 to-white dark:to-gray-900 border border-pink-100 dark:border-pink-900/30 rounded-2xl p-5"
		>
			<!-- Section heading for the tag multi-select; the per-tag labels
               below are the accessible names for the checkboxes, so this
               heading stays a plain <p>, not a <label> with no target. -->
			<p
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
			>
				<Icon icon="lucide:tag" class="w-4 h-4 text-pink-500" />
				{{ t("admin.postEdit.tags") }}
			</p>
			<div v-if="tags.length > 0">
				<div class="relative mb-2">
					<Icon
						icon="lucide:search"
						class="absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-gray-400"
					/>
					<input
						v-model="tagSearch"
						type="text"
						:placeholder="t('admin.postEdit.searchTags')"
						:aria-label="t('admin.postEdit.searchTags')"
						class="w-full pl-8 pr-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 focus:ring-2 focus:ring-pink-500 focus:border-transparent transition-all"
					/>
				</div>
				<div
					v-if="visibleEditorTags.length === 0"
					class="text-sm text-gray-600 dark:text-gray-300 mb-2"
				>
					{{ t("admin.postEdit.noMatchingTags") }}
				</div>
				<div v-else class="flex flex-wrap gap-2 max-h-32 overflow-y-auto">
					<label
						v-for="tag in visibleEditorTags"
						:key="tag.id"
						class="flex items-center gap-1.5 px-3 py-1.5 rounded-full text-sm cursor-pointer transition-all"
						:class="
							form.tag_ids?.includes(tag.id)
								? 'bg-gradient-to-r from-pink-500 to-rose-500 text-white shadow-md'
								: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400 hover:bg-pink-100 dark:hover:bg-pink-900/50'
						"
					>
						<input
							type="checkbox"
							class="sr-only"
							:checked="form.tag_ids?.includes(tag.id) ?? false"
							@change="toggleTag(tag.id)"
						/>
						#{{ tag.name }}
					</label>
				</div>
			</div>
			<p v-else class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.noTags") }}
			</p>
		</div>

		<div
			class="bg-gradient-to-br from-indigo-50 dark:from-indigo-900/20 to-white dark:to-gray-900 border border-indigo-100 dark:border-indigo-900/30 rounded-2xl p-5"
		>
			<label
				for="post-series"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3"
			>
				<Icon icon="lucide:layers" class="w-4 h-4 text-indigo-500" />
				{{ t("admin.postEdit.series") }}
			</label>
			<div class="space-y-3">
				<select
					id="post-series"
					v-model="form.series_id"
					class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-transparent transition-all"
				>
					<option :value="undefined">{{ t("admin.postEdit.seriesNone") }}</option>
					<option v-for="s in series" :key="s.id" :value="s.id">
						{{ s.title }}
					</option>
				</select>
				<!-- series_order is only meaningful inside a series; when the admin
                 clears the membership, drop the order back to 0 so a standalone
                 post never carries a stray position -->
				<div class="flex items-center gap-3">
					<label for="post-series-order" class="text-sm text-gray-600 dark:text-gray-400 shrink-0">
						{{ t("admin.postEdit.seriesOrder") }}
					</label>
					<input
						id="post-series-order"
						v-model.number="seriesOrder"
						type="number"
						min="0"
						:disabled="!form.series_id"
						class="w-28 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2.5 text-sm disabled:opacity-50 disabled:cursor-not-allowed focus:ring-2 focus:ring-indigo-500 focus:border-transparent transition-all"
					/>
				</div>
			</div>
		</div>
	</div>
</template>
