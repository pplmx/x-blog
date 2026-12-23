<script setup lang="ts">
import { ref } from "vue";

import type { AdminPostTemplate, AdminPostTemplateApplyResult } from "~~/api/admin/templates";
import { applyAdminPostTemplate, listAdminPostTemplates } from "~~/api/admin/templates";
import type { PostForm } from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{
	currentPostId: number | null;
	categories: Array<{ id: number; name: string }>;
	tags: Array<{ id: number; name: string }>;
	series: Array<{ id: number; title: string; slug: string }>;
}>();

const emit = defineEmits<{ apply: [patch: Partial<PostForm>] }>();

const { t } = useLang();

const TEMPLATE_FIELDS = ["title", "slug", "body", "category", "tags", "series"] as const;
const templates = ref<AdminPostTemplate[]>([]);
const templatesOpen = ref(false);
const templatesLoading = ref(false);
const templatesLoaded = ref(false);
const templatesError = ref<string | null>(null);
const templateApplyingId = ref<number | null>(null);
const templateMessage = ref<string | null>(null);
const templateFailed = ref(false);
const pendingTemplate = ref<AdminPostTemplate | null>(null);
const templateConfirmFields = ref<string[]>([]);

function availableTemplateFields(template: AdminPostTemplate): string[] {
	const available: string[] = ["body"];
	if (template.title) available.push("title");
	if (template.slug) available.push("slug");
	if (template.category_name) available.push("category");
	if (template.tags?.length) available.push("tags");
	if (template.series_slug) available.push("series");
	return TEMPLATE_FIELDS.filter((field) => available.includes(field));
}

function templateFieldLabel(field: string): string {
	const labels: Record<string, string> = {
		title: t("admin.postEdit.templateFieldTitle"),
		slug: t("admin.postEdit.templateFieldSlug"),
		body: t("admin.postEdit.templateFieldBody"),
		category: t("admin.postEdit.templateFieldCategory"),
		tags: t("admin.postEdit.templateFieldTags"),
		series: t("admin.postEdit.templateFieldSeries"),
	};
	return labels[field] ?? field;
}

async function loadTemplates() {
	if (templatesLoading.value) return;
	templatesLoading.value = true;
	templatesError.value = null;
	try {
		templates.value = await listAdminPostTemplates();
		templatesLoaded.value = true;
	} catch {
		templates.value = [];
		templatesError.value = t("admin.postEdit.templatesLoadFailed");
	} finally {
		templatesLoading.value = false;
	}
}

function toggleTemplates() {
	templatesOpen.value = !templatesOpen.value;
	if (templatesOpen.value && !templatesLoaded.value) void loadTemplates();
}

function applyResolvedTemplate(result: AdminPostTemplateApplyResult) {
	const applied = new Set(result.applied_fields ?? []);
	const patch: Partial<PostForm> = {};
	if (applied.has("title") && result.title != null) patch.title = result.title;
	if (applied.has("slug") && result.slug != null) patch.slug = result.slug;
	if (applied.has("body") && result.body != null) patch.content = result.body;
	if (applied.has("category")) patch.category_id = result.category_id ?? undefined;
	if (applied.has("tags")) patch.tag_ids = result.tag_ids ?? [];
	if (applied.has("series")) patch.series_id = result.series_id ?? undefined;
	emit("apply", patch);
}

async function applyTemplateToNewPost(template: AdminPostTemplate) {
	if (templateApplyingId.value !== null) return;
	templateApplyingId.value = template.id;
	templateFailed.value = false;
	templateMessage.value = null;
	try {
		const result = await applyAdminPostTemplate(template.id);
		applyResolvedTemplate(result);
		templateMessage.value = t("admin.postEdit.templateApplied", { name: template.name });
	} catch (err) {
		templateFailed.value = true;
		templateMessage.value = apiErrorMessage(err, t("admin.postEdit.templateApplyFailed"));
	} finally {
		templateApplyingId.value = null;
	}
}

function beginApplyTemplate(template: AdminPostTemplate) {
	if (templateApplyingId.value !== null) return;
	templateFailed.value = false;
	templateMessage.value = null;
	if (props.currentPostId === null) {
		void applyTemplateToNewPost(template);
		return;
	}
	pendingTemplate.value = template;
	templateConfirmFields.value = availableTemplateFields(template);
}

function cancelTemplateConfirm() {
	pendingTemplate.value = null;
	templateConfirmFields.value = [];
}

function toggleTemplateConfirmField(field: string) {
	const current = templateConfirmFields.value;
	templateConfirmFields.value = current.includes(field)
		? current.filter((item) => item !== field)
		: [...current, field];
}

function confirmApplyTemplate() {
	const template = pendingTemplate.value;
	if (!template) return;
	const available = availableTemplateFields(template);
	const selected = available.filter((field) => templateConfirmFields.value.includes(field));
	if (selected.length === 0) {
		templateFailed.value = true;
		templateMessage.value = t("admin.postEdit.templateSelectField");
		return;
	}
	const patch: Partial<PostForm> = {};
	if (selected.includes("title") && template.title) patch.title = template.title;
	if (selected.includes("slug") && template.slug) patch.slug = template.slug;
	if (selected.includes("body")) patch.content = template.body;
	if (selected.includes("category") && template.category_name) {
		const category = props.categories.find((item) => item.name === template.category_name);
		if (!category) {
			templateFailed.value = true;
			templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
			return;
		}
		patch.category_id = category.id;
	}
	if (selected.includes("tags") && template.tags?.length) {
		const ids: number[] = [];
		for (const name of template.tags) {
			const tag = props.tags.find((item) => item.name === name);
			if (!tag) {
				templateFailed.value = true;
				templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
				return;
			}
			ids.push(tag.id);
		}
		patch.tag_ids = ids;
	}
	if (selected.includes("series") && template.series_slug) {
		const match = props.series.find((item) => item.slug === template.series_slug);
		if (!match) {
			templateFailed.value = true;
			templateMessage.value = t("admin.postEdit.templateTaxonomyMissing");
			return;
		}
		patch.series_id = match.id;
	}
	emit("apply", patch);
	pendingTemplate.value = null;
	templateConfirmFields.value = [];
	templateMessage.value = t("admin.postEdit.templateApplied", { name: template.name });
}
</script>

<template>
	<div
		data-testid="post-templates"
		class="border border-gray-100 dark:border-gray-800 rounded-2xl overflow-hidden"
	>
		<button
			type="button"
			data-testid="templates-toggle"
			class="w-full flex items-center justify-between px-5 py-3 text-sm font-semibold text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
			@click="toggleTemplates"
		>
			<span class="flex items-center gap-2">
				<Icon icon="lucide:layout-template" class="w-4 h-4 text-violet-500" />
				{{ t("admin.postEdit.postTemplates") }}
			</span>
			<Icon
				:icon="templatesOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'"
				class="w-4 h-4 text-gray-400"
			/>
		</button>
		<div
			v-if="templatesOpen"
			class="border-t border-gray-100 dark:border-gray-800 p-4 space-y-3 bg-gray-50/50 dark:bg-gray-800/40"
		>
			<p class="text-xs text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.templatesHint") }}
			</p>
			<div
				v-if="templateMessage"
				:role="templateFailed ? 'alert' : 'status'"
				data-testid="template-message"
				:class="
					templateFailed
						? 'text-sm text-red-600 dark:text-red-400'
						: 'text-sm text-green-600 dark:text-green-400'
				"
			>
				{{ templateMessage }}
			</div>
			<div v-if="templatesLoading" class="flex items-center gap-2 text-sm text-gray-500">
				<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
				{{ t("admin.postEdit.templatesLoading") }}
			</div>
			<div v-else-if="templatesError" role="alert" class="flex items-center gap-3 text-sm">
				<span class="text-red-600 dark:text-red-400">{{ templatesError }}</span>
				<button
					type="button"
					class="text-blue-600 dark:text-blue-400 hover:underline"
					@click="loadTemplates"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>
			<template v-else-if="templates.length > 0">
				<div
					v-for="template in templates"
					:key="template.id"
					data-testid="template-item"
					class="flex items-start justify-between gap-3 px-3 py-2 rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800"
				>
					<div class="min-w-0">
						<p class="text-sm font-medium text-gray-800 dark:text-gray-200 truncate">
							{{ template.name }}
						</p>
						<p
							v-if="template.description"
							class="text-xs text-gray-500 dark:text-gray-400 line-clamp-2"
						>
							{{ template.description }}
						</p>
						<p class="text-[10px] text-gray-500 dark:text-gray-400 mt-0.5">
							{{ availableTemplateFields(template).map(templateFieldLabel).join(" · ") }}
						</p>
					</div>
					<button
						type="button"
						data-testid="template-apply"
						:disabled="templateApplyingId !== null"
						class="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-violet-600 hover:bg-violet-50 dark:hover:bg-violet-900/20 disabled:opacity-50 transition-colors"
						@click="beginApplyTemplate(template)"
					>
						<Icon
							:icon="templateApplyingId === template.id ? 'lucide:loader-2' : 'lucide:sparkles'"
							class="w-3.5 h-3.5"
							:class="{ 'animate-spin': templateApplyingId === template.id }"
						/>
						{{ t("admin.postEdit.templateApply") }}
					</button>
				</div>
			</template>
			<p v-else class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.templatesEmpty") }}
			</p>

			<div
				v-if="pendingTemplate"
				data-testid="template-confirm"
				class="p-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 space-y-2"
			>
				<p class="text-sm font-medium text-gray-800 dark:text-gray-200">
					{{ t("admin.postEdit.templateConfirmTitle", { name: pendingTemplate.name }) }}
				</p>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.postEdit.templateConfirmHint") }}
				</p>
				<div class="flex flex-wrap gap-2">
					<label
						v-for="field in availableTemplateFields(pendingTemplate)"
						:key="field"
						class="flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-700 cursor-pointer"
					>
						<input
							type="checkbox"
							:checked="templateConfirmFields.includes(field)"
							@change="toggleTemplateConfirmField(field)"
						/>
						{{ templateFieldLabel(field) }}
					</label>
				</div>
				<div class="flex items-center gap-2 pt-1">
					<button
						type="button"
						data-testid="template-confirm-apply"
						class="px-3 py-1.5 text-xs rounded-lg font-medium bg-violet-600 text-white hover:bg-violet-700 transition-colors"
						@click="confirmApplyTemplate"
					>
						{{ t("admin.postEdit.templateConfirm") }}
					</button>
					<button
						type="button"
						data-testid="template-confirm-cancel"
						class="px-3 py-1.5 text-xs rounded-lg font-medium border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
						@click="cancelTemplateConfirm"
					>
						{{ t("admin.postEdit.templateCancel") }}
					</button>
				</div>
			</div>
		</div>
	</div>
</template>
