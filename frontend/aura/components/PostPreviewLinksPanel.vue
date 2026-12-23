<script setup lang="ts">
import { ref, watch } from "vue";

import {
	listPostPreviewLinks,
	type PostPreviewLinkSummary,
	revokeAllPostPreviewLinks,
	revokePostPreviewLink,
} from "~~/api/admin/posts";
import { formatDateTime } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";
import { useLatestRequest } from "~~/composables/useLatestRequest";

const props = defineProps<{
	postId: number | null;
	previewable: boolean;
}>();

const { t, locale } = useLang();

const previewLinks = ref<PostPreviewLinkSummary[]>([]);
const previewLinksLoading = ref(false);
const previewLinksError = ref<string | null>(null);
const previewLinksMessage = ref<string | null>(null);
const previewLinksBusy = ref(false);
// Guards stale list responses when the post switch or a newer load overlaps.
const previewLinksRequest = useLatestRequest();

function formatApiTime(iso: string): string {
	return formatDateTime(iso, locale.value, { fallback: iso });
}

async function loadPreviewLinks() {
	const seq = previewLinksRequest.start();
	const id = props.postId;
	if (id == null) {
		previewLinks.value = [];
		previewLinksLoading.value = false;
		previewLinksError.value = null;
		return;
	}
	previewLinksLoading.value = true;
	previewLinksError.value = null;
	try {
		const response = await listPostPreviewLinks(id);
		if (!previewLinksRequest.isCurrent(seq) || props.postId !== id) return;
		previewLinks.value = response.items ?? [];
	} catch {
		if (!previewLinksRequest.isCurrent(seq) || props.postId !== id) return;
		previewLinks.value = [];
		previewLinksError.value = t("admin.postEdit.previewLinksLoadFailed");
	} finally {
		if (previewLinksRequest.isCurrent(seq)) previewLinksLoading.value = false;
	}
}

watch(
	() => props.postId,
	() => void loadPreviewLinks(),
	{ immediate: true },
);

async function revokePreviewLink(linkId: number) {
	const id = props.postId;
	if (!id || previewLinksBusy.value) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		await revokePostPreviewLink(id, linkId);
		previewLinksMessage.value = t("admin.postEdit.previewLinkRevoked");
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = t("admin.postEdit.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function revokeAllPreviewLinks() {
	const id = props.postId;
	if (!id || previewLinksBusy.value || previewLinks.value.length === 0) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		const result = await revokeAllPostPreviewLinks(id);
		previewLinksMessage.value = t("admin.postEdit.previewLinksRevoked", {
			n: result.revoked,
		});
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = t("admin.postEdit.previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

defineExpose({ refresh: loadPreviewLinks });
</script>

<template>
	<section
		v-if="postId && previewable"
		class="mt-6 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
	>
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
				{{ t("admin.postEdit.previewLinksTitle") }}
			</h2>
			<button
				v-if="previewLinks.length > 0"
				type="button"
				:disabled="previewLinksBusy"
				class="text-xs text-red-600 dark:text-red-400 hover:underline disabled:opacity-50"
				@click="revokeAllPreviewLinks"
			>
				{{ t("admin.postEdit.revokeAllPreviewLinks") }}
			</button>
		</div>

		<p v-if="previewLinksLoading" class="text-sm text-gray-500 dark:text-gray-400">
			{{ t("admin.postEdit.previewLinksLoading") }}
		</p>
		<template v-else>
			<p v-if="previewLinksError" role="alert" class="text-sm text-red-600 dark:text-red-400">
				{{ previewLinksError }}
			</p>
			<p v-else-if="previewLinks.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.previewLinksEmpty") }}
			</p>
			<ul v-if="previewLinks.length > 0" class="space-y-2">
				<li
					v-for="link in previewLinks"
					:key="link.id"
					class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
				>
					<div class="text-xs text-gray-600 dark:text-gray-400">
						<span>{{
							t("admin.postEdit.previewLinkCreatedAt", {
								time: formatApiTime(link.created_at),
							})
						}}</span>
						<span class="mx-1">·</span>
						<span>{{
							t("admin.postEdit.previewLinkExpiresAt", {
								time: formatApiTime(link.expires_at),
							})
						}}</span>
					</div>
					<button
						type="button"
						:disabled="previewLinksBusy"
						class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
						@click="revokePreviewLink(link.id)"
					>
						{{ t("admin.postEdit.revokePreviewLink") }}
					</button>
				</li>
			</ul>
			<p
				v-if="previewLinksMessage"
				role="status"
				class="mt-2 text-xs text-green-600 dark:text-green-400"
			>
				{{ previewLinksMessage }}
			</p>
		</template>
	</section>
</template>
