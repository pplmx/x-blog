<script setup lang="ts">
import { computed, ref } from "vue";

import type { PostForm } from "~~/api/admin/posts";
import { useLang } from "~~/composables/useLang";

const form = defineModel<PostForm>({ required: true });

const { t } = useLang();

const showCoverPicker = ref(false);

// A published+future publish_at post is "scheduled", matching the list page's
// Scheduled chip — don't let the editor's "Published on" text contradict it.
const isScheduledFuture = computed(() => {
	if (!form.value.published || !form.value.publish_at) return false;
	const d = new Date(form.value.publish_at);
	return !Number.isNaN(d.getTime()) && d.getTime() > Date.now();
});

function insertCoverFromLibrary(url: string) {
	form.value.cover_image = url;
}
</script>

<template>
	<div
		class="bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 border border-gray-100 dark:border-gray-800 rounded-2xl p-5 space-y-4"
	>
		<div class="flex items-start gap-3">
			<input
				id="published"
				v-model="form.published"
				type="checkbox"
				class="w-5 h-5 rounded border-gray-300 text-blue-600 focus:ring-blue-500 mt-0.5"
			/>
			<label for="published" class="cursor-pointer">
				<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
					{{ form.published ? t("admin.postEdit.publishedOn") : t("admin.postEdit.saveAsDraft") }}
				</span>
				<!-- A published post with a future publish_at is scheduled — mirror
                 the list page's Scheduled chip so the two surfaces agree. -->
				<span
					v-if="isScheduledFuture"
					class="ml-2 text-xs px-2 py-0.5 rounded-full bg-amber-100 dark:bg-amber-900/40 text-amber-700 dark:text-amber-300"
				>
					{{ t("admin.postEdit.scheduledBadge") }}
				</span>
			</label>
		</div>

		<div class="flex items-start gap-3">
			<input
				id="pinned"
				v-model="form.pinned"
				type="checkbox"
				class="w-5 h-5 rounded border-gray-300 text-amber-600 focus:ring-amber-500 mt-0.5"
			/>
			<label for="pinned" class="cursor-pointer">
				<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
					{{ form.pinned ? t("admin.postEdit.pinned") : t("admin.postEdit.pin") }}
				</span>
			</label>
		</div>

		<!-- Per-post comments toggle: closing the door keeps the
             existing conversation visible but stops new comments on this post
             (privacy, stale content, high-noise threads). -->
		<div class="flex items-start gap-3">
			<input
				id="comments-enabled"
				v-model="form.comments_enabled"
				type="checkbox"
				class="w-5 h-5 rounded border-gray-300 text-emerald-600 focus:ring-emerald-500 mt-0.5"
			/>
			<label for="comments-enabled" class="cursor-pointer">
				<span class="text-sm font-medium text-gray-700 dark:text-gray-300">
					{{
						form.comments_enabled
							? t("admin.postEdit.commentsEnabled")
							: t("admin.postEdit.commentsDisabled")
					}}
				</span>
			</label>
		</div>

		<div class="flex items-start gap-3">
			<input
				id="publish_at"
				v-model="form.publish_at"
				type="datetime-local"
				class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
			/>
			<label
				for="publish_at"
				class="text-sm font-medium text-gray-700 dark:text-gray-300 pt-1.5 whitespace-nowrap"
			>
				{{ t("admin.postEdit.schedulePublish") }}
			</label>
		</div>

		<!-- Scheduled-publish notification note: the blog has
             no background scheduler, so a scheduled post goes live silently —
             followers/Web Push subscribers are NOT notified when publish_at
             crosses. Tell the operator up front so they can notify manually
             (the editor's notify button) instead of discovering the gap after
             the fact. -->
		<p
			v-if="form.published && form.publish_at"
			class="flex items-start gap-2 text-xs text-amber-700 dark:text-amber-400"
			role="note"
		>
			<Icon
				icon="lucide:info"
				class="w-3.5 h-3.5 mt-0.5 shrink-0"
				aria-hidden="true"
				role="presentation"
			/>
			{{ t("admin.postEdit.scheduledNoNotifyHint") }}
		</p>

		<div class="flex items-start gap-3">
			<input
				id="cover_image"
				v-model="form.cover_image"
				type="text"
				:placeholder="t('admin.postEdit.coverImagePlaceholder')"
				class="w-full px-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
			/>
			<button
				type="button"
				class="shrink-0 px-2.5 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 text-gray-500 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				:title="t('admin.postEdit.toolbar.coverFromLibrary')"
				:aria-label="t('admin.postEdit.toolbar.coverFromLibrary')"
				@click="showCoverPicker = true"
			>
				<Icon icon="lucide:images" class="w-4 h-4" />
			</button>
			<label
				for="cover_image"
				class="text-sm font-medium text-gray-700 dark:text-gray-300 pt-1.5 whitespace-nowrap"
			>
				{{ t("admin.postEdit.coverImage") }}
			</label>
			<MediaPickerModal
				:open="showCoverPicker"
				@close="showCoverPicker = false"
				@select="insertCoverFromLibrary"
			/>
		</div>
	</div>
</template>
