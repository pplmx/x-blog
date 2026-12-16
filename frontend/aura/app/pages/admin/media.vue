<!--
  Admin Media Library — grid of every uploaded image.
  Browse (newest first), search by filename, copy URL to paste into a
  post, and delete images that are not referenced by any post — singly or in a
  multi-select batch. Filesystem-backed: the listing comes from the
  backend media API which walks static/uploads/ and reports reference status
  from one scan of post content + cover_image.
-->
<script setup lang="ts">
import {
	batchDeleteAdminMediaFiles,
	deleteAdminMediaFile,
	updateAdminMediaMetadata,
	useAdminMedia,
} from "~~/api/admin/media";
import type { MediaMetadata, UploadFileInfo } from "~~/api/contracts/media";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

// Compact date for the grid cell: honor the selected site
// language, not the browser's — every other admin grid passes the app locale
// (readers.vue/newsletter.vue pattern).
function formatDate(value: string): string {
	const d = parseApiDate(value);
	if (!d) return "—";
	return d.toLocaleDateString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
	});
}

useHead({ title: computed(() => t("admin.media.seoTitle")) });

const currentPage = ref(1);
const pageSize = 60;
// Debounced filename search: the input ref updates instantly, the query ref
// settles 300ms after the last keystroke so each keystroke doesn't fire a
// request. Both refs feed the computed listing path.
// Content-health deep links pass ?q=<filename> to land on the matching upload.
const route = useRoute();
const initialQuery = typeof route.query.q === "string" ? route.query.q : "";
const searchInput = ref(initialQuery);
const searchQ = ref(initialQuery);
const q = computed(() => searchQ.value);
// Debounce + copied-flash timers are tracked here so onUnmounted can clear them
//: a 300ms search debounce armed right before an SPA
// navigation away would otherwise fire on the unmounted instance, mutate
// searchQ/currentPage and issue a stray refetch. The copyUrl flashes are
// one-shots but clearing them is free and avoids late setState warnings.
let searchTimer: ReturnType<typeof setTimeout> | undefined;
const copyTimers = new Set<ReturnType<typeof setTimeout>>();
function onSearchInput() {
	clearTimeout(searchTimer);
	searchTimer = setTimeout(() => {
		searchQ.value = searchInput.value;
		currentPage.value = 1; // a new filter starts from the first page
	}, 300);
}

const { data, pending, error, refresh } = await useAdminMedia(currentPage, pageSize, searchQ);
const items = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.pagination?.total ?? 0);
const totalPages = computed(() => data.value?.pagination?.total_pages ?? 0);
// Library-wide storage total (originals + derivatives, independent of search
// and pagination). Older/mocked responses may omit it — hide the line instead
// of rendering "NaN" storage.
const libraryStorage = computed<number | null>(() => {
	const value = data.value?.total_storage_bytes;
	return typeof value === "number" && Number.isFinite(value) ? value : null;
});

// Tear down the debounce + copied-flash timers with the page:
// an in-flight timer firing after SPA navigation mutates refs on a dead
// instance and issues a stray request.
onUnmounted(() => {
	clearTimeout(searchTimer);
	for (const timer of copyTimers) clearTimeout(timer);
	copyTimers.clear();
});

// Per-PATH in-flight single-delete markers keyed by URL. Keeping them per row
// (not one global `isDeleting` that disables the whole grid) means one card's
// in-flight delete doesn't freeze the others — and the frozen-grid variant
// made the re-entry guard untestable, since happy-dom swallows clicks on
// disabled buttons (deep-dive).
const deletingUrls = ref(new Set<string>());
const actionError = ref<string | null>(null);
const copiedUrl = ref<string | null>(null);
const copiedMarkdownUrl = ref<string | null>(null);

interface MediaMetadataDraft {
	alt_text: string;
	caption: string;
}

const metadataDrafts = reactive<Record<string, MediaMetadataDraft>>({});
const savedMetadata = reactive<Record<string, MediaMetadataDraft>>({});
const metadataSaving = ref(new Set<string>());
const metadataSavedUrls = ref(new Set<string>());
const metadataErrors = reactive<Record<string, string | null>>({});

function metadataDraft(item: UploadFileInfo): MediaMetadataDraft {
	let draft = metadataDrafts[item.url];
	if (!draft) {
		draft = { alt_text: item.alt_text ?? "", caption: item.caption ?? "" };
		metadataDrafts[item.url] = draft;
	}
	return draft;
}

function savedMetadataFor(item: UploadFileInfo): MediaMetadataDraft {
	let saved = savedMetadata[item.url];
	if (!saved) {
		saved = { alt_text: item.alt_text ?? "", caption: item.caption ?? "" };
		savedMetadata[item.url] = saved;
	}
	return saved;
}

function clearMetadataStatus(item: UploadFileInfo) {
	metadataSavedUrls.value.delete(item.url);
	metadataErrors[item.url] = null;
}

async function saveMetadata(item: UploadFileInfo) {
	if (metadataSaving.value.has(item.url)) return;
	const draft = metadataDraft(item);
	metadataSaving.value.add(item.url);
	metadataErrors[item.url] = null;
	metadataSavedUrls.value.delete(item.url);
	try {
		const response = await updateAdminMediaMetadata(item, {
			alt_text: draft.alt_text,
			caption: draft.caption,
		});
		const saved: Partial<MediaMetadata> = response ?? {};
		const next = {
			alt_text: saved.alt_text ?? draft.alt_text.trim(),
			caption: saved.caption ?? draft.caption.trim(),
		};
		savedMetadata[item.url] = { ...next };
		metadataDrafts[item.url] = { ...next };
		item.alt_text = next.alt_text;
		item.caption = next.caption;
		metadataSavedUrls.value.add(item.url);
	} catch (e) {
		metadataErrors[item.url] = apiErrorMessage(e, t("admin.media.metadataSaveFailed"));
	} finally {
		metadataSaving.value.delete(item.url);
	}
}

// Bulk-delete selection: the URLs of the deletable cards the admin
// has ticked. Only unreferenced images get a checkbox (referenced ones are
// undeletable, so they are never selectable); the selection resets on page or
// search change so a ticked card can't be silently swept into a later batch.
const selected = ref<string[]>([]);
const selectedCount = computed(() => selected.value.length);
function isSelected(item: UploadFileInfo): boolean {
	return selected.value.includes(item.url);
}
function toggleSelect(item: UploadFileInfo) {
	selected.value = selected.value.includes(item.url)
		? selected.value.filter((u) => u !== item.url)
		: [...selected.value, item.url];
}
watch([currentPage, searchQ], () => {
	selected.value = [];
});

const batchDeleting = ref(false);
async function handleBatchDelete() {
	// A batch delete and a single-row delete must not run concurrently: their
	// refreshes interleave, and a file in both batches would double-delete
	// (404 on the second). Single-flight both paths (deep-dive).
	if (selectedCount.value === 0 || batchDeleting.value || deletingUrls.value.size > 0) return;
	if (!confirm(t("admin.media.confirmBatchDelete", { n: selectedCount.value }))) return;
	batchDeleting.value = true;
	actionError.value = null;
	try {
		await batchDeleteAdminMediaFiles([...selected.value]);
		selected.value = [];
		await refresh();
		// Deleting the last item of the last page strands on an out-of-range
		// page showing a false "empty" — clamping currentPage re-runs the
		// reactive listing path (deep-dive re-audit).
		if (currentPage.value > totalPages.value && totalPages.value >= 1) {
			currentPage.value = totalPages.value;
		}
	} catch (e) {
		// apiErrorMessage: an HTTP failure's e.message is only ofetch's technical
		// string (leaks the API URL in a wrong-language line) — backend envelope
		// when readable, else the localized fallback.
		actionError.value = apiErrorMessage(e, t("admin.media.deleteFailed"));
	} finally {
		batchDeleting.value = false;
	}
}

function imageUrl(item: UploadFileInfo): string {
	const config = useRuntimeConfig();
	return `${config.public.apiUrl}${item.url}`;
}

function formatSize(bytes: number | null | undefined): string {
	if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "—";
	if (bytes < 1024) return `${bytes} B`;
	if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
	return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

type MediaDerivative = NonNullable<UploadFileInfo["derivatives"]>[number];

function itemDerivatives(item: UploadFileInfo): MediaDerivative[] {
	return item.derivatives ?? [];
}

// API supplies available_widths/available_formats, but fall back to deriving
// them from the derivative rows so older/missing metadata still renders.
function itemFormats(item: UploadFileInfo): string[] {
	const declared = (item.available_formats ?? []).filter(Boolean);
	if (declared.length > 0) return declared;
	return [
		...new Set(
			itemDerivatives(item)
				.map((d) => d.format)
				.filter(Boolean),
		),
	];
}

function itemWidths(item: UploadFileInfo): number[] {
	const declared = (item.available_widths ?? []).filter((w) => typeof w === "number");
	if (declared.length > 0) return [...declared].sort((a, b) => a - b);
	return [
		...new Set(
			itemDerivatives(item)
				.map((d) => d.width)
				.filter((w): w is number => typeof w === "number"),
		),
	].sort((a, b) => a - b);
}

function hasVariants(item: UploadFileInfo): boolean {
	return (
		itemDerivatives(item).length > 0 || itemFormats(item).length > 0 || itemWidths(item).length > 0
	);
}

function variantLabel(derivative: MediaDerivative): string {
	const parts: string[] = [];
	if (derivative.format) parts.push(derivative.format.toUpperCase());
	if (typeof derivative.width === "number" && Number.isFinite(derivative.width)) {
		parts.push(`${derivative.width}px`);
	}
	const size = formatSize(derivative.size);
	if (size !== "—") parts.push(size);
	return parts.length > 0 ? parts.join(" · ") : "—";
}

function itemTotal(item: UploadFileInfo): number | null {
	if (typeof item.total_size === "number" && Number.isFinite(item.total_size)) {
		return item.total_size;
	}
	const derivativeSizes = itemDerivatives(item).map((d) => d.size);
	const knownDerivativeSizes = derivativeSizes.filter(
		(size): size is number => typeof size === "number" && Number.isFinite(size),
	);
	if (typeof item.size !== "number" && knownDerivativeSizes.length === 0) return null;
	const original = typeof item.size === "number" && Number.isFinite(item.size) ? item.size : 0;
	return original + knownDerivativeSizes.reduce((sum, size) => sum + size, 0);
}

async function copyToClipboard(value: string) {
	try {
		await navigator.clipboard.writeText(value);
	} catch {
		// Clipboard API can be unavailable (non-secure context); fall back to
		// selecting the value in an input so the author can copy manually.
		const fallback = document.createElement("input");
		fallback.value = value;
		document.body.appendChild(fallback);
		fallback.select();
		document.execCommand("copy");
		document.body.removeChild(fallback);
	}
}

function flashCopied(target: { value: string | null }, url: string) {
	target.value = url;
	const timer = setTimeout(() => {
		copyTimers.delete(timer);
		if (target.value === url) target.value = null;
	}, 1500);
	copyTimers.add(timer);
}

async function copyUrl(item: UploadFileInfo) {
	await copyToClipboard(item.url);
	flashCopied(copiedUrl, item.url);
}

async function copyMarkdown(item: UploadFileInfo) {
	const alt = savedMetadataFor(item)
		.alt_text.replaceAll("\\", "\\\\")
		.replaceAll("[", "\\[")
		.replaceAll("]", "\\]");
	await copyToClipboard(`![${alt}](${item.url})`);
	flashCopied(copiedMarkdownUrl, item.url);
}

async function handleDelete(item: UploadFileInfo) {
	// Re-entry guard for the handler itself: this row's delete button disables
	// while the request is in flight, but a duplicate click queued in the same
	// tick still reaches the handler (and happy-dom suppresses clicks on the
	// disabled button, making the guard the only real protection) — and a
	// single delete never runs concurrently with a batch delete. (deep-dive,
	//; same class as the editor Save.)
	if (deletingUrls.value.has(item.url) || batchDeleting.value) return;
	if (!confirm(t("admin.media.confirmDelete"))) return;
	deletingUrls.value.add(item.url);
	actionError.value = null;
	try {
		await deleteAdminMediaFile(item);
		// A card that was BOTH ticked for the bulk selection and single-deleted
		// must leave the selection — otherwise "已选 N 张" counts a deleted file
		// and 删除选中 operates on a phantom (review finding on the
		// batch path already resets selection on success).
		if (selected.value.includes(item.url)) {
			selected.value = selected.value.filter((u) => u !== item.url);
		}
		await refresh();
		// Clamp an out-of-range page after deleting the last item of the last
		// page (see handleBatchDelete); currentPage change re-fetches.
		if (currentPage.value > totalPages.value && totalPages.value >= 1) {
			currentPage.value = totalPages.value;
		}
	} catch (e) {
		// apiErrorMessage: an HTTP failure's e.message is only ofetch's technical
		// string (leaks the API URL in a wrong-language line) — backend envelope
		// when readable, else the localized fallback.
		actionError.value = apiErrorMessage(e, t("admin.media.deleteFailed"));
	} finally {
		deletingUrls.value.delete(item.url);
	}
}

function goToPage(page: number) {
	// Re-entry guard during the in-flight refetch: currentPage
	// drives useAdminMedia's reactive path, but useFetch's pending flag updates
	// on the NEXT render — a rapid double-click on Next could otherwise advance
	// two pages before the button disabled (the grid flashing "Loading"
	// between). Mirrors components/MediaPickerModal.goToPage.
	if (pending.value || page < 1 || page > totalPages.value) return;
	// Setting currentPage re-runs the computed listing path (useFetch watches
	// it), so there's no manual refresh here — a click refetches automatically.
	currentPage.value = page;
}
</script>

<template>
	<div>
		<div class="mb-8">
			<h1
				class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
			>
				{{ t("admin.media.title") }}
			</h1>
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
				{{ t("admin.media.summary", { n: total }) }}
			</p>
			<p
				v-if="libraryStorage !== null"
				class="text-sm text-gray-500 dark:text-gray-400 mt-0.5"
				data-testid="library-storage"
			>
				{{ t("admin.media.libraryStorage", { size: formatSize(libraryStorage) }) }}
			</p>
		</div>

		<div class="mb-4 flex flex-wrap items-center gap-3">
			<div class="max-w-sm flex-1 min-w-56">
				<input
					v-model="searchInput"
					type="search"
					:placeholder="t('admin.media.searchPlaceholder')"
					:aria-label="t('admin.media.searchPlaceholder')"
					class="w-full px-3 py-2 text-sm rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
					@input="onSearchInput"
				/>
			</div>
			<div v-if="selectedCount > 0" class="flex items-center gap-2">
				<span class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.media.selectedCount", { n: selectedCount }) }}
				</span>
				<button
					type="button"
					:disabled="batchDeleting"
					class="px-3 py-2 text-sm rounded-xl bg-red-600 text-white hover:bg-red-700 disabled:opacity-50 transition-colors"
					@click="handleBatchDelete"
				>
					{{ t("admin.media.deleteSelected") }}
				</button>
			</div>
		</div>

		<div
			v-if="actionError"
			role="alert"
			class="mb-4 p-3 bg-red-50 dark:bg-red-900/30 text-red-700 dark:text-red-400 rounded-xl text-sm"
		>
			{{ actionError }}
		</div>

		<!-- pending / error / empty / grid are one mutually-exclusive chain: a failed
         fetch must never render alongside the empty state ("Failed to load media"
         + "No uploads yet" was the pre-fix double render), and it gets a Retry
         affordance instead of being a reload-only dead end. -->
		<div
			v-if="pending"
			class="py-16 text-center text-gray-500 dark:text-gray-400 text-sm"
			role="status"
		>
			{{ t("admin.media.loading") }}
		</div>

		<div v-else-if="error" class="py-16 text-center" role="alert">
			<Icon
				icon="lucide:alert-circle"
				class="w-12 h-12 mx-auto mb-4 text-gray-300 dark:text-gray-600"
			/>
			<p class="mb-4 text-sm text-red-600 dark:text-red-400">{{ t("admin.media.loadFailed") }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div v-else-if="items.length === 0" class="py-16 text-center">
			<Icon icon="lucide:image" class="w-12 h-12 mx-auto text-gray-300 dark:text-gray-600" />
			<h2 class="mt-4 text-lg font-semibold text-gray-700 dark:text-gray-300">
				{{ q ? t("admin.media.searchEmpty.title") : t("admin.media.empty.title") }}
			</h2>
			<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
				{{ q ? t("admin.media.searchEmpty.hint") : t("admin.media.empty.hint") }}
			</p>
		</div>

		<div v-else class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
			<div
				v-for="item in items"
				:key="item.url"
				class="group rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 overflow-hidden flex flex-col"
			>
				<div
					class="relative aspect-video bg-gray-100 dark:bg-gray-900 flex items-center justify-center overflow-hidden"
				>
					<img
						:src="imageUrl(item)"
						:alt="savedMetadataFor(item).alt_text || item.filename"
						loading="lazy"
						class="w-full h-full object-contain"
					/>
					<span
						class="absolute top-2 left-2 text-[10px] px-2 py-0.5 rounded-full font-medium"
						:class="
							item.referenced
								? 'bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300'
								: 'bg-gray-100 dark:bg-gray-700/60 text-gray-600 dark:text-gray-300'
						"
						:title="
							item.referenced
								? t('admin.media.referencedTitle', { n: item.referencing_posts.length })
								: undefined
						"
					>
						{{ item.referenced ? t("admin.media.referenced") : t("admin.media.unreferenced") }}
					</span>
					<!-- Bulk-delete selection: only unreferenced cards are
               selectable — referenced images cannot be deleted anyway. -->
					<button
						v-if="!item.referenced"
						type="button"
						:aria-label="t('admin.media.select')"
						class="absolute top-2 right-2 w-6 h-6 flex items-center justify-center rounded-md bg-white/90 dark:bg-gray-900/90 text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400"
						@click.stop="toggleSelect(item)"
					>
						<Icon
							:icon="isSelected(item) ? 'lucide:check-square' : 'lucide:square'"
							class="w-4 h-4"
						/>
					</button>
				</div>

				<div class="p-3 flex-1 flex flex-col gap-1">
					<div class="text-xs text-gray-600 dark:text-gray-300 truncate" :title="item.filename">
						{{ item.filename }}
					</div>
					<div class="text-[11px] text-gray-500 dark:text-gray-400">
						{{
							item.width && item.height
								? t("admin.media.dimensions", { width: item.width, height: item.height }) + " · "
								: ""
						}}
						{{ formatSize(item.size) }}
					</div>
					<div class="text-[11px] text-gray-500 dark:text-gray-400 space-y-0.5">
						<template v-if="hasVariants(item)">
							<div>
								{{
									t("admin.media.variantsSummary", {
										formats: itemFormats(item)
											.map((f) => f.toUpperCase())
											.join(" / "),
										widths: itemWidths(item)
											.map((w) => `${w}px`)
											.join(" / "),
									})
								}}
							</div>
							<ul v-if="itemDerivatives(item).length > 0" class="space-y-0.5">
								<li v-for="(derivative, idx) in itemDerivatives(item)" :key="derivative.url ?? idx">
									{{ variantLabel(derivative) }}
								</li>
							</ul>
						</template>
						<div v-else>{{ t("admin.media.noVariants") }}</div>
					</div>
					<div class="text-[11px] font-medium text-gray-600 dark:text-gray-300">
						{{ t("admin.media.itemTotal", { size: formatSize(itemTotal(item)) }) }}
					</div>
					<div class="text-[11px] text-gray-500 dark:text-gray-400">
						{{ t("admin.media.uploadedAt", { date: formatDate(item.uploaded_at) }) }}
					</div>

					<div class="mt-2 space-y-1.5">
						<label class="block text-[11px] text-gray-500 dark:text-gray-400">
							<span>{{ t("admin.media.altLabel") }}</span>
							<input
								v-model="metadataDraft(item).alt_text"
								name="alt_text"
								type="text"
								:aria-label="t('admin.media.altLabel')"
								:placeholder="t('admin.media.altPlaceholder')"
								class="mt-0.5 w-full px-2 py-1 text-xs rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
								@input="clearMetadataStatus(item)"
							/>
						</label>
						<label class="block text-[11px] text-gray-500 dark:text-gray-400">
							<span>{{ t("admin.media.captionLabel") }}</span>
							<textarea
								v-model="metadataDraft(item).caption"
								name="caption"
								rows="2"
								:aria-label="t('admin.media.captionLabel')"
								:placeholder="t('admin.media.captionPlaceholder')"
								class="mt-0.5 w-full px-2 py-1 text-xs rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
								@input="clearMetadataStatus(item)"
							/>
						</label>
						<div class="flex items-center gap-1.5">
							<button
								type="button"
								:disabled="metadataSaving.has(item.url)"
								class="text-xs px-2 py-1 rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
								@click="saveMetadata(item)"
							>
								{{
									metadataSaving.has(item.url)
										? t("admin.media.savingMetadata")
										: t("admin.media.saveMetadata")
								}}
							</button>
							<span
								v-if="metadataSavedUrls.has(item.url)"
								role="status"
								class="text-[11px] text-green-600 dark:text-green-400"
							>
								{{ t("admin.media.metadataSaved") }}
							</span>
						</div>
						<p
							v-if="metadataErrors[item.url]"
							role="alert"
							class="text-[11px] text-red-600 dark:text-red-400"
						>
							{{ metadataErrors[item.url] }}
						</p>
					</div>

					<div class="mt-auto pt-2 flex flex-wrap gap-1.5">
						<button
							type="button"
							class="flex-1 text-xs px-2 py-1.5 rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
							@click="copyUrl(item)"
						>
							{{ copiedUrl === item.url ? t("admin.media.copied") : t("admin.media.copyUrl") }}
						</button>
						<button
							type="button"
							class="flex-1 text-xs px-2 py-1.5 rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
							@click="copyMarkdown(item)"
						>
							{{
								copiedMarkdownUrl === item.url
									? t("admin.media.markdownCopied")
									: t("admin.media.copyMarkdown")
							}}
						</button>
						<button
							type="button"
							:disabled="item.referenced || deletingUrls.has(item.url)"
							class="text-xs px-2 py-1.5 rounded-lg bg-red-50 dark:bg-red-900/30 text-red-600 dark:text-red-400 hover:bg-red-100 dark:hover:bg-red-900/50 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
							:title="
								item.referenced
									? t('admin.media.referencedTitle', { n: item.referencing_posts.length })
									: undefined
							"
							@click="handleDelete(item)"
						>
							{{ t("admin.media.delete") }}
						</button>
					</div>
				</div>
			</div>
		</div>

		<div v-if="totalPages > 1" class="mt-6 flex items-center justify-between">
			<button
				type="button"
				:disabled="pending || currentPage === 1"
				class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
				@click="goToPage(currentPage - 1)"
			>
				{{ t("admin.media.pagination.prev") }}
			</button>
			<span class="text-sm text-gray-500 dark:text-gray-400"
				>{{ currentPage }} / {{ totalPages }}</span
			>
			<button
				type="button"
				:disabled="pending || currentPage >= totalPages"
				class="px-3 py-1.5 text-sm rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 disabled:opacity-40 transition-colors"
				@click="goToPage(currentPage + 1)"
			>
				{{ t("admin.media.pagination.next") }}
			</button>
		</div>
	</div>
</template>
