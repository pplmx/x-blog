<script setup lang="ts">
import type { PublicWebmentionListResponse } from "~~/api/public/webmentions";
import { useLang } from "~~/composables/useLang";

defineProps<{ items: PublicWebmentionListResponse["items"] }>();

const { t } = useLang();

function webmentionSourceHost(url: string): string {
	try {
		return new URL(url).host;
	} catch {
		return url;
	}
}
</script>

<template>
	<section class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800">
		<h2 class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2">
			<Icon icon="lucide:at-sign" class="w-5 h-5 text-emerald-500" />
			{{ t("post.webmentions") }}
		</h2>
		<ul class="grid gap-3 sm:grid-cols-2">
			<li v-for="mention in items" :key="mention.id">
				<a
					:href="mention.source_url"
					target="_blank"
					rel="noopener noreferrer nofollow ugc"
					class="block p-4 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-emerald-200 dark:hover:border-emerald-800 hover:shadow-sm transition-all duration-200"
				>
					<span class="block font-medium text-gray-900 dark:text-gray-100 line-clamp-2 break-words">
						{{ mention.source_title || webmentionSourceHost(mention.source_url) }}
					</span>
					<span class="mt-1 block text-xs text-gray-500 dark:text-gray-400 break-all">
						{{ webmentionSourceHost(mention.source_url) }}
					</span>
				</a>
			</li>
		</ul>
	</section>
</template>
