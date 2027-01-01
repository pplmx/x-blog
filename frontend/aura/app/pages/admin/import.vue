<script setup lang="ts">
/**
 * Markdown import: choose a file, validate it server-side, show the exact
 * draft that will be created, then create it. The server owns parsing and
 * taxonomy resolution; this page never sends a publish flag.
 */
import type { AdminPostImportPreview } from "~~/api/admin/posts";
import { importAdminPost, previewAdminPostImport } from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import { useAdminTitle } from "~~/composables/useSeo";

definePageMeta({ layout: "admin" });

const { t } = useLang();
const router = useRouter();

useAdminTitle("admin.postImport.seoTitle");

const fileInput = ref<HTMLInputElement | null>(null);
const selectedFile = ref<File | null>(null);
const preview = ref<AdminPostImportPreview | null>(null);
const error = ref<string | null>(null);
const busy = ref(false);
let previewRequestId = 0;

const translationGroupLabel = computed(() => {
	if (!preview.value?.translation_group) return t("admin.postImport.translationGroupNone");
	return preview.value.joins_existing_translation_group
		? t("admin.postImport.translationGroupJoin")
		: t("admin.postImport.translationGroupNew");
});

function chooseFile() {
	fileInput.value?.click();
}

async function loadPreview(file: File) {
	const requestId = ++previewRequestId;
	preview.value = null;
	error.value = null;
	busy.value = true;
	try {
		const result = await previewAdminPostImport(file);
		if (requestId !== previewRequestId) return;
		preview.value = result;
	} catch (e) {
		if (requestId !== previewRequestId) return;
		error.value = apiErrorMessage(e, t("admin.postImport.previewFailed"));
	} finally {
		if (requestId === previewRequestId) busy.value = false;
	}
}

function onFileChange(event: Event) {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0] ?? null;
	// Reset the native value so re-selecting the same file after a failure
	// triggers change again.
	input.value = "";
	selectedFile.value = file;
	if (file) void loadPreview(file);
}

async function confirmImport() {
	if (!selectedFile.value || !preview.value || busy.value) return;
	error.value = null;
	busy.value = true;
	try {
		const created = await importAdminPost(selectedFile.value);
		await router.push(`/admin/posts/${created.id}`);
	} catch (e) {
		error.value = apiErrorMessage(e, t("admin.postImport.importFailed"));
	} finally {
		busy.value = false;
	}
}

function cancel() {
	selectedFile.value = null;
	preview.value = null;
	error.value = null;
	if (fileInput.value) fileInput.value.value = "";
}
</script>

<template>
	<div class="max-w-4xl">
		<div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6">
			<div>
				<h1
					class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("admin.postImport.title") }}
				</h1>
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
					{{ t("admin.postImport.intro") }}
				</p>
			</div>
			<NuxtLink
				to="/admin/posts"
				class="inline-flex items-center gap-2 px-4 py-2 border border-gray-200 dark:border-gray-700 rounded-xl text-sm font-medium text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-4 h-4" />
				{{ t("admin.postImport.backToPosts") }}
			</NuxtLink>
		</div>

		<input
			ref="fileInput"
			type="file"
			accept=".md,.markdown,text/markdown,text/plain"
			class="sr-only"
			@change="onFileChange"
		/>

		<section
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-6 shadow-sm"
		>
			<div class="flex flex-wrap items-center gap-3">
				<button
					type="button"
					class="inline-flex items-center gap-2 px-5 py-2.5 bg-blue-500 text-white rounded-xl font-medium hover:bg-blue-600 transition-colors disabled:opacity-50"
					:disabled="busy"
					@click="chooseFile"
				>
					<Icon icon="lucide:upload" class="w-4 h-4" />
					{{ t("admin.postImport.chooseFile") }}
				</button>
				<span v-if="selectedFile" class="text-sm text-gray-500 dark:text-gray-400">
					{{ selectedFile.name }}
				</span>
			</div>
			<p class="mt-3 text-xs text-gray-400 dark:text-gray-500">
				{{ t("admin.postImport.limitHint") }}
			</p>
		</section>

		<div
			v-if="error"
			role="alert"
			class="mt-5 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
		>
			{{ error }}
		</div>

		<div v-if="busy" class="mt-5 text-sm text-gray-500 dark:text-gray-400">
			{{
				selectedFile && !preview ? t("admin.postImport.previewing") : t("admin.postImport.working")
			}}
		</div>

		<section
			v-else-if="preview"
			class="mt-6 bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-6 shadow-sm"
		>
			<div class="flex flex-wrap items-center justify-between gap-3 mb-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">
					{{ t("admin.postImport.previewTitle") }}
				</h2>
				<span
					class="inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-medium bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-300"
				>
					<Icon icon="lucide:file-pen-line" class="w-3.5 h-3.5" />
					{{ t("admin.postImport.draftStatus") }}
				</span>
			</div>

			<dl class="grid gap-x-6 gap-y-3 sm:grid-cols-[8rem_1fr] text-sm mb-6">
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.articleTitle") }}</dt>
				<dd class="text-gray-900 dark:text-gray-100 font-medium">{{ preview.title }}</dd>
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.slug") }}</dt>
				<dd class="font-mono text-gray-700 dark:text-gray-300">{{ preview.slug }}</dd>
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.category") }}</dt>
				<dd class="text-gray-700 dark:text-gray-300">{{ preview.category || "—" }}</dd>
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.tags") }}</dt>
				<dd class="text-gray-700 dark:text-gray-300">{{ preview.tags.join(", ") || "—" }}</dd>
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.series") }}</dt>
				<dd class="text-gray-700 dark:text-gray-300">{{ preview.series || "—" }}</dd>
				<dt class="text-gray-500 dark:text-gray-400">{{ t("admin.postImport.language") }}</dt>
				<dd class="text-gray-700 dark:text-gray-300">
					{{
						preview.language === "zh"
							? t("admin.postImport.languageZh")
							: t("admin.postImport.languageEn")
					}}
				</dd>
				<dt class="text-gray-500 dark:text-gray-400">
					{{ t("admin.postImport.translationGroup") }}
				</dt>
				<dd class="text-gray-700 dark:text-gray-300">
					{{ translationGroupLabel }}
					<code
						v-if="preview.translation_group"
						class="ml-2 font-mono text-xs text-gray-500 dark:text-gray-400"
						>{{ preview.translation_group }}</code
					>
				</dd>
			</dl>

			<p class="text-xs text-gray-500 dark:text-gray-400 mb-2">
				{{ t("admin.postImport.bodyPreview") }}
			</p>
			<pre
				class="max-h-64 overflow-auto whitespace-pre-wrap rounded-xl bg-gray-50 dark:bg-gray-950 border border-gray-100 dark:border-gray-800 p-4 text-xs text-gray-700 dark:text-gray-300"
				>{{ preview.content.slice(0, 2000) }}{{ preview.content.length > 2000 ? "\n…" : "" }}</pre>

			<div class="flex flex-wrap items-center gap-3 mt-6">
				<button
					type="button"
					class="inline-flex items-center gap-2 px-5 py-2.5 bg-blue-500 text-white rounded-xl font-medium hover:bg-blue-600 transition-colors disabled:opacity-50"
					:disabled="busy"
					@click="confirmImport"
				>
					<Icon icon="lucide:file-plus-2" class="w-4 h-4" />
					{{ t("admin.postImport.confirm") }}
				</button>
				<button
					type="button"
					class="px-5 py-2.5 border border-gray-200 dark:border-gray-700 rounded-xl text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					:disabled="busy"
					@click="cancel"
				>
					{{ t("common.action.cancel") }}
				</button>
			</div>
		</section>
	</div>
</template>
