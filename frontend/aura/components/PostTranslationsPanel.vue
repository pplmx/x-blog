<script setup lang="ts">
import { computed, ref, watch } from "vue";

import type { AdminPostTranslationItem } from "~~/api/admin/posts";
import {
	createAITranslationDraft,
	createTranslationDraft,
	linkPostTranslation,
	unlinkPostTranslation,
} from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import type { ContentLanguage } from "~~/api/contracts/shared";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{
	postId: number | null;
	language: ContentLanguage;
	aiTranslationEnabled: boolean;
	translations: AdminPostTranslationItem[];
	ensureSaved: () => Promise<boolean>;
}>();

const { t } = useLang();

const translationBusy = ref(false);
const aiTranslationPending = ref(false);
const translationError = ref<string | null>(null);
const linkTranslationSlug = ref("");
const translations = ref<AdminPostTranslationItem[]>([...props.translations]);

watch(
	() => props.translations,
	(val) => {
		translations.value = [...(val ?? [])];
	},
);

function translationLanguageLabel(language: string): string {
	return language === "zh" ? t("admin.postEdit.languageZh") : t("admin.postEdit.languageEn");
}

function translationStatusLabel(status: string): string {
	if (status === "published") return t("admin.postEdit.translationStatusPublished");
	if (status === "scheduled") return t("admin.postEdit.translationStatusScheduled");
	return t("admin.postEdit.translationStatusDraft");
}

const targetTranslationLanguage = computed<ContentLanguage>(() =>
	props.language === "zh" ? "en" : "zh",
);

const hasTargetTranslation = computed(() =>
	translations.value.some((item) => item.language === targetTranslationLanguage.value),
);

async function ensureSavedForTranslation(): Promise<boolean> {
	if (await props.ensureSaved()) return true;
	translationError.value = t("admin.postEdit.translationSaveFirst");
	return false;
}

async function linkTranslationAction() {
	const id = props.postId;
	const slug = linkTranslationSlug.value.trim();
	if (!id || !slug || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		const result = await linkPostTranslation(id, slug);
		translations.value = result.translations ?? [];
		linkTranslationSlug.value = "";
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.translationLinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function unlinkTranslationAction() {
	const id = props.postId;
	if (!id || translationBusy.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		await unlinkPostTranslation(id);
		translations.value = [];
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.translationUnlinkFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function createTranslationAction() {
	const id = props.postId;
	if (!id || translationBusy.value || hasTargetTranslation.value) return;
	translationBusy.value = true;
	translationError.value = null;
	try {
		if (!(await ensureSavedForTranslation())) return;
		const created = await createTranslationDraft(id, targetTranslationLanguage.value);
		await navigateTo(`/admin/posts/${created.id}`);
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.createTranslationFailed"));
	} finally {
		translationBusy.value = false;
	}
}

async function createAITranslationAction() {
	const id = props.postId;
	if (!id || translationBusy.value || hasTargetTranslation.value || !props.aiTranslationEnabled) {
		return;
	}
	const targetLanguageLabel = translationLanguageLabel(targetTranslationLanguage.value);
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (
			!window.confirm(t("admin.postEdit.aiTranslationConfirm", { language: targetLanguageLabel }))
		) {
			return;
		}
	}
	translationBusy.value = true;
	aiTranslationPending.value = true;
	translationError.value = null;
	try {
		if (!(await ensureSavedForTranslation())) return;
		const created = await createAITranslationDraft(id, targetTranslationLanguage.value);
		await navigateTo(`/admin/posts/${created.id}`);
	} catch (err) {
		translationError.value = apiErrorMessage(err, t("admin.postEdit.createAiTranslationFailed"));
	} finally {
		translationBusy.value = false;
		aiTranslationPending.value = false;
	}
}
</script>

<template>
	<section
		v-if="postId"
		class="mt-6 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
	>
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
				{{ t("admin.postEdit.translationsTitle") }}
			</h2>
		</div>
		<p class="text-xs text-gray-500 dark:text-gray-400 mb-3">
			{{ t("admin.postEdit.translationsHint") }}
		</p>
		<p v-if="translations.length === 0" class="text-sm text-gray-500 dark:text-gray-400 mb-3">
			{{ t("admin.postEdit.translationsEmpty") }}
		</p>
		<ul v-else class="space-y-2 mb-3">
			<li
				v-for="translation in translations"
				:key="translation.id"
				class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
			>
				<div class="flex flex-wrap items-center gap-2 text-sm">
					<NuxtLink
						:to="`/admin/posts/${translation.id}`"
						class="font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
					>
						{{ translation.title }}
					</NuxtLink>
					<span
						class="text-xs px-2 py-0.5 rounded-full bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300"
					>
						{{ translationLanguageLabel(translation.language) }}
					</span>
					<span class="text-xs text-gray-500 dark:text-gray-400">
						{{ translationStatusLabel(translation.status) }}
					</span>
					<span
						v-if="translation.ai_assisted"
						class="text-xs px-2 py-0.5 rounded-full bg-violet-50 dark:bg-violet-900/30 text-violet-700 dark:text-violet-300"
					>
						{{ t("admin.postEdit.aiAssistedBadge") }}
					</span>
				</div>
				<button
					type="button"
					:disabled="translationBusy"
					class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
					@click="unlinkTranslationAction"
				>
					{{ t("admin.postEdit.translationUnlink") }}
				</button>
			</li>
		</ul>
		<div class="flex flex-wrap items-center gap-2">
			<label for="translation-link-slug" class="sr-only">
				{{ t("admin.postEdit.translationSlugPlaceholder") }}
			</label>
			<input
				id="translation-link-slug"
				v-model="linkTranslationSlug"
				type="text"
				:placeholder="t('admin.postEdit.translationSlugPlaceholder')"
				class="flex-1 min-w-48 px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-950 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent"
			/>
			<button
				type="button"
				:disabled="translationBusy || !linkTranslationSlug.trim()"
				class="px-4 py-2 text-sm font-medium rounded-xl border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50"
				@click="linkTranslationAction"
			>
				{{ t("admin.postEdit.linkTranslation") }}
			</button>
		</div>
		<div v-if="!hasTargetTranslation" class="mt-3 flex flex-wrap items-center gap-2">
			<button
				type="button"
				:disabled="translationBusy"
				class="px-4 py-2 text-sm font-medium rounded-xl bg-blue-500 text-white hover:bg-blue-600 disabled:opacity-50"
				@click="createTranslationAction"
			>
				{{
					t("admin.postEdit.createTranslation", {
						language: translationLanguageLabel(targetTranslationLanguage),
					})
				}}
			</button>
			<button
				v-if="aiTranslationEnabled"
				type="button"
				data-testid="create-ai-translation"
				:disabled="translationBusy"
				class="px-4 py-2 text-sm font-medium rounded-xl border border-violet-300 dark:border-violet-700 text-violet-700 dark:text-violet-300 hover:bg-violet-50 dark:hover:bg-violet-950/30 disabled:opacity-50"
				@click="createAITranslationAction"
			>
				{{
					aiTranslationPending
						? t("admin.postEdit.creatingAiTranslation")
						: t("admin.postEdit.createAiTranslation", {
								language: translationLanguageLabel(targetTranslationLanguage),
							})
				}}
			</button>
		</div>
		<p
			v-if="aiTranslationEnabled && !hasTargetTranslation"
			class="mt-2 text-xs text-gray-500 dark:text-gray-400"
		>
			{{ t("admin.postEdit.aiTranslationHint") }}
		</p>
		<p v-if="translationError" role="alert" class="mt-3 text-sm text-red-600 dark:text-red-400">
			{{ translationError }}
		</p>
	</section>
</template>
