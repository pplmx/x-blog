<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { formatPostDate } from "~~/composables/apiDate";
import {
	type OfflinePost,
	type OfflineStorageInfo,
	clearOfflineRuntimeCache,
	offlineSaveSupported,
	readOfflineStorageInfo,
	useOfflinePosts,
} from "~~/composables/useOfflinePosts";

const { t, locale } = useLang();
const { posts, isAvailable, isPending, refreshOfflineStatus, savePost, removePost } =
	useOfflinePosts();

useSeo(() => ({
	title: t("offline.seoTitle"),
	description: t("offline.seoDesc"),
	path: "/offline",
	// Device-local library: the SSR shell is always empty.
	noindex: true,
}));

const loading = ref(true);
const supported = ref(true);
const actionError = ref<string | null>(null);
const storageInfo = ref<OfflineStorageInfo | null>(null);
const clearingRuntime = ref(false);
const availableCount = computed(() => posts.value.filter((post) => isAvailable(post.slug)).length);
const searchQuery = ref("");
const searchText = computed(() => searchQuery.value.trim().toLowerCase());
const searching = computed(() => searchText.value.length > 0);
const filteredPosts = computed(() => {
	if (!searchText.value) return posts.value;
	return posts.value.filter(
		(post) =>
			post.title.toLowerCase().includes(searchText.value) ||
			post.slug.toLowerCase().includes(searchText.value),
	);
});

function formatBytes(bytes: number): string {
	if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
	const units = ["B", "KB", "MB", "GB"];
	let value = bytes;
	let unit = 0;
	while (value >= 1024 && unit < units.length - 1) {
		value /= 1024;
		unit += 1;
	}
	return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

const storageSummary = computed(() => {
	if (!storageInfo.value) return null;
	const parts: string[] = [];
	if (storageInfo.value.entries !== null) {
		parts.push(t("offline.storageEntries", { count: storageInfo.value.entries }));
	}
	if (storageInfo.value.runtimeEntries !== null) {
		parts.push(t("offline.storageRuntime", { count: storageInfo.value.runtimeEntries }));
	}
	if (storageInfo.value.usage !== null) {
		parts.push(t("offline.storageUsage", { size: formatBytes(storageInfo.value.usage) }));
	}
	return parts.length > 0 ? parts.join(" · ") : null;
});

async function refreshStorage() {
	storageInfo.value = await readOfflineStorageInfo();
}

async function handleClearRuntime() {
	if (clearingRuntime.value) return;
	actionError.value = null;
	clearingRuntime.value = true;
	try {
		const cleared = await clearOfflineRuntimeCache();
		if (!cleared) {
			actionError.value = t("offline.clearRuntimeFailed");
			return;
		}
		await refreshStorage();
	} finally {
		clearingRuntime.value = false;
	}
}

onMounted(async () => {
	supported.value = offlineSaveSupported();
	await Promise.all([refreshOfflineStatus(), refreshStorage()]);
	loading.value = false;
});

async function handleSave(post: OfflinePost) {
	actionError.value = null;
	const ok = await savePost({ slug: post.slug, title: post.title });
	if (!ok) actionError.value = t("offline.saveFailed");
	await refreshStorage();
}

async function handleRemove(post: OfflinePost) {
	actionError.value = null;
	await removePost(post.slug);
	await refreshStorage();
}

async function refresh() {
	actionError.value = null;
	await Promise.all([refreshOfflineStatus(), refreshStorage()]);
}
</script>

<template>
	<div class="max-w-4xl mx-auto px-4 py-12">
		<header class="mb-8 flex flex-wrap items-start justify-between gap-4">
			<div>
				<h1
					class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("offline.title") }}
				</h1>
				<p class="mt-2 text-sm text-gray-500 dark:text-gray-400">{{ t("offline.subtitle") }}</p>
				<p v-if="posts.length > 0" class="mt-2 text-sm text-gray-600 dark:text-gray-300">
					{{ t("offline.summary", { available: availableCount, total: posts.length }) }}
				</p>
				<p
					v-if="storageSummary"
					data-testid="offline-storage"
					class="mt-1 text-xs text-gray-500 dark:text-gray-400"
				>
					{{ storageSummary }}
				</p>
				<p
					v-if="supported && storageInfo && storageInfo.runtimeEntries"
					class="mt-1 text-xs text-gray-500 dark:text-gray-400"
				>
					{{ t("offline.clearRuntimeHint") }}
				</p>
			</div>
			<div class="flex flex-wrap items-center gap-2">
				<button
					v-if="supported && storageInfo && storageInfo.runtimeEntries"
					type="button"
					data-testid="offline-clear-runtime"
					:disabled="loading || clearingRuntime"
					class="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-xl border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
					@click="handleClearRuntime"
				>
					<Icon
						:icon="clearingRuntime ? 'lucide:loader-2' : 'lucide:eraser'"
						class="w-4 h-4"
						:class="{ 'animate-spin': clearingRuntime }"
					/>
					{{ clearingRuntime ? t("offline.clearingRuntime") : t("offline.clearRuntime") }}
				</button>
				<button
					type="button"
					data-testid="offline-refresh"
					class="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-xl border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
					:disabled="loading"
					@click="refresh"
				>
					<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
					{{ t("offline.refresh") }}
				</button>
			</div>
		</header>

		<p
			v-if="!supported"
			role="status"
			data-testid="offline-unsupported"
			class="mb-4 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 px-4 py-3 text-sm text-amber-800 dark:text-amber-200"
		>
			{{ t("offline.supportedNotice") }}
		</p>
		<p
			v-if="actionError"
			role="alert"
			data-testid="offline-action-error"
			class="mb-4 rounded-xl bg-red-50 dark:bg-red-950/30 px-4 py-3 text-sm text-red-700 dark:text-red-300"
		>
			{{ actionError }}
		</p>

		<div v-if="loading" role="status" class="py-16 text-center text-gray-500 dark:text-gray-400">
			<Icon icon="lucide:loader-2" class="w-8 h-8 mx-auto mb-3 animate-spin text-gray-300" />
			<p>{{ t("offline.loading") }}</p>
		</div>
		<div
			v-else-if="posts.length === 0"
			data-testid="offline-empty"
			class="text-center py-16 text-gray-500 dark:text-gray-400"
		>
			<Icon icon="lucide:download" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<p class="text-lg mb-4">{{ t("offline.empty") }}</p>
			<NuxtLink
				to="/"
				class="inline-flex items-center gap-2 px-4 py-2 bg-blue-600 text-white rounded-xl hover:bg-blue-700 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-4 h-4" />
				{{ t("offline.browse") }}
			</NuxtLink>
		</div>
		<div v-else>
			<div class="mb-4 max-w-md">
				<label for="offline-search" class="sr-only">{{ t("offline.searchLabel") }}</label>
				<div class="relative">
					<Icon
						icon="lucide:search"
						class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
					/>
					<input
						id="offline-search"
						v-model="searchQuery"
						type="search"
						data-testid="offline-search"
						autocomplete="off"
						:placeholder="t('offline.searchPlaceholder')"
						class="w-full rounded-xl border border-gray-200 bg-white py-2 pl-9 pr-3 text-sm text-gray-900 placeholder:text-gray-400 focus:border-transparent focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
				</div>
				<p
					v-if="searching"
					data-testid="offline-search-count"
					class="mt-1.5 text-xs text-gray-500 dark:text-gray-400"
				>
					{{ t("offline.searchCount", { shown: filteredPosts.length, total: posts.length }) }}
				</p>
			</div>
			<div
				v-if="filteredPosts.length === 0"
				data-testid="offline-search-empty"
				class="rounded-2xl border border-dashed border-gray-200 dark:border-gray-700 px-4 py-10 text-center text-sm text-gray-500 dark:text-gray-400"
			>
				<p>{{ t("offline.searchEmpty") }}</p>
				<button
					type="button"
					data-testid="offline-search-clear"
					class="mt-3 inline-flex items-center rounded-lg border border-gray-200 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800 transition-colors"
					@click="searchQuery = ''"
				>
					{{ t("offline.clearSearch") }}
				</button>
			</div>
			<ul v-else class="space-y-4">
				<li
					v-for="post in filteredPosts"
					:key="post.slug"
					data-testid="offline-card"
					class="rounded-2xl border border-gray-100 dark:border-gray-800 p-4 flex flex-wrap items-start justify-between gap-4"
				>
					<div class="min-w-0 flex-1">
						<!-- Plain anchor (not NuxtLink): a client-side route change would
               fetch /api JSON, which is never cached; a full document
               navigation lets the service worker serve the cached post HTML. -->
						<a
							:href="post.path"
							class="text-lg font-bold text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						>
							{{ post.title }}
						</a>
						<div
							class="mt-2 flex flex-wrap items-center gap-3 text-xs text-gray-500 dark:text-gray-400"
						>
							<span>{{
								t("offline.savedAt", { date: formatPostDate(post.saved_at, locale) })
							}}</span>
							<span
								v-if="isAvailable(post.slug)"
								:title="t('offline.availableTitle')"
								class="inline-flex items-center gap-1 rounded-full bg-sky-100 dark:bg-sky-900/40 px-2 py-0.5 font-medium text-sky-700 dark:text-sky-300"
							>
								<Icon icon="lucide:wifi-off" class="w-3 h-3" />
								{{ t("offline.available") }}
							</span>
							<span
								v-else
								:title="t('offline.unavailableTitle')"
								class="inline-flex items-center gap-1 rounded-full bg-amber-100 dark:bg-amber-900/40 px-2 py-0.5 font-medium text-amber-700 dark:text-amber-300"
							>
								{{ t("offline.unavailable") }}
							</span>
						</div>
					</div>
					<div class="flex items-center gap-2">
						<button
							type="button"
							:data-testid="`offline-save-${post.slug}`"
							:disabled="!supported || isPending(post.slug)"
							:aria-busy="isPending(post.slug) ? 'true' : 'false'"
							class="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-xl border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-300 hover:bg-sky-50 dark:hover:bg-sky-900/20 hover:text-sky-600 dark:hover:text-sky-300 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
							@click="handleSave(post)"
						>
							<Icon
								:icon="isPending(post.slug) ? 'lucide:loader-2' : 'lucide:refresh-cw'"
								class="w-4 h-4"
								:class="{ 'animate-spin': isPending(post.slug) }"
							/>
							{{
								isPending(post.slug)
									? t("offline.saving")
									: isAvailable(post.slug)
										? t("offline.refreshing")
										: t("offline.resave")
							}}
						</button>
						<button
							type="button"
							:data-testid="`offline-remove-${post.slug}`"
							:title="t('offline.remove')"
							:aria-label="t('offline.remove')"
							:disabled="isPending(post.slug)"
							class="inline-flex items-center justify-center p-2 rounded-xl text-gray-400 hover:text-red-500 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
							@click="handleRemove(post)"
						>
							<Icon icon="lucide:trash-2" class="w-4 h-4" />
						</button>
					</div>
				</li>
			</ul>
		</div>
	</div>
</template>
