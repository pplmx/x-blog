<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";

import {
	listPostPreviewLinks,
	type PostPreviewLinkSummary,
	revokeAllPostPreviewLinks,
	revokePostPreviewLink,
} from "~~/api/admin/posts";
import { formatDateTime } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { copyToClipboard } from "~~/utils/clipboard";

const props = withDefaults(
	defineProps<{
		postId: number | null;
		previewable: boolean;
		listLinks?: (id: number) => Promise<{ items?: PostPreviewLinkSummary[] }>;
		revokeLink?: (id: number, linkId: number) => Promise<void>;
		revokeAllLinks?: (id: number) => Promise<{ revoked: number }>;
		createLink?: (id: number) => Promise<{ path: string }>;
		i18nPrefix?: string;
		testIdPrefix?: string;
		hintKey?: string;
	}>(),
	{ i18nPrefix: "admin.postEdit" },
);

const { t, locale } = useLang();

const previewLinks = ref<PostPreviewLinkSummary[]>([]);
const previewLinksLoading = ref(false);
const previewLinksError = ref<string | null>(null);
const previewLinksMessage = ref<string | null>(null);
const previewLinksBusy = ref(false);
const previewLinkLoading = ref(false);
const previewLinkMessage = ref<string | null>(null);
const previewLinkFailed = ref(false);
let previewLinkTimer: ReturnType<typeof setTimeout> | null = null;
// Guards stale list responses when the row switch or a newer load overlaps.
const previewLinksRequest = useLatestRequest();

function label(key: string, params?: Record<string, string | number>): string {
	const fullKey = `${props.i18nPrefix}.${key}`;
	return params ? t(fullKey, params) : t(fullKey);
}

function tid(name: string): string | undefined {
	return props.testIdPrefix ? `${props.testIdPrefix}${name}` : undefined;
}

function formatApiTime(iso: string): string {
	return formatDateTime(iso, locale.value, { fallback: iso });
}

async function loadPreviewLinks() {
	const seq = previewLinksRequest.start();
	const id = props.postId;
	if (id == null || !props.previewable) {
		previewLinks.value = [];
		previewLinksLoading.value = false;
		previewLinksError.value = null;
		return;
	}
	previewLinksLoading.value = true;
	previewLinksError.value = null;
	try {
		const response = props.listLinks ? await props.listLinks(id) : await listPostPreviewLinks(id);
		if (!previewLinksRequest.isCurrent(seq) || props.postId !== id) return;
		previewLinks.value = response.items ?? [];
	} catch {
		if (!previewLinksRequest.isCurrent(seq) || props.postId !== id) return;
		previewLinks.value = [];
		previewLinksError.value = label("previewLinksLoadFailed");
	} finally {
		if (previewLinksRequest.isCurrent(seq)) previewLinksLoading.value = false;
	}
}

watch(
	() => [props.postId, props.previewable] as const,
	() => void loadPreviewLinks(),
	{ immediate: true },
);

onBeforeUnmount(() => {
	if (previewLinkTimer) {
		clearTimeout(previewLinkTimer);
		previewLinkTimer = null;
	}
});

async function revokePreviewLink(linkId: number) {
	const id = props.postId;
	if (!id || previewLinksBusy.value) return;
	previewLinksBusy.value = true;
	previewLinksError.value = null;
	previewLinksMessage.value = null;
	try {
		if (props.revokeLink) await props.revokeLink(id, linkId);
		else await revokePostPreviewLink(id, linkId);
		previewLinksMessage.value = label("previewLinkRevoked");
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = label("previewLinksRevokeFailed");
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
		const result = props.revokeAllLinks
			? await props.revokeAllLinks(id)
			: await revokeAllPostPreviewLinks(id);
		previewLinksMessage.value = label("previewLinksRevoked", { n: result.revoked });
		await loadPreviewLinks();
	} catch {
		previewLinksError.value = label("previewLinksRevokeFailed");
	} finally {
		previewLinksBusy.value = false;
	}
}

async function copyPreviewLink() {
	const id = props.postId;
	if (!id || !props.previewable || !props.createLink || previewLinkLoading.value) return;
	if (previewLinkTimer) clearTimeout(previewLinkTimer);
	previewLinkMessage.value = null;
	previewLinkFailed.value = false;
	previewLinkLoading.value = true;
	try {
		const link = await props.createLink(id);
		const copied = await copyToClipboard(new URL(link.path, window.location.origin).toString());
		if (!copied) throw new Error("clipboard unavailable");
		previewLinkMessage.value = label("previewLinkCopied");
		previewLinkTimer = setTimeout(() => {
			previewLinkMessage.value = null;
		}, 4000);
		void loadPreviewLinks();
	} catch {
		previewLinkFailed.value = true;
		previewLinkMessage.value = label("previewLinkFailed");
	} finally {
		previewLinkLoading.value = false;
	}
}

defineExpose({ refresh: loadPreviewLinks });
</script>

<template>
	<section
		v-if="postId && previewable"
		:data-testid="tid('preview-links')"
		class="mt-6 rounded-2xl border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-900 p-5"
	>
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<h2 class="text-sm font-semibold text-gray-900 dark:text-gray-100">
				{{ label("previewLinksTitle") }}
			</h2>
			<div class="flex flex-wrap items-center gap-2">
				<button
					v-if="createLink"
					type="button"
					:data-testid="tid('preview-create')"
					:disabled="previewLinkLoading"
					class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-blue-200 dark:border-blue-800 text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-900/20 disabled:opacity-50 transition-colors"
					@click="copyPreviewLink"
				>
					<Icon
						:icon="previewLinkLoading ? 'lucide:loader-2' : 'lucide:link'"
						class="w-3.5 h-3.5"
						:class="{ 'animate-spin': previewLinkLoading }"
					/>
					{{ label("copyPreviewLink") }}
				</button>
				<button
					v-if="previewLinks.length > 0"
					type="button"
					:data-testid="tid('preview-revoke-all')"
					:disabled="previewLinksBusy"
					class="text-xs text-red-600 dark:text-red-400 hover:underline disabled:opacity-50"
					@click="revokeAllPreviewLinks"
				>
					{{ label("revokeAllPreviewLinks") }}
				</button>
			</div>
		</div>
		<p v-if="hintKey" class="mt-1 text-xs text-gray-500 dark:text-gray-400">
			{{ t(hintKey) }}
		</p>
		<p
			v-if="previewLinkMessage"
			:data-testid="tid('preview-message')"
			:role="previewLinkFailed ? 'alert' : 'status'"
			class="mt-2 text-sm"
			:class="
				previewLinkFailed ? 'text-red-600 dark:text-red-400' : 'text-green-600 dark:text-green-400'
			"
		>
			{{ previewLinkMessage }}
		</p>

		<p v-if="previewLinksLoading" class="text-sm text-gray-500 dark:text-gray-400">
			{{ label("previewLinksLoading") }}
		</p>
		<template v-else>
			<p v-if="previewLinksError" role="alert" class="text-sm text-red-600 dark:text-red-400">
				{{ previewLinksError }}
			</p>
			<p v-else-if="previewLinks.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
				{{ label("previewLinksEmpty") }}
			</p>
			<ul v-if="previewLinks.length > 0" class="space-y-2">
				<li
					v-for="link in previewLinks"
					:key="link.id"
					:data-testid="tid('preview-link-row')"
					class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-gray-100 dark:border-gray-800 px-3 py-2"
				>
					<div class="text-xs text-gray-600 dark:text-gray-400">
						<span>{{
							label("previewLinkCreatedAt", {
								time: formatApiTime(link.created_at),
							})
						}}</span>
						<span class="mx-1">·</span>
						<span>{{
							label("previewLinkExpiresAt", {
								time: formatApiTime(link.expires_at),
							})
						}}</span>
					</div>
					<button
						type="button"
						:data-testid="tid('preview-revoke')"
						:disabled="previewLinksBusy"
						class="text-xs px-2 py-1 rounded-lg border border-red-200 dark:border-red-800 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-900/20 disabled:opacity-50"
						@click="revokePreviewLink(link.id)"
					>
						{{ label("revokePreviewLink") }}
					</button>
				</li>
			</ul>
			<p
				v-if="previewLinksMessage"
				:data-testid="tid('preview-list-message')"
				role="status"
				class="mt-2 text-xs text-green-600 dark:text-green-400"
			>
				{{ previewLinksMessage }}
			</p>
		</template>
	</section>
</template>
