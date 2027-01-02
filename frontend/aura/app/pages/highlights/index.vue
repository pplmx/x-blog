<script setup lang="ts">
// /highlights — the signed-in reader's saved passages. Cloud-only: guests and
// stale sessions are redirected to /login with a return path via the shared
// reader paged list, like the follows/liked feeds.
import { ref } from "vue";

import {
	deleteReaderHighlight,
	getReaderHighlights,
	setReaderHighlightPublic,
	updateReaderHighlightNote,
	type ReaderHighlight,
} from "~~/api/reader/highlights";
import { formatShortDate } from "~~/composables/apiDate";
import { useClipboardCopy } from "~~/composables/useClipboardCopy";
import { useReaderPagedList } from "~~/composables/useReaderPagedList";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const actionError = ref("");

useSeo(() => ({
	title: t("highlights.seoTitle"),
	description: t("highlights.seoDesc"),
	path: "/highlights",
	// Private annotations; the server render is the signed-out prompt.
	noindex: true,
}));

const {
	page,
	items,
	pending,
	loadFailed,
	pagination,
	paginationTokens,
	pageAnnouncement,
	load,
	retry,
	goToPage,
	handleStaleSession,
} = useReaderPagedList<ReaderHighlight>({
	path: "/highlights",
	onLoadStart: () => {
		actionError.value = "";
	},
	fetchPage: async (pg) => {
		const data = await getReaderHighlights(pg, 50);
		return {
			items: data.items,
			pagination: {
				total: data.total,
				page: data.page ?? pg,
				limit: data.limit ?? 50,
				total_pages: data.total_pages ?? 0,
			},
		};
	},
});

const editingId = ref<number | null>(null);
const editNote = ref("");
const visibilityBusyId = ref<number | null>(null);
const noteSavingIds = new Set<number>();
const { copiedKey, copy } = useClipboardCopy();

async function togglePublic(hl: ReaderHighlight) {
	if (visibilityBusyId.value === hl.id) return;
	actionError.value = "";
	visibilityBusyId.value = hl.id;
	try {
		const updated = await setReaderHighlightPublic(hl.id, !hl.is_public);
		Object.assign(hl, updated);
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		actionError.value = "visibilityFailed";
	} finally {
		visibilityBusyId.value = null;
	}
}

async function copyShareLink(hl: ReaderHighlight) {
	const url = new URL(`/highlights/${hl.id}`, window.location.origin).toString();
	const ok = await copy(String(hl.id), url);
	if (!ok) actionError.value = "linkCopyFailed";
}

function startEdit(hl: ReaderHighlight) {
	editingId.value = hl.id;
	editNote.value = hl.note ?? "";
}

async function saveNote(hl: ReaderHighlight) {
	if (noteSavingIds.has(hl.id)) return;
	noteSavingIds.add(hl.id);
	actionError.value = "";
	try {
		const updated = await updateReaderHighlightNote(hl.id, editNote.value.trim());
		Object.assign(hl, updated);
		// Only close the editor if it still targets this highlight; a save that
		// resolves after the reader moved to another row must not close it.
		if (editingId.value === hl.id) {
			editingId.value = null;
			editNote.value = "";
		}
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		actionError.value = "saveFailed";
	} finally {
		noteSavingIds.delete(hl.id);
	}
}

async function remove(hl: ReaderHighlight) {
	if (!confirm(t("highlights.deleteConfirm"))) return;
	actionError.value = "";
	try {
		await deleteReaderHighlight(hl.id);
		// Optimistic removal for instant feedback...
		items.value = items.value.filter((x) => x.id !== hl.id);
		// ...but the count label and pager come from pagination.total, which is
		// now stale. If we emptied the current page and it's not the first,
		// step back a page rather than stranding the reader on a now-empty
		// late page with a misleading "no highlights" empty state; otherwise
		// just refresh the current page so total/pager settle.
		if (items.value.length === 0 && page.value > 1) {
			void navigateTo({ query: { page: String(page.value - 1) } });
			return;
		}
		void load();
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		actionError.value = "deleteFailed";
	}
}
</script>

<template>
	<div class="mx-auto max-w-3xl px-4 py-12">
		<header class="mb-8">
			<h1 class="text-3xl font-bold text-gray-900 dark:text-gray-100">
				{{ t("highlights.title") }}
			</h1>
			<p class="mt-2 text-gray-500 dark:text-gray-400">{{ t("highlights.subtitle") }}</p>
		</header>

		<!-- Transient save/delete errors go here; load failures have their own
		     retry block below so the message isn't shown twice. -->
		<p v-if="actionError" role="alert" class="mb-4 text-sm text-red-500">
			{{ t(`highlights.${actionError}`) }}
		</p>

		<div v-if="pending" class="text-center py-12 text-gray-400">{{ t("highlights.loading") }}</div>

		<div v-else-if="loadFailed" class="text-center py-16">
			<p class="text-gray-500" role="alert">{{ t("highlights.loadFailed") }}</p>
			<button
				type="button"
				class="mt-4 inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-900"
				@click="retry"
			>
				<Icon icon="lucide:refresh-cw" class="h-4 w-4" />
				{{ t("highlights.retry") }}
			</button>
		</div>

		<div v-else-if="items.length === 0" class="text-center py-16 text-gray-500 dark:text-gray-400">
			<p class="text-lg">{{ t("highlights.empty") }}</p>
			<p class="mt-1 text-sm">{{ t("highlights.emptyHint") }}</p>
		</div>

		<template v-else>
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<p v-if="pagination" class="mb-4 text-sm text-gray-400">
				{{ t("highlights.countLabel", { count: pagination.total }) }}
			</p>

			<ul class="space-y-4">
				<li
					v-for="hl in items"
					:key="hl.id"
					class="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-800 dark:bg-gray-900"
				>
					<div class="flex items-start justify-between gap-3">
						<div>
							<NuxtLink
								:to="hl.post ? `/posts/${hl.post.slug}` : undefined"
								class="text-sm font-semibold text-blue-600 hover:underline dark:text-blue-400"
							>
								{{ hl.post?.title ?? t("highlights.unknownPost") }}
							</NuxtLink>
							<p
								class="mt-2 border-l-2 border-yellow-300 pl-3 text-sm italic text-gray-700 dark:border-yellow-800 dark:text-gray-200"
							>
								{{ hl.text }}
							</p>
							<p class="mt-2 text-xs text-gray-400">
								{{ formatShortDate(hl.created_at, locale, "") }}
							</p>
						</div>
						<button
							type="button"
							class="shrink-0 rounded-md px-2 py-1 text-xs text-red-500 hover:bg-red-50 dark:hover:bg-red-900/20"
							@click="remove(hl)"
						>
							{{ t("highlights.delete") }}
						</button>
					</div>

					<div v-if="editingId === hl.id" class="mt-3 flex items-center gap-2">
						<input
							v-model="editNote"
							type="text"
							maxlength="1000"
							:placeholder="t('highlights.notePlaceholder')"
							class="flex-1 rounded-md border border-gray-200 bg-gray-50 px-2 py-1 text-sm dark:border-gray-700 dark:bg-gray-800"
						/>
						<button
							type="button"
							class="rounded-md bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-700"
							@click="saveNote(hl)"
						>
							{{ t("highlights.save") }}
						</button>
						<button
							type="button"
							class="px-1 text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
							@click="editingId = null"
						>
							{{ t("highlights.cancel") }}
						</button>
					</div>
					<div v-else class="mt-2 flex items-center gap-2 text-sm">
						<span v-if="hl.note" class="text-gray-600 dark:text-gray-300">{{ hl.note }}</span>
						<button
							type="button"
							class="text-xs text-gray-400 hover:text-blue-600 dark:hover:text-blue-400"
							@click="startEdit(hl)"
						>
							{{ hl.note ? t("highlights.editNote") : t("highlights.addNote") }}
						</button>
					</div>

					<div class="mt-3 flex flex-wrap items-center gap-2">
						<button
							type="button"
							data-testid="highlight-visibility-toggle"
							:aria-pressed="Boolean(hl.is_public)"
							:disabled="visibilityBusyId === hl.id"
							class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-gray-50 disabled:opacity-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800"
							@click="togglePublic(hl)"
						>
							<Icon :icon="hl.is_public ? 'lucide:lock' : 'lucide:globe'" class="h-3.5 w-3.5" />
							{{ hl.is_public ? t("highlights.makePrivate") : t("highlights.makePublic") }}
						</button>
						<template v-if="hl.is_public">
							<NuxtLink
								:to="`/highlights/${hl.id}`"
								data-testid="highlight-share-link"
								class="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-400"
							>
								<Icon icon="lucide:external-link" class="h-3.5 w-3.5" />
								{{ t("highlights.viewSharePage") }}
							</NuxtLink>
							<button
								type="button"
								data-testid="highlight-copy-link"
								class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
								@click="copyShareLink(hl)"
							>
								<Icon icon="lucide:link" class="h-3.5 w-3.5" />
								{{
									copiedKey === String(hl.id)
										? t("highlights.linkCopied")
										: t("highlights.copyLink")
								}}
							</button>
						</template>
					</div>
					<p v-if="hl.is_public" class="mt-1 text-xs text-gray-400">
						{{ t("highlights.publicHint") }}
					</p>
				</li>
			</ul>

			<!-- Pagination (windowed with ellipsis, matching home/search/follows) -->
			<div
				v-if="pagination && pagination.total_pages > 1"
				class="mt-8 flex items-center justify-center gap-2"
				role="navigation"
				:aria-label="t('highlights.title')"
			>
				<button
					v-for="(pg, i) in paginationTokens"
					:key="pg === '…' ? `ellipsis-${i}` : pg"
					type="button"
					:disabled="pg === '…' || pg === page"
					:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
					:aria-label="
						pg !== '…' ? t('highlights.paginationAnnounce', { page: String(pg) }) : undefined
					"
					:class="[
						'rounded px-3 py-1 transition-colors',
						pg === '…'
							? 'cursor-default text-gray-400'
							: pg === page
								? 'cursor-default bg-emerald-600 text-white'
								: 'border hover:bg-gray-50 dark:hover:bg-gray-900',
					]"
					@click="pg !== '…' && pg !== page && goToPage(pg)"
				>
					{{ pg }}
				</button>
			</div>
		</template>
	</div>
</template>
