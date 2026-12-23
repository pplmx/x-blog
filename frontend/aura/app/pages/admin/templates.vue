<!--
  Admin Post Templates Page
  Reusable Markdown scaffolding managed by admins and applied from the post
  editor. Templates never publish and never appear on public surfaces.
-->
<script setup lang="ts">
import { computed, ref } from "vue";
import type { AdminPostTemplate, AdminPostTemplateInput } from "~~/api/admin/templates";
import {
	createAdminPostTemplate,
	deleteAdminPostTemplate,
	updateAdminPostTemplate,
	useAdminPostTemplates,
} from "~~/api/admin/templates";
import { useAdminSeries } from "~~/api/admin/series";
import { useAdminCategories, useAdminTags } from "~~/api/admin/taxonomy";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminTitle } from "~~/composables/useSeo";

definePageMeta({ layout: "admin" });

const { t } = useLang();

useAdminTitle("admin.templates.seoTitle");

const { data: templates, pending, error, refresh } = await useAdminPostTemplates();
const { data: categoriesData } = await useAdminCategories();
const { data: tagsData } = await useAdminTags();
const { data: seriesData } = await useAdminSeries();

const categories = computed(() => categoriesData.value ?? []);
const tags = computed(() => tagsData.value ?? []);
const series = computed(() => seriesData.value ?? []);

interface TemplateForm {
	name: string;
	description: string;
	title: string;
	slug: string;
	body: string;
	category_name: string;
	tags: string[];
	series_slug: string;
}

function emptyForm(): TemplateForm {
	return {
		name: "",
		description: "",
		title: "",
		slug: "",
		body: "",
		category_name: "",
		tags: [],
		series_slug: "",
	};
}

const form = ref<TemplateForm>(emptyForm());
const editingId = ref<number | null>(null);
const isProcessing = ref(false);
const actionError = ref<string | null>(null);
const formError = ref<string | null>(null);

function errorStatus(e: unknown): number | undefined {
	const err = e as
		| {
				status?: number;
				statusCode?: number;
				response?: { status?: number };
				data?: { status?: number };
		  }
		| undefined;
	return err?.response?.status ?? err?.status ?? err?.statusCode ?? err?.data?.status;
}

function getErrorMessage(e: unknown): string {
	if (errorStatus(e) === 409) return t("admin.templates.duplicateName");
	return apiErrorMessage(e, t("admin.templates.operationFailed"));
}

function toggleTag(name: string) {
	const current = form.value.tags;
	form.value.tags = current.includes(name)
		? current.filter((item) => item !== name)
		: [...current, name];
}

function startEdit(template: AdminPostTemplate) {
	editingId.value = template.id;
	form.value = {
		name: template.name,
		description: template.description ?? "",
		title: template.title ?? "",
		slug: template.slug ?? "",
		body: template.body,
		category_name: template.category_name ?? "",
		tags: [...(template.tags ?? [])],
		series_slug: template.series_slug ?? "",
	};
	actionError.value = null;
	formError.value = null;
}

function cancelEdit() {
	editingId.value = null;
	form.value = emptyForm();
	actionError.value = null;
	formError.value = null;
}

function buildPayload(): AdminPostTemplateInput | null {
	const name = form.value.name.trim();
	if (!name) {
		formError.value = t("admin.templates.nameRequired");
		return null;
	}
	if (name.length > 100) {
		formError.value = t("admin.templates.nameTooLong");
		return null;
	}
	if (!form.value.body.trim()) {
		formError.value = t("admin.templates.bodyRequired");
		return null;
	}
	if (form.value.body.length > 100_000) {
		formError.value = t("admin.templates.bodyTooLong");
		return null;
	}
	return {
		name,
		description: form.value.description.trim() || null,
		title: form.value.title.trim() || null,
		slug: form.value.slug.trim() || null,
		body: form.value.body,
		category_name: form.value.category_name || null,
		tags: form.value.tags,
		series_slug: form.value.series_slug || null,
	};
}

async function handleSubmit() {
	if (isProcessing.value) return;
	actionError.value = null;
	formError.value = null;
	const payload = buildPayload();
	if (!payload) return;
	isProcessing.value = true;
	try {
		if (editingId.value !== null) {
			await updateAdminPostTemplate(editingId.value, payload);
			editingId.value = null;
		} else {
			await createAdminPostTemplate(payload);
		}
		form.value = emptyForm();
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

async function handleDelete(id: number) {
	if (isProcessing.value) return;
	if (!confirm(t("admin.templates.confirmDelete"))) return;
	isProcessing.value = true;
	actionError.value = null;
	try {
		await deleteAdminPostTemplate(id);
		if (editingId.value === id) {
			editingId.value = null;
			form.value = emptyForm();
		}
		await refresh();
	} catch (e) {
		actionError.value = getErrorMessage(e);
	} finally {
		isProcessing.value = false;
	}
}

function fieldSummary(template: AdminPostTemplate): string {
	const labels: string[] = [];
	if (template.title) labels.push(t("admin.templates.titleLabel"));
	if (template.slug) labels.push(t("admin.templates.slugLabel"));
	if (template.category_name) labels.push(t("admin.templates.categoryLabel"));
	if (template.tags?.length) labels.push(t("admin.templates.tagsLabel"));
	if (template.series_slug) labels.push(t("admin.templates.seriesLabel"));
	if (labels.length === 0) return t("admin.templates.noDefaultFields");
	return t("admin.templates.fieldCount", { n: labels.length });
}
</script>

<template>
	<div>
		<div class="mb-8">
			<h1
				class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
			>
				{{ t("admin.templates.title") }}
			</h1>
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
				{{ t("admin.templates.summary", { n: templates?.length || 0 }) }}
			</p>
			<p class="text-xs text-gray-500 dark:text-gray-400 mt-1">
				{{ t("admin.templates.subtitle") }}
			</p>
		</div>

		<div
			v-if="actionError"
			role="alert"
			class="mb-6 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
		>
			{{ actionError }}
		</div>

		<div
			class="bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800 p-6 mb-6"
		>
			<h2 class="text-lg font-medium text-gray-900 dark:text-gray-100 mb-4">
				{{ editingId === null ? t("admin.templates.createTitle") : t("admin.templates.editTitle") }}
			</h2>
			<form class="space-y-4" @submit.prevent="handleSubmit">
				<div class="grid gap-4 sm:grid-cols-2">
					<div>
						<label
							for="template-name"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.name") }}
						</label>
						<input
							id="template-name"
							v-model="form.name"
							type="text"
							required
							maxlength="100"
							:placeholder="t('admin.templates.namePlaceholder')"
							class="w-full px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label
							for="template-description"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.description") }}
						</label>
						<input
							id="template-description"
							v-model="form.description"
							type="text"
							maxlength="500"
							:placeholder="t('admin.templates.descriptionPlaceholder')"
							class="w-full px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label
							for="template-title"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.titleLabel") }}
						</label>
						<input
							id="template-title"
							v-model="form.title"
							type="text"
							maxlength="200"
							:placeholder="t('admin.templates.titlePlaceholder')"
							class="w-full px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label
							for="template-slug"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.slugLabel") }}
						</label>
						<input
							id="template-slug"
							v-model="form.slug"
							type="text"
							maxlength="200"
							:placeholder="t('admin.templates.slugPlaceholder')"
							class="w-full font-mono px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
					<div>
						<label
							for="template-category"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.categoryLabel") }}
						</label>
						<select
							id="template-category"
							v-model="form.category_name"
							class="w-full px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						>
							<option value="">{{ t("admin.templates.categoryNone") }}</option>
							<option v-for="category in categories" :key="category.id" :value="category.name">
								{{ category.name }}
							</option>
						</select>
					</div>
					<div>
						<label
							for="template-series"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
						>
							{{ t("admin.templates.seriesLabel") }}
						</label>
						<select
							id="template-series"
							v-model="form.series_slug"
							class="w-full px-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						>
							<option value="">{{ t("admin.templates.seriesNone") }}</option>
							<option v-for="item in series" :key="item.id" :value="item.slug">
								{{ item.title }}
							</option>
						</select>
					</div>
				</div>

				<div>
					<p class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2">
						{{ t("admin.templates.tagsLabel") }}
					</p>
					<div v-if="tags.length > 0" class="flex flex-wrap gap-2">
						<label
							v-for="tag in tags"
							:key="tag.id"
							class="flex items-center gap-1.5 px-3 py-1.5 rounded-full text-sm cursor-pointer transition-all"
							:class="
								form.tags.includes(tag.name)
									? 'bg-blue-500 text-white shadow-sm'
									: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 hover:bg-blue-100 dark:hover:bg-blue-900/40'
							"
						>
							<input
								type="checkbox"
								class="sr-only"
								:checked="form.tags.includes(tag.name)"
								@change="toggleTag(tag.name)"
							/>
							#{{ tag.name }}
						</label>
					</div>
					<p v-else class="text-sm text-gray-500 dark:text-gray-400">
						{{ t("admin.templates.noTags") }}
					</p>
				</div>

				<div>
					<label
						for="template-body"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1"
					>
						{{ t("admin.templates.bodyLabel") }} <span class="text-red-500">*</span>
					</label>
					<textarea
						id="template-body"
						v-model="form.body"
						rows="10"
						required
						:placeholder="t('admin.templates.bodyPlaceholder')"
						class="w-full font-mono text-sm px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
					/>
				</div>

				<div v-if="formError" role="alert" class="text-sm text-red-600 dark:text-red-400">
					{{ formError }}
				</div>

				<div class="flex items-center gap-3">
					<button
						type="submit"
						:disabled="isProcessing"
						class="px-6 py-2.5 bg-blue-500 text-white rounded-xl font-medium hover:bg-blue-600 disabled:opacity-50 transition-colors"
					>
						<Icon
							v-if="isProcessing"
							icon="lucide:loader-2"
							class="w-4 h-4 animate-spin inline-block mr-1.5"
							aria-hidden="true"
							role="presentation"
						/>
						{{
							isProcessing
								? t("admin.templates.saving")
								: editingId === null
									? t("admin.templates.create")
									: t("admin.templates.save")
						}}
					</button>
					<button
						v-if="editingId !== null"
						type="button"
						class="px-6 py-2.5 rounded-xl font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
						@click="cancelEdit"
					>
						{{ t("admin.templates.cancel") }}
					</button>
				</div>
			</form>
		</div>

		<div v-if="pending" class="text-center py-12">
			<Icon icon="lucide:loader-2" class="w-5 h-5 animate-spin inline-block mr-2" />
			{{ t("admin.templates.loading") }}
		</div>

		<div v-else-if="error" class="text-center py-12 text-red-500">
			<p class="mb-4">{{ t("admin.templates.loadFailed") }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="() => refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="!templates || templates.length === 0"
			class="text-center py-16 bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800"
		>
			<Icon icon="lucide:layout-template" class="w-12 h-12 text-gray-400 mb-4 mx-auto" />
			<p class="text-gray-500 dark:text-gray-400">
				{{ t("admin.templates.empty") }}
			</p>
		</div>

		<div v-else class="space-y-3">
			<div
				v-for="template in templates"
				:key="template.id"
				data-testid="template-row"
				class="p-4 bg-white dark:bg-gray-900 rounded-xl border border-gray-100 dark:border-gray-800"
			>
				<div class="flex items-start justify-between gap-4">
					<div class="min-w-0 flex-1">
						<div class="flex items-center gap-2 flex-wrap">
							<h3 class="font-medium text-gray-900 dark:text-gray-100 break-words">
								{{ template.name }}
							</h3>
							<span
								class="text-xs px-2 py-0.5 rounded-full bg-gray-100 dark:bg-gray-800 text-gray-500 dark:text-gray-400"
							>
								{{ fieldSummary(template) }}
							</span>
						</div>
						<p v-if="template.description" class="text-sm text-gray-500 dark:text-gray-400 mt-1">
							{{ template.description }}
						</p>
						<p class="text-xs text-gray-500 dark:text-gray-400 mt-2 line-clamp-2 break-words">
							{{ template.body }}
						</p>
						<div class="flex flex-wrap gap-1.5 mt-2 text-xs text-gray-500 dark:text-gray-400">
							<span v-if="template.title">📝 {{ template.title }}</span>
							<span v-if="template.slug" class="font-mono">/{{ template.slug }}</span>
							<span v-if="template.category_name">📁 {{ template.category_name }}</span>
							<span v-for="tag in template.tags ?? []" :key="tag">#{{ tag }}</span>
							<span v-if="template.series_slug">🧩 {{ template.series_slug }}</span>
						</div>
					</div>
					<div class="flex items-center gap-2 shrink-0">
						<button
							type="button"
							data-testid="template-edit"
							class="px-3 py-1.5 text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-700 rounded-lg transition-colors"
							@click="startEdit(template)"
						>
							{{ t("admin.templates.edit") }}
						</button>
						<button
							type="button"
							data-testid="template-delete"
							:disabled="isProcessing"
							class="px-3 py-1.5 text-sm text-red-500 hover:bg-red-50 dark:hover:bg-red-900/30 rounded-lg transition-colors disabled:opacity-50"
							@click="handleDelete(template.id)"
						>
							{{ t("admin.templates.delete") }}
						</button>
					</div>
				</div>
			</div>
		</div>
	</div>
</template>
