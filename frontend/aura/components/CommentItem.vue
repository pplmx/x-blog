<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type { Comment } from "~~/api/contracts/shared";
import { formatShortDate } from "~~/composables/apiDate";
import { commentMarkdownToHtml } from "~~/composables/useMarkdown";
import { commentAuthorName } from "~~/utils/commentAuthorName";
import CommentForm from "./CommentForm.vue";
import ReaderAvatar from "./ReaderAvatar.vue";

const props = withDefaults(
	defineProps<{
		comment: Comment;
		postId: number;
		variant: "top" | "reply";
		/** Nested reply whose parent is not the top-level comment (indent marker). */
		branch?: boolean;
		liked: boolean;
		flagged: boolean;
		own: boolean;
		busy: boolean;
		liking: boolean;
		flagging: boolean;
		replyOpen: boolean;
		editing: boolean;
		editContent: string;
	}>(),
	{ branch: false },
);

const emit = defineEmits<{
	"toggle-reply": [];
	like: [];
	flag: [];
	"start-edit": [];
	delete: [];
	"update:edit-content": [value: string];
	"save-edit": [];
	"cancel-edit": [];
	"reply-submitted": [created: Comment | undefined];
	"reply-cancel": [];
	"reply-dirty": [dirty: boolean];
}>();

const { t, locale } = useLang();

const authorName = computed(() =>
	commentAuthorName(props.comment, t("components.commentList.readerNoName")),
);

const editContentModel = computed({
	get: () => props.editContent,
	set: (value: string) => emit("update:edit-content", value),
});

const editTextarea = ref<HTMLTextAreaElement | null>(null);

watch(
	() => props.editing,
	async (editing) => {
		if (!editing) return;
		await nextTick();
		// happy-dom (and teardown) may hand back a detached element without
		// focus; focus is a progressive nicety, never a requirements gate.
		if (typeof editTextarea.value?.focus === "function") editTextarea.value.focus();
	},
);
</script>

<template>
	<div class="flex items-start gap-2">
		<div class="flex-1">
			<div class="flex items-center gap-2 mb-1">
				<span
					v-if="variant === 'reply' && branch"
					class="text-xs text-gray-600 dark:text-gray-300 -mr-1"
				>
					<Icon icon="lucide:corner-down-right" class="w-3 h-3 inline" />
				</span>
				<!-- Avatar: a reader-set picture beside the verified identity. The
                     shared ReaderAvatar degrades to the letter if the file is gone. -->
				<ReaderAvatar
					v-if="comment.reader"
					:url="comment.reader.avatar_url"
					:name="comment.reader.display_name"
					size="w-5 h-5"
					:width="20"
					:height="20"
				/>
				<span class="font-medium text-sm text-gray-900 dark:text-gray-100">
					<NuxtLink
						v-if="comment.reader && comment.reader.display_name"
						:to="`/readers/${comment.reader.id}`"
						class="hover:underline"
					>
						{{ comment.reader.display_name }}
					</NuxtLink>
					<template v-else-if="comment.reader">{{
						t("components.commentList.readerNoName")
					}}</template>
					<template v-else>{{ comment.nickname }}</template>
				</span>
				<span
					v-if="comment.is_featured"
					data-testid="comment-featured-badge"
					class="inline-flex items-center gap-0.5 text-[11px] text-amber-600 dark:text-amber-400"
					:title="t('components.commentList.featured')"
				>
					<Icon icon="lucide:star" class="w-3.5 h-3.5" />
					<span>{{ t("components.commentList.featured") }}</span>
				</span>
				<span
					v-if="comment.is_author_reply"
					class="inline-flex items-center gap-0.5 text-[11px] text-blue-600 dark:text-blue-400"
					:title="t('components.commentList.authorReply')"
				>
					<Icon icon="lucide:badge-check" class="w-3.5 h-3.5" />
					<span>{{ t("components.commentList.authorReply") }}</span>
				</span>
				<span
					v-if="comment.reader"
					class="inline-flex items-center gap-0.5 text-[11px] text-blue-600 dark:text-blue-400"
					:title="t('components.commentList.verifiedReader')"
				>
					<Icon icon="lucide:badge-check" class="w-3.5 h-3.5" aria-hidden="true" />
					<span class="sr-only">{{ t("components.commentList.verifiedReader") }}</span>
				</span>
				<a
					:href="`#comment-${comment.id}`"
					class="text-xs text-gray-600 hover:text-blue-700 hover:underline dark:text-gray-300 dark:hover:text-blue-300"
					:title="t('components.commentList.permalink')"
					:aria-label="`${formatShortDate(comment.created_at, locale, '')} — ${t('components.commentList.permalink')}`"
					>{{ formatShortDate(comment.created_at, locale, "") }}</a
				>
			</div>
			<!-- Quoted excerpt: plain escaped text only (never v-html),
                 with a safe #comment- anchor for replied-to context. -->
			<blockquote
				v-if="comment.quote"
				data-testid="comment-quote"
				class="mb-2 border-l-2 border-amber-300 dark:border-amber-700 pl-3 text-sm text-gray-600 dark:text-gray-300"
			>
				<div class="mb-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-400">
					<Icon icon="lucide:quote" class="w-3 h-3" />
					<span>{{ t("components.commentList.quoted") }}</span>
					<a
						v-if="comment.parent_id"
						:href="`#comment-${comment.parent_id}`"
						class="hover:text-blue-600 dark:hover:text-blue-400"
					>
						{{ t("components.commentList.viewOriginal") }}
					</a>
				</div>
				<p class="whitespace-pre-wrap break-words">{{ comment.quote }}</p>
			</blockquote>
			<!-- Comment markdown rendering: sanitized via the same
                 pipeline as post content, with line breaks preserved. -->
			<div
				class="comment-body text-sm text-gray-700 dark:text-gray-300"
				data-user-content
				v-html="commentMarkdownToHtml(comment.content)"
			/>

			<div class="mt-2 flex items-center gap-3">
				<button
					type="button"
					class="text-xs text-blue-600 hover:text-blue-800 dark:text-blue-300 dark:hover:text-blue-200 transition-colors"
					@click="emit('toggle-reply')"
				>
					{{
						replyOpen ? t("components.commentList.cancelReply") : t("components.commentList.reply")
					}}
				</button>
				<!-- Comment likes: anonymous upvote with a localStorage dedup. -->
				<button
					type="button"
					class="comment-like inline-flex items-center gap-1 text-xs text-gray-600 hover:text-pink-700 dark:text-gray-300 dark:hover:text-pink-300 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
					:disabled="liked || liking"
					:title="liked ? t('components.commentList.liked') : t('components.commentList.like')"
					:aria-pressed="liked ? 'true' : 'false'"
					:aria-label="t('components.commentList.likesCount', { count: comment.likes ?? 0 })"
					@click="emit('like')"
				>
					<Icon
						:icon="liking ? 'lucide:loader-2' : 'lucide:thumbs-up'"
						class="w-3.5 h-3.5"
						:class="{ 'animate-spin': liking }"
					/>
					<span class="like-count">{{ comment.likes ?? 0 }}</span>
				</button>
				<span class="sr-only" role="status" aria-live="polite">
					{{ t("components.commentList.likesCount", { count: comment.likes ?? 0 }) }}
				</span>
				<!-- Comment flag/report for moderation: one per browser. -->
				<button
					type="button"
					class="comment-flag inline-flex items-center gap-1 text-xs text-gray-600 dark:text-gray-300 hover:text-amber-700 dark:hover:text-amber-300 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
					:disabled="flagged || flagging"
					:title="flagged ? t('components.commentList.flagged') : t('components.commentList.flag')"
					:aria-pressed="flagged ? 'true' : 'false'"
					@click="emit('flag')"
				>
					<Icon icon="lucide:flag" class="w-3.5 h-3.5" :class="{ 'text-amber-500': flagged }" />
					<span>{{
						flagged ? t("components.commentList.flagged") : t("components.commentList.flag")
					}}</span>
				</button>
				<!-- Own-comment edit/delete: only the author sees these. -->
				<span v-if="comment.edited_at" class="text-xs text-gray-600 dark:text-gray-300">{{
					t("components.commentList.edited")
				}}</span>
				<template v-if="own">
					<button
						type="button"
						class="comment-edit text-xs text-blue-600 hover:text-blue-800 dark:text-blue-300 dark:hover:text-blue-200 transition-colors disabled:opacity-60"
						:disabled="busy"
						@click="emit('start-edit')"
					>
						{{ t("components.commentList.edit") }}
					</button>
					<button
						type="button"
						class="comment-delete text-xs text-red-600 hover:text-red-800 dark:text-red-300 dark:hover:text-red-200 transition-colors disabled:opacity-60"
						:disabled="busy"
						@click="emit('delete')"
					>
						{{ t("components.commentList.delete") }}
					</button>
				</template>
			</div>

			<!-- Inline reply form -->
			<div v-if="replyOpen" class="mt-3">
				<CommentForm
					:post-id="postId"
					:parent-id="comment.id"
					:replying-to="authorName"
					:quote="comment.content"
					:submit-label="t('components.commentList.reply')"
					autofocus
					@submitted="emit('reply-submitted', $event)"
					@cancel="emit('reply-cancel')"
					@update:dirty="emit('reply-dirty', $event)"
				/>
			</div>

			<!-- Inline edit form for the author's own comment -->
			<div v-if="editing" class="mt-3 space-y-2" @keydown.exact.esc.prevent="emit('cancel-edit')">
				<textarea
					ref="editTextarea"
					v-model="editContentModel"
					rows="3"
					:aria-label="t('components.commentList.editLabel')"
					class="w-full rounded border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-sm text-gray-700 dark:text-gray-300 p-2"
					@keydown.ctrl.enter.prevent="emit('save-edit')"
					@keydown.meta.enter.prevent="emit('save-edit')"
				></textarea>
				<div class="flex gap-2">
					<button
						type="button"
						class="inline-flex items-center gap-1.5 px-3 py-1 rounded text-sm bg-blue-600 text-white disabled:opacity-60"
						:disabled="busy"
						@click="emit('save-edit')"
					>
						<Icon
							v-if="busy"
							data-testid="comment-edit-save-spinner"
							icon="lucide:loader-2"
							class="w-3.5 h-3.5 animate-spin"
							aria-hidden="true"
						/>
						{{ busy ? t("components.commentList.saving") : t("components.commentList.save") }}
					</button>
					<button
						type="button"
						class="px-3 py-1 rounded text-sm bg-gray-100 dark:bg-gray-800 text-gray-700 dark:text-gray-300"
						@click="emit('cancel-edit')"
					>
						{{ t("components.commentList.cancel") }}
					</button>
				</div>
			</div>
		</div>
	</div>
</template>
