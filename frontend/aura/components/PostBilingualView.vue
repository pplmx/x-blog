<script setup lang="ts">
import type { PostDetail, PostTranslationPair } from "~~/api/public/posts";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{
	post: PostDetail;
	peer: PostTranslationPair["post"] | null;
	loading: boolean;
	error: boolean;
	onRetry: () => void;
	onMouseUp: () => void;
	onProseElement: (el: HTMLElement | null) => void;
}>();

const { t } = useLang();

function translationLanguageLabel(language: string | undefined): string {
	return language === "zh" ? t("post.languageZh") : t("post.languageEn");
}

function setProseRef(el: Element | { $el?: unknown } | null) {
	props.onProseElement(el instanceof HTMLElement ? el : null);
}
</script>

<template>
	<div data-testid="bilingual-view" class="grid gap-8 lg:grid-cols-2">
		<section class="min-w-0" :lang="post.language">
			<div class="mb-3 flex flex-wrap items-center gap-2">
				<span
					class="inline-flex rounded-full bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-700 dark:bg-blue-950/40 dark:text-blue-300"
				>
					{{ translationLanguageLabel(post.language) }}
				</span>
				<span
					v-if="post.ai_assisted"
					data-testid="bilingual-current-ai"
					class="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-xs font-medium text-violet-700 dark:bg-violet-950/40 dark:text-violet-300"
				>
					<Icon icon="lucide:sparkles" class="w-3 h-3" />
					{{ t("post.aiAssisted") }}
				</span>
			</div>
			<div :ref="setProseRef" class="prose-config" @mouseup="onMouseUp">
				<MarkdownContent
					:content="post.content"
					:image-metadata="post.image_metadata"
					id-prefix="bilingual-main:"
				/>
			</div>
		</section>
		<section
			v-if="peer"
			data-testid="bilingual-peer"
			class="min-w-0 border-t border-gray-100 pt-8 dark:border-gray-800 lg:border-l lg:border-t-0 lg:pl-8 lg:pt-0"
			:lang="peer.language"
		>
			<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
				<span class="inline-flex flex-wrap items-center gap-2">
					<span
						class="inline-flex rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
					>
						{{ translationLanguageLabel(peer.language) }}
					</span>
					<span
						v-if="peer.ai_assisted"
						data-testid="bilingual-peer-ai"
						class="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-xs font-medium text-violet-700 dark:bg-violet-950/40 dark:text-violet-300"
					>
						<Icon icon="lucide:sparkles" class="w-3 h-3" />
						{{ t("post.aiAssisted") }}
					</span>
				</span>
				<NuxtLink
					:to="`/posts/${peer.slug}`"
					class="text-xs text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
				>
					{{ t("post.bilingual.openTranslation") }}
				</NuxtLink>
			</div>
			<div class="prose-config">
				<MarkdownContent
					:content="peer.content"
					:image-metadata="peer.image_metadata"
					id-prefix="bilingual-peer:"
				/>
			</div>
		</section>
		<div
			v-else-if="loading"
			data-testid="bilingual-loading"
			class="space-y-3"
			role="status"
			aria-busy="true"
		>
			<div class="h-4 w-2/3 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="h-4 w-full rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="h-4 w-5/6 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
		</div>
		<div
			v-else-if="error"
			data-testid="bilingual-error"
			class="rounded-xl border border-dashed border-gray-200 p-4 text-sm text-gray-500 dark:border-gray-700 dark:text-gray-400"
		>
			<p>{{ t("post.bilingual.loadFailed") }}</p>
			<button
				type="button"
				class="mt-2 text-sm font-medium text-blue-600 hover:underline dark:text-blue-400"
				@click="onRetry"
			>
				{{ t("post.bilingual.retry") }}
			</button>
		</div>
	</div>
</template>
