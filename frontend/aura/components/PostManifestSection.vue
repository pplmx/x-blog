<script setup lang="ts">
import { useLang } from "~~/composables/useLang";

interface ManifestView {
	version: number | null;
	signedAt: string;
	keyId: string;
	canonicalSha256: string;
}

defineProps<{
	view: ManifestView;
	slug: string;
	signedDate: string;
}>();

const { t } = useLang();

function shortHash(value: string): string {
	return value.length <= 16 ? value : `${value.slice(0, 12)}…`;
}
</script>

<template>
	<section
		data-testid="post-publication-manifest"
		class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
	>
		<div class="flex flex-wrap items-start justify-between gap-4">
			<div class="min-w-0">
				<h2 class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2">
					<Icon icon="lucide:badge-check" class="w-5 h-5 text-emerald-500" />
					{{ t("post.manifest.title") }}
				</h2>
				<p class="mt-2 text-sm text-gray-600 dark:text-gray-400 flex flex-wrap gap-x-2">
					<span v-if="view.version != null">
						{{ t("post.manifest.version", { version: view.version }) }}
					</span>
					<span v-if="signedDate">{{ t("post.manifest.signedAt", { date: signedDate }) }}</span>
					<span v-if="view.keyId">{{ view.keyId }}</span>
				</p>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400 font-mono break-all">
					{{ t("post.manifest.canonicalHash") }}:
					<span :title="view.canonicalSha256">{{ shortHash(view.canonicalSha256) }}</span>
				</p>
				<p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
					{{ t("post.manifest.hint") }}
				</p>
			</div>
			<div class="flex flex-wrap items-center gap-2 shrink-0">
				<a
					:href="`/api/posts/${encodeURIComponent(slug)}/manifests/latest`"
					target="_blank"
					rel="noopener noreferrer"
					data-testid="public-manifest-json"
					class="inline-flex items-center gap-1 rounded-lg border border-gray-200 px-4 py-2 text-xs font-medium text-gray-600 hover:border-emerald-200 hover:text-emerald-600 dark:border-gray-700 dark:text-gray-300 dark:hover:border-emerald-800 dark:hover:text-emerald-400 transition-colors"
				>
					<Icon icon="lucide:file-json" class="w-3.5 h-3.5" />
					{{ t("post.manifest.json") }}
				</a>
				<a
					href="/api/publication-manifests/bundle"
					target="_blank"
					rel="noopener noreferrer"
					data-testid="public-manifest-bundle"
					class="inline-flex items-center gap-1 rounded-lg border border-gray-200 px-4 py-2 text-xs font-medium text-gray-600 hover:border-emerald-200 hover:text-emerald-600 dark:border-gray-700 dark:text-gray-300 dark:hover:border-emerald-800 dark:hover:text-emerald-400 transition-colors"
				>
					<Icon icon="lucide:package" class="w-3.5 h-3.5" />
					{{ t("post.manifest.bundle") }}
				</a>
			</div>
		</div>
	</section>
</template>
