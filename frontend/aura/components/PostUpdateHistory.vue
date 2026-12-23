<script setup lang="ts">
import type { PostUpdateEntry } from "~~/api/public/postUpdates";
import { formatPostDate } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";

defineProps<{ entries: PostUpdateEntry[] }>();

const { t, locale } = useLang();

function postUpdateFieldLabel(field: string): string {
	return t(`post.updates.fields.${field}`);
}
</script>

<template>
	<section
		data-testid="post-update-history"
		class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
	>
		<h2 class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2">
			<Icon icon="lucide:history" class="w-5 h-5 text-amber-500" />
			{{ t("post.updates.title") }}
		</h2>
		<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
			{{ t("post.updates.hint") }}
		</p>
		<ol class="mt-4 space-y-3">
			<li
				v-for="entry in entries"
				:key="`${entry.updated_at}-${entry.changed_fields.join(',')}`"
				class="flex flex-wrap items-start gap-x-3 gap-y-1.5 text-sm"
			>
				<time
					:datetime="entry.updated_at"
					class="text-gray-500 dark:text-gray-400 tabular-nums shrink-0"
				>
					{{ formatPostDate(entry.updated_at, locale) }}
				</time>
				<ul class="flex flex-wrap items-center gap-1.5">
					<li
						v-for="field in entry.changed_fields"
						:key="field"
						class="inline-flex items-center rounded-full border border-gray-200 dark:border-gray-700 px-2 py-0.5 text-xs text-gray-600 dark:text-gray-300"
					>
						{{ postUpdateFieldLabel(field) }}
						<span
							v-if="
								field === 'content' && (entry.content_added_lines || entry.content_removed_lines)
							"
							class="ml-1 font-mono text-[11px] text-gray-500 dark:text-gray-400"
						>
							{{
								t("post.updates.contentDelta", {
									added: entry.content_added_lines,
									removed: entry.content_removed_lines,
								})
							}}
						</span>
					</li>
				</ul>
			</li>
		</ol>
	</section>
</template>
