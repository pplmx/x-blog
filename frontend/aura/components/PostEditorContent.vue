<script setup lang="ts">
import { ref } from "vue";

import {
	generateAIReview,
	type AdminAIReviewResponse,
	type AdminPostDetail,
} from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import { useLang } from "~~/composables/useLang";
import { useUpload } from "~~/composables/useUpload";

const content = defineModel<string | null | undefined>({ default: "" });

const props = defineProps<{
	postId: number | null;
	aiReviewEnabled: boolean;
	imageMetadata?: AdminPostDetail["image_metadata"];
	ensureSaved: () => Promise<boolean>;
}>();

const { t } = useLang();

const textareaRef = ref<HTMLTextAreaElement | null>(null);
const showPreview = ref(false);
const { uploadImage, isUploading, error: uploadError } = useUpload();
const showMediaPicker = ref(false);
const aiReviewBusy = ref(false);
const aiReviewResult = ref<AdminAIReviewResponse | null>(null);
const aiReviewError = ref<string | null>(null);

function aiReviewPriorityLabel(priority: string): string {
	if (priority === "high") return t("admin.postEdit.aiReviewPriorityHigh");
	if (priority === "medium") return t("admin.postEdit.aiReviewPriorityMedium");
	return t("admin.postEdit.aiReviewPriorityLow");
}

function aiReviewPriorityClass(priority: string): string {
	if (priority === "high") {
		return "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300";
	}
	if (priority === "medium") {
		return "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300";
	}
	return "bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300";
}

async function generateAIReviewAction() {
	const id = props.postId;
	if (!id || aiReviewBusy.value || !props.aiReviewEnabled) return;
	if (typeof window !== "undefined" && typeof window.confirm === "function") {
		if (!window.confirm(t("admin.postEdit.aiReviewConfirm"))) return;
	}
	aiReviewBusy.value = true;
	aiReviewError.value = null;
	aiReviewResult.value = null;
	try {
		if (!(await props.ensureSaved())) {
			aiReviewError.value = t("admin.postEdit.aiReviewSaveFirst");
			return;
		}
		aiReviewResult.value = await generateAIReview(id);
	} catch (err) {
		aiReviewError.value = apiErrorMessage(err, t("admin.postEdit.aiReviewFailed"));
	} finally {
		aiReviewBusy.value = false;
	}
}

function clearAIReview() {
	aiReviewResult.value = null;
	aiReviewError.value = null;
}

function insertFromLibrary(url: string) {
	insertMarkdown(`![image](${url})`);
}

function insertMarkdown(before: string, after = "") {
	const ta = textareaRef.value;
	if (!ta) return;
	const start = ta.selectionStart;
	const end = ta.selectionEnd;
	const text = content.value || "";
	const selected = text.slice(start, end);
	const replacement = `${before}${selected}${after}`;
	content.value = text.slice(0, start) + replacement + text.slice(end);
	requestAnimationFrame(() => {
		ta.focus();
		ta.selectionStart = ta.selectionEnd = start + replacement.length - after.length;
	});
}

function wrapSelection(prefix: string, suffix: string) {
	insertMarkdown(prefix, suffix);
}

function insertHeading(level: number) {
	const prefix = `${"#".repeat(level)} `;
	insertMarkdown(prefix);
}

function insertLink() {
	const ta = textareaRef.value;
	if (!ta) return;
	const start = ta.selectionStart;
	const end = ta.selectionEnd;
	const text = content.value || "";
	const selected = text.slice(start, end);
	if (selected) {
		content.value = `${text.slice(0, start)}[${selected}](url)${text.slice(end)}`;
		requestAnimationFrame(() => {
			ta.focus();
			ta.selectionStart = start + selected.length + 3;
			ta.selectionEnd = start + selected.length + 6;
		});
	} else {
		insertMarkdown("[", "](url)");
	}
}

async function handleImageUpload(file: File) {
	const url = await uploadImage(file);
	if (url) {
		insertMarkdown(`![image](${url})`);
	}
}

function onPaste(e: ClipboardEvent) {
	const items = e.clipboardData?.items;
	if (!items) return;
	for (const item of items) {
		if (item.type.startsWith("image/")) {
			e.preventDefault();
			const file = item.getAsFile();
			if (file) handleImageUpload(file);
			return;
		}
	}
}

function onDrop(e: DragEvent) {
	const files = e.dataTransfer?.files;
	if (!files || files.length === 0) return;
	for (const file of Array.from(files)) {
		if (file.type.startsWith("image/")) {
			e.preventDefault();
			handleImageUpload(file);
			return;
		}
	}
}

function onDragOver(e: DragEvent) {
	e.preventDefault();
}

function triggerImagePicker() {
	const input = document.getElementById("image-upload-input") as HTMLInputElement | null;
	if (input) input.click();
}

function handleFileInput(e: Event) {
	const input = e.target as HTMLInputElement;
	const file = input.files?.[0];
	if (file) handleImageUpload(file);
	input.value = "";
}
</script>

<template>
	<div
		class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5"
	>
		<div class="flex items-center justify-between mb-3">
			<label
				for="post-content"
				class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300"
			>
				<Icon icon="lucide:edit-3" class="w-4 h-4 text-blue-500" />
				{{ t("admin.postEdit.contentLabel") }} <span class="text-red-500">*</span>
			</label>
			<div class="flex items-center gap-2">
				<button
					v-if="aiReviewEnabled && postId"
					type="button"
					data-testid="generate-ai-review"
					class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-xs font-medium text-sky-700 hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-sky-900/40 dark:bg-sky-900/20 dark:text-sky-300 dark:hover:bg-sky-900/40 transition-colors"
					:disabled="aiReviewBusy"
					@click="generateAIReviewAction"
				>
					<Icon
						:icon="aiReviewBusy ? 'lucide:loader-2' : 'lucide:scan-search'"
						class="w-3.5 h-3.5"
						:class="{ 'animate-spin': aiReviewBusy }"
					/>
					{{
						aiReviewBusy
							? t("admin.postEdit.aiReviewGenerating")
							: t("admin.postEdit.aiReviewGenerate")
					}}
				</button>
				<button
					type="button"
					@click="showPreview = !showPreview"
					class="text-xs px-3 py-1 rounded-lg transition-colors"
					:class="
						showPreview
							? 'bg-blue-100 dark:bg-blue-900/30 text-blue-600 dark:text-blue-400'
							: 'bg-gray-100 dark:bg-gray-800 text-gray-500 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700'
					"
				>
					<Icon
						:icon="showPreview ? 'lucide:edit-3' : 'lucide:eye'"
						class="w-3.5 h-3.5 inline mr-1"
					/>
					{{ showPreview ? t("admin.postEdit.edit") : t("admin.postEdit.preview") }}
				</button>
			</div>
		</div>

		<div class="flex items-center gap-1 mb-3 flex-wrap">
			<button
				type="button"
				@click="wrapSelection('**', '**')"
				:title="t('admin.postEdit.toolbar.bold')"
				:aria-label="t('admin.postEdit.toolbar.bold')"
				class="toolbar-btn"
			>
				<b>B</b>
			</button>
			<button
				type="button"
				@click="wrapSelection('*', '*')"
				:title="t('admin.postEdit.toolbar.italic')"
				:aria-label="t('admin.postEdit.toolbar.italic')"
				class="toolbar-btn italic"
			>
				<i>I</i>
			</button>
			<span class="w-px h-5 bg-gray-200 dark:bg-gray-700 mx-1" />
			<button
				type="button"
				@click="insertHeading(1)"
				:title="t('admin.postEdit.toolbar.heading1')"
				:aria-label="t('admin.postEdit.toolbar.heading1')"
				class="toolbar-btn"
			>
				H1
			</button>
			<button
				type="button"
				@click="insertHeading(2)"
				:title="t('admin.postEdit.toolbar.heading2')"
				:aria-label="t('admin.postEdit.toolbar.heading2')"
				class="toolbar-btn"
			>
				H2
			</button>
			<button
				type="button"
				@click="insertHeading(3)"
				:title="t('admin.postEdit.toolbar.heading3')"
				:aria-label="t('admin.postEdit.toolbar.heading3')"
				class="toolbar-btn"
			>
				H3
			</button>
			<span class="w-px h-5 bg-gray-200 dark:bg-gray-700 mx-1" />
			<button
				type="button"
				@click="insertLink()"
				:title="t('admin.postEdit.toolbar.link')"
				:aria-label="t('admin.postEdit.toolbar.link')"
				class="toolbar-btn"
			>
				<Icon icon="lucide:link" class="w-3.5 h-3.5" />
			</button>
			<button
				type="button"
				@click="triggerImagePicker"
				:disabled="isUploading"
				:title="t('admin.postEdit.toolbar.uploadImage')"
				:aria-label="t('admin.postEdit.toolbar.uploadImage')"
				class="toolbar-btn"
			>
				<Icon
					:icon="isUploading ? 'lucide:loader-2' : 'lucide:image'"
					:class="{ 'animate-spin': isUploading }"
					class="w-3.5 h-3.5"
				/>
			</button>
			<button
				type="button"
				@click="showMediaPicker = true"
				:title="t('admin.postEdit.toolbar.mediaLibrary')"
				:aria-label="t('admin.postEdit.toolbar.mediaLibrary')"
				class="toolbar-btn"
			>
				<Icon icon="lucide:images" class="w-3.5 h-3.5" />
			</button>
			<input
				id="image-upload-input"
				type="file"
				accept="image/*"
				class="hidden"
				@change="handleFileInput"
			/>
			<MediaPickerModal
				:open="showMediaPicker"
				@close="showMediaPicker = false"
				@select="insertFromLibrary"
			/>
		</div>

		<div class="relative" @dragover="onDragOver" @drop="onDrop">
			<div v-if="showPreview" class="grid grid-cols-2 gap-4">
				<textarea
					id="post-content"
					ref="textareaRef"
					v-model="content"
					rows="15"
					required
					:placeholder="t('admin.postEdit.contentPlaceholder')"
					class="w-full font-mono text-sm px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
					@paste="onPaste"
				/>
				<div
					class="prose prose-sm dark:prose-invert max-w-none overflow-y-auto rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 p-4"
				>
					<!-- Preview must render the SAME way the public article does
                   (markdown -> segments -> sanitized HTML), otherwise the
                   editor shows raw markdown source and misleads the author. -->
					<MarkdownContent :content="content || ''" :image-metadata="imageMetadata" />
				</div>
			</div>
			<textarea
				v-else
				id="post-content"
				ref="textareaRef"
				v-model="content"
				rows="15"
				required
				:placeholder="t('admin.postEdit.contentPlaceholder')"
				class="w-full font-mono text-sm px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all resize-none"
				@paste="onPaste"
			/>
			<div
				v-if="isUploading"
				class="absolute inset-0 flex items-center justify-center bg-white/80 dark:bg-gray-900/80 rounded-xl"
			>
				<div class="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-400">
					<Icon icon="lucide:loader-2" class="w-5 h-5 animate-spin" />
					{{ t("admin.postEdit.uploading") }}
				</div>
			</div>
			<div v-if="uploadError" role="alert" class="mt-2 text-xs text-red-500">
				{{ uploadError }}
			</div>
		</div>

		<p class="text-xs text-gray-600 dark:text-gray-300 mt-2">
			{{ t("admin.postEdit.contentHint") }}
		</p>
		<div
			v-if="aiReviewResult"
			data-testid="ai-review-result"
			class="mt-3 rounded-xl border border-sky-200 bg-sky-50/60 p-4 dark:border-sky-900/40 dark:bg-sky-900/20"
		>
			<div class="flex items-start justify-between gap-3">
				<div class="min-w-0">
					<p class="text-xs font-semibold text-sky-700 dark:text-sky-300">
						{{ t("admin.postEdit.aiReviewTitle") }}
					</p>
					<p class="mt-1 whitespace-pre-wrap break-words text-sm text-gray-700 dark:text-gray-200">
						{{ aiReviewResult.summary }}
					</p>
				</div>
				<button
					type="button"
					data-testid="close-ai-review"
					class="shrink-0 rounded-lg px-2 py-1 text-xs font-medium text-gray-500 hover:bg-white/70 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800/70 dark:hover:text-gray-200 transition-colors"
					@click="clearAIReview"
				>
					{{ t("admin.postEdit.aiReviewClose") }}
				</button>
			</div>
			<p
				v-if="!aiReviewResult.suggestions.length"
				class="mt-2 text-sm text-gray-600 dark:text-gray-300"
			>
				{{ t("admin.postEdit.aiReviewEmpty") }}
			</p>
			<ul v-else class="mt-3 space-y-2">
				<li
					v-for="(item, index) in aiReviewResult.suggestions"
					:key="index"
					class="rounded-lg border border-sky-100 bg-white/70 p-3 dark:border-sky-900/30 dark:bg-gray-900/40"
				>
					<div class="flex flex-wrap items-center gap-2 text-xs">
						<span
							:class="[
								'rounded-full px-2 py-0.5 font-medium',
								aiReviewPriorityClass(item.priority),
							]"
						>
							{{ aiReviewPriorityLabel(item.priority) }}
						</span>
						<span class="text-gray-500 dark:text-gray-400">{{ item.category }}</span>
					</div>
					<p class="mt-1 text-sm font-medium text-gray-800 dark:text-gray-100">
						{{ item.issue }}
					</p>
					<p class="mt-1 text-sm text-gray-600 dark:text-gray-300">
						{{ item.suggestion }}
					</p>
				</li>
			</ul>
		</div>
		<p
			v-if="aiReviewError"
			data-testid="ai-review-error"
			role="alert"
			class="mt-2 text-xs text-red-600 dark:text-red-400"
		>
			{{ aiReviewError }}
		</p>
	</div>
</template>
