<script setup lang="ts">
import { ref } from "vue";

import { generateAISummary, type PostForm } from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import { useLang } from "~~/composables/useLang";
import { generateSlug } from "~~/utils/slug";

const form = defineModel<PostForm>({ required: true });

const props = defineProps<{
	isNew: boolean;
	postId: number | null;
	aiSummaryEnabled: boolean;
	ensureSaved: () => Promise<boolean>;
}>();

const { t } = useLang();

const aiSummaryBusy = ref(false);
const aiSummarySuggestion = ref<string | null>(null);
const aiSummaryError = ref<string | null>(null);

async function generateAISummaryAction() {
	const id = props.postId;
	if (!id || aiSummaryBusy.value || !props.aiSummaryEnabled) return;
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (!window.confirm(t("admin.postEdit.aiSummaryConfirm"))) return;
	}
	aiSummaryBusy.value = true;
	aiSummaryError.value = null;
	aiSummarySuggestion.value = null;
	try {
		if (!(await props.ensureSaved())) {
			aiSummaryError.value = t("admin.postEdit.aiSummarySaveFirst");
			return;
		}
		const result = await generateAISummary(id);
		aiSummarySuggestion.value = result.excerpt;
	} catch (err) {
		aiSummaryError.value = apiErrorMessage(err, t("admin.postEdit.aiSummaryFailed"));
	} finally {
		aiSummaryBusy.value = false;
	}
}

function applyAISummarySuggestion() {
	const suggestion = aiSummarySuggestion.value;
	if (!suggestion) return;
	form.value.excerpt = suggestion;
	aiSummarySuggestion.value = null;
	aiSummaryError.value = null;
}

function discardAISummarySuggestion() {
	aiSummarySuggestion.value = null;
	aiSummaryError.value = null;
}
</script>

<template>
	<div
		class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5 space-y-5"
	>
		<div>
			<label
				for="post-title"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
			>
				<Icon icon="lucide:file-text" class="w-4 h-4 text-blue-500" />
				{{ t("admin.postEdit.title") }} <span class="text-red-500">*</span>
			</label>
			<input
				id="post-title"
				v-model="form.title"
				type="text"
				required
				:placeholder="t('admin.postEdit.titlePlaceholder')"
				class="w-full text-lg h-12 px-4 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
			/>
			<button
				v-if="!isNew || !form.slug"
				type="button"
				@click="form.slug = generateSlug(form.title || '')"
				class="mt-2 text-xs text-blue-600 hover:text-blue-700 dark:text-blue-400"
			>
				{{ t("admin.postEdit.autoSlug") }}
			</button>
		</div>

		<div>
			<label
				for="post-slug"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
			>
				<Icon icon="lucide:link" class="w-4 h-4 text-gray-400" />
				{{ t("admin.postEdit.slug") }}
			</label>
			<input
				id="post-slug"
				v-model="form.slug"
				type="text"
				:placeholder="t('admin.postEdit.slugPlaceholder')"
				class="w-full font-mono px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
			/>
			<p class="text-xs text-gray-500 dark:text-gray-400 mt-1.5">
				{{ t("admin.postEdit.urlPreview", { slug: form.slug || "slug" }) }}
			</p>
		</div>

		<div>
			<label
				for="post-language"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300 mb-2"
			>
				<Icon icon="lucide:languages" class="w-4 h-4 text-emerald-500" />
				{{ t("admin.postEdit.language") }}
			</label>
			<select
				id="post-language"
				v-model="form.language"
				name="language"
				required
				aria-required="true"
				class="w-full rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-2.5 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-emerald-500 focus:border-transparent transition-all"
			>
				<option value="zh">{{ t("admin.postEdit.languageZh") }}</option>
				<option value="en">{{ t("admin.postEdit.languageEn") }}</option>
			</select>
			<p class="text-xs text-gray-500 dark:text-gray-400 mt-1.5">
				{{ t("admin.postEdit.languageHint") }}
			</p>
		</div>

		<div>
			<div class="flex flex-wrap items-center justify-between gap-2 mb-2">
				<label
					for="post-excerpt"
					class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300"
				>
					<Icon icon="lucide:align-left" class="w-4 h-4 text-gray-400" />
					{{ t("admin.postEdit.excerpt") }}
				</label>
				<button
					v-if="aiSummaryEnabled && postId"
					type="button"
					data-testid="generate-ai-summary"
					class="inline-flex items-center gap-1.5 rounded-lg border border-violet-200 bg-violet-50 px-2.5 py-1.5 text-xs font-medium text-violet-700 hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-violet-900/40 dark:bg-violet-900/20 dark:text-violet-300 dark:hover:bg-violet-900/40 transition-colors"
					:disabled="aiSummaryBusy"
					@click="generateAISummaryAction"
				>
					<Icon
						:icon="aiSummaryBusy ? 'lucide:loader-2' : 'lucide:sparkles'"
						class="w-3.5 h-3.5"
						:class="{ 'animate-spin': aiSummaryBusy }"
					/>
					{{
						aiSummaryBusy
							? t("admin.postEdit.aiSummaryGenerating")
							: t("admin.postEdit.aiSummaryGenerate")
					}}
				</button>
			</div>
			<textarea
				id="post-excerpt"
				v-model="form.excerpt"
				rows="2"
				:placeholder="t('admin.postEdit.excerptPlaceholder')"
				class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
			/>
			<div
				v-if="aiSummarySuggestion"
				data-testid="ai-summary-suggestion"
				class="mt-2 rounded-xl border border-violet-200 bg-violet-50/60 p-3 dark:border-violet-900/40 dark:bg-violet-900/20"
			>
				<p class="text-xs font-medium text-violet-700 dark:text-violet-300">
					{{ t("admin.postEdit.aiSummarySuggested") }}
				</p>
				<p class="mt-1 whitespace-pre-wrap break-words text-sm text-gray-700 dark:text-gray-200">
					{{ aiSummarySuggestion }}
				</p>
				<div class="mt-2 flex gap-2">
					<button
						type="button"
						data-testid="apply-ai-summary"
						class="inline-flex items-center rounded-lg bg-violet-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-violet-700 transition-colors"
						@click="applyAISummarySuggestion"
					>
						{{ t("admin.postEdit.aiSummaryApply") }}
					</button>
					<button
						type="button"
						data-testid="discard-ai-summary"
						class="inline-flex items-center rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700 transition-colors"
						@click="discardAISummarySuggestion"
					>
						{{ t("admin.postEdit.aiSummaryDiscard") }}
					</button>
				</div>
			</div>
			<p
				v-if="aiSummaryError"
				data-testid="ai-summary-error"
				role="alert"
				class="mt-2 text-xs text-red-600 dark:text-red-400"
			>
				{{ aiSummaryError }}
			</p>
		</div>
	</div>
</template>
