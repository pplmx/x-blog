<script setup lang="ts">
import { computed, onUnmounted, ref } from "vue";

import { copyToClipboard } from "~~/utils/clipboard";
import { CITATION_STYLES, formatCitation, type CitationStyle } from "~~/utils/citations";

const props = defineProps<{
	title: string;
	url: string;
	author?: string;
	siteName?: string;
	publishedAt?: string | null;
	slug?: string;
}>();

const { t } = useLang();

const styles = CITATION_STYLES;
const activeStyle = ref<CitationStyle>("apa");
const copied = ref(false);
const copyFailed = ref(false);
const statusMessage = ref("");
let copyTimer: ReturnType<typeof setTimeout> | undefined;

const citationText = computed(() =>
	formatCitation(
		{
			title: props.title,
			url: props.url,
			author: props.author,
			siteName: props.siteName,
			publishedAt: props.publishedAt,
			slug: props.slug,
		},
		activeStyle.value,
	),
);

const copyLabel = computed(() => {
	if (copied.value) return t("post.citation.copied");
	if (copyFailed.value) return t("post.citation.copyFailed");
	return t("post.citation.copy");
});

async function copyCitation(): Promise<void> {
	const ok = await copyToClipboard(citationText.value);
	copied.value = ok;
	copyFailed.value = !ok;
	statusMessage.value = ok ? t("post.citation.copied") : t("post.citation.copyFailed");
	if (copyTimer) clearTimeout(copyTimer);
	copyTimer = setTimeout(() => {
		copied.value = false;
		copyFailed.value = false;
	}, 2000);
}

function onTabKeydown(event: KeyboardEvent, index: number): void {
	const keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
	if (!keys.includes(event.key)) return;
	event.preventDefault();
	let next = index;
	if (event.key === "ArrowLeft") next = (index - 1 + styles.length) % styles.length;
	else if (event.key === "ArrowRight") next = (index + 1) % styles.length;
	else if (event.key === "Home") next = 0;
	else if (event.key === "End") next = styles.length - 1;
	const nextStyle = styles[next];
	if (!nextStyle) return;
	activeStyle.value = nextStyle;
	const tablist = (event.currentTarget as HTMLElement | null)?.parentElement;
	tablist?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
}

onUnmounted(() => {
	if (copyTimer) clearTimeout(copyTimer);
});
</script>

<template>
	<section
		data-testid="article-citation"
		class="mt-8 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-slate-50/80 to-transparent dark:from-slate-900/30 p-5"
		:aria-label="t('post.citation.title')"
	>
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<h2 class="text-sm font-semibold text-gray-800 dark:text-gray-200 flex items-center gap-2">
				<Icon icon="lucide:quote" class="w-4 h-4 text-slate-500" />
				{{ t("post.citation.title") }}
			</h2>
			<div
				role="tablist"
				:aria-label="t('post.citation.title')"
				class="inline-flex rounded-lg bg-gray-100 dark:bg-gray-800 p-1"
			>
				<button
					v-for="(style, index) in styles"
					:key="style"
					type="button"
					role="tab"
					:data-testid="`citation-tab-${style}`"
					:aria-selected="activeStyle === style ? 'true' : 'false'"
					:tabindex="activeStyle === style ? 0 : -1"
					class="px-2.5 py-1 text-xs font-medium rounded-md transition-colors"
					:class="
						activeStyle === style
							? 'bg-white dark:bg-gray-900 text-gray-900 dark:text-gray-100 shadow-sm'
							: 'text-gray-500 dark:text-gray-400 hover:text-gray-800 dark:hover:text-gray-200'
					"
					@click="activeStyle = style"
					@keydown="onTabKeydown($event, index)"
				>
					{{ t(`post.citation.styles.${style}`) }}
				</button>
			</div>
		</div>
		<pre
			data-testid="citation-text"
			class="whitespace-pre-wrap break-words rounded-xl bg-white/80 dark:bg-gray-900/70 border border-gray-100 dark:border-gray-800 px-3 py-2.5 text-xs leading-relaxed text-gray-700 dark:text-gray-300 font-mono"
			>{{ citationText }}</pre>
		<div class="mt-3 flex items-center gap-3">
			<button
				type="button"
				data-testid="copy-citation"
				class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
				:aria-label="copyLabel"
				:title="copyLabel"
				@click="copyCitation"
			>
				<Icon
					:icon="copied ? 'lucide:check' : copyFailed ? 'lucide:x' : 'lucide:clipboard-copy'"
					class="w-3.5 h-3.5"
					:class="copied ? 'text-emerald-600' : copyFailed ? 'text-red-500' : ''"
				/>
				{{ copyLabel }}
			</button>
			<span class="sr-only" role="status" aria-live="polite">{{ statusMessage }}</span>
		</div>
	</section>
</template>
