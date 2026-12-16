<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useSeriesBySlug } from "~~/api/public/series";
import {
	followReaderSeries,
	getReaderSeriesFollows,
	setSeriesFollowNotify,
	unfollowReaderSeries,
} from "~~/api/reader/follows";
import type { SeriesProgress } from "~~/api/reader/history";
import { getReaderSeriesProgress } from "~~/api/reader/history";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useFollowSessionGuard } from "~~/composables/useFollowSessionGuard";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const route = useRoute();
const { language } = useContentLanguageFilter();
// Reactive getter so useFetch refetches when the slug changes via SPA
// navigation between series (mirrors the posts/[slug] pattern).
const {
	data: series,
	pending,
	error,
	refresh: refreshSeries,
} = await useSeriesBySlug(() => route.params.slug as string, language);
// Slug-change redirect: a re-slugged series' old URL must 301.
const slugRedirect = useSlugRedirect(error.value);
function retryLoad() {
	void refreshSeries();
}

// A deleted or renamed series 404s: show the not-found state (with links back
// to the index) instead of a Retry button that can never succeed. Mirrors the
// post detail page's dedicated 404 branch; `!error && !series` covers the same
// state when the endpoint answers 200 with an empty body.
const seriesNotFound = computed(
	() => !pending.value && (error.value?.statusCode === 404 || (!error.value && !series.value)),
);

useSeo(() => ({
	title: series.value?.title ? `${series.value.title} — ${t("series.all")}` : t("series.all"),
	description: series.value?.description || t("series.allDesc"),
	path: `/series/${route.params.slug}${language.value ? `?lang=${language.value}` : ""}`,
	locale: locale.value,
}));

const postsEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("series.postsEmpty"),
);

// A deleted series slug must answer 404, not 200 with an in-page notice
// (soft 404s get indexed). Only SSR can write the status.
// A re-slugged series already emitted its 301; writing 404 here would clobber it.
if (import.meta.server && seriesNotFound.value && !slugRedirect) {
	setResponseStatus(404);
}
useHead(() =>
	seriesNotFound.value
		? {
				title: t("series.notFound"),
				meta: [{ name: "robots", content: "noindex" }],
			}
		: {},
);

// Series reading progress: a signed-in reader sees how far
// through the series they are (derived from their reading history) and can
// continue from the first unread episode. Guests see no progress.
const signedIn = computed(
	() =>
		typeof window !== "undefined" &&
		typeof localStorage?.getItem === "function" &&
		!!localStorage.getItem("reader_token"),
);
const progress = ref<SeriesProgress | null>(null);

// Guard against stale responses across /series/a -> /series/b SPA navigation:
// a slow response for the previous series must not overwrite the new series'
// progress once its own (faster) response lands. Same monotonic-seq pattern as
// comments.vue loadSeq / admin comments listRequestSeq (deep-dive).
// Declared above the keyed watch so the immediate callback (which calls
// loadProgress) never touches a TDZ binding.
let progressSeq = 0;
// Follow-state gets the same guard (deep-dive): without it, a slow
// in-flight GET can overwrite a follow toggle the reader just made — the PUT
// commits and flips the button to "following", then the stale pre-follow GET
// resolver flips it back to not-following and resets the notify flag.
let followSeq = 0;

const progressPercent = computed(() => {
	if (!progress.value || progress.value.total <= 0) return 0;
	// Clamp to 100: read_count can exceed total when a post leaves the series
	// (reordered/removed episodes), and the bar must never overflow its track
	// (same guard as index.vue seriesProgressPercent).
	return Math.min(100, Math.round((progress.value.read_count / progress.value.total) * 100));
});

// Map the reader's progress onto the ordered episode list (deep-dive finding,
//): the progress box said "3/10 read → continue" but the list itself
// marked nothing — a mid-series reader scrolling the episodes couldn't tell
// where they left off. read_post_ids is authoritative (server records each
// read post), so an episode's number badge gets a ✓ once read, and the post
// the "continue" link points at gets an "up next" highlight so the reading
// position is obvious from the list alone. Guests (no progress) see none of
// this — the plain numbered list stays.
const readPostIds = computed(() => new Set(progress.value?.read_post_ids ?? []));
function isEpisodeRead(postId: number): boolean {
	return readPostIds.value.has(postId);
}
const nextUpSlug = computed(() => progress.value?.next_slug ?? null);
function isEpisodeNext(post: { slug: string }): boolean {
	return nextUpSlug.value != null && post.slug === nextUpSlug.value;
}

// Scoped RSS feed: subscribe to just this series.
const feedUrl = computed(() => {
	if (!series.value?.slug) return "";
	const base = `/rss/series/${series.value.slug}.xml`;
	return language.value ? `${base}?lang=${language.value}` : base;
});
// Reading budget for the whole series, summed from the per-post estimates the
// API already returns — lets a reader judge whether to start a long series.
const totalReadingMinutes = computed(() =>
	(series.value?.posts ?? []).reduce((sum, post) => sum + (post.reading_time ?? 0), 0),
);
useHead(() => ({
	link: feedUrl.value
		? [
				{
					rel: "alternate",
					type: "application/rss+xml",
					title: series.value?.title,
					href: feedUrl.value,
				},
			]
		: [],
}));

// Follow series for 'new part' push: shown to signed-in readers.
const followsSeries = ref(false);
const followNotify = ref(true);
const followBusy = ref(false);
// Dead-session guard (survey finding): the follow/progress APIs are
// reader-auth-scoped, so an expired stored token made the control
// signed-in-but-broken — the state GET silently reset to "not following" and
// every tap 401'd with no path back to sign-in. On a 401 we drop the dead
// token (the signed-in gate is localStorage presence, so the control flips to
// signed-out) and prompt to sign back in.
const { sessionExpired, guardFollowFailure } = useFollowSessionGuard();

// Per-series reader state, reloaded whenever the resolved series changes:
// SPA navigation between /series/a -> /series/b reuses this component (the
// useSeriesBySlug getter refetches), so without a keyed watch the new series
// would keep the previous one's follow/progress (deep-dive re-audit; mirrors
// the categories/tags pages' routeParam watch). Keyed on the RESOLVED id, not
// the slug — loadFollowState/loadProgress read series.value.id, which only
// holds the new series after the refetch resolves. Immediate so the initial
// hydration load (signedIn flipping true) is covered too. Lives after the
// follow refs so the immediate callback never touches a TDZ binding.
watch(
	[() => series.value?.id, signedIn],
	([id, inSigned]) => {
		followsSeries.value = false;
		followNotify.value = true;
		progress.value = null;
		if (!inSigned || !id) return;
		void loadFollowState();
		void loadProgress();
	},
	{ immediate: true },
);

async function loadFollowState() {
	if (!signedIn.value || !series.value?.id) return;
	const seq = ++followSeq; // invalidate any in-flight older series' request
	try {
		// Imperative $fetch seam: the old useReaderSeriesFollows (useFetch query)
		// silently never sent its request from onMounted, so the follow state was
		// always reset to "not following" on every full load/reload (same class as the account/tag GETs, getReaderTagFollows).
		const res = await getReaderSeriesFollows();
		if (seq !== followSeq) return; // stale — a newer series is in flight
		const item = res.items.find((f) => f.id === series.value?.id) ?? null;
		followsSeries.value = !!item;
		followNotify.value = item?.notify ?? true;
	} catch (cause) {
		if (seq === followSeq) {
			followsSeries.value = false;
			followNotify.value = true;
			// A dead session is not a transient outage: drop the token so the
			// control flips to signed-out, and show the sign-in prompt instead
			// of silently looking like the reader never followed (survey
			// finding: expired-session dead-end).
			guardFollowFailure(cause);
		}
	}
}

/** Load the reader's progress through this series ($fetch seam). */
async function loadProgress() {
	if (!signedIn.value || !series.value?.slug) return;
	const seq = ++progressSeq; // invalidate any in-flight older series' request
	try {
		const res = await getReaderSeriesProgress(series.value.slug);
		if (seq !== progressSeq) return; // stale — a newer series is in flight
		progress.value = res;
	} catch (cause) {
		if (seq === progressSeq) progress.value = null;
		// The progress endpoint is auth-scoped too: a dead session hides the
		// progress box for the same reason as the follow state, so route it
		// through the same sign-in prompt (guard is idempotent).
		guardFollowFailure(cause);
	}
}

// Follow/notify failures surface here (deep-dive finding): the previous empty
// catch blocks made an offline/429/500 tap a silent no-op.
const followError = ref(false);
let followErrorTimer: ReturnType<typeof setTimeout> | undefined;
function noteFollowError() {
	if (followErrorTimer) clearTimeout(followErrorTimer);
	followError.value = true;
	followErrorTimer = setTimeout(() => {
		followError.value = false;
		followErrorTimer = undefined;
	}, 4000);
}

async function toggleFollow() {
	if (followBusy.value || !series.value?.id) return;
	followBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	try {
		if (followsSeries.value) {
			await unfollowReaderSeries(series.value.id);
			followsSeries.value = false;
		} else {
			const res = await followReaderSeries(series.value.id);
			followsSeries.value = true;
			followNotify.value = res?.notify ?? true;
		}
	} catch (cause) {
		// Dead session: the action can never succeed signed-out, so drop the
		// token + prompt to sign in instead of the transient "failed" toast.
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive:
		// a silent no-op was indistinguishable from "in progress").
		noteFollowError();
	} finally {
		followBusy.value = false;
	}
}

/** Toggle new-part push on/off for a followed series. */
async function toggleNotify() {
	if (followBusy.value || !series.value?.id || !followsSeries.value) return;
	followBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	const next = !followNotify.value;
	try {
		const res = await setSeriesFollowNotify(series.value.id, next);
		followNotify.value = res?.notify ?? next;
	} catch (cause) {
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive).
		noteFollowError();
	} finally {
		followBusy.value = false;
	}
}
onUnmounted(() => {
	if (followErrorTimer) clearTimeout(followErrorTimer);
});
</script>

<template>
	<div class="max-w-4xl mx-auto">
		<!-- Loading state -->
		<div v-if="pending" class="space-y-6 pt-8" role="status" aria-busy="true">
			<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg w-1/2" />
			<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-4 rounded w-1/3" />
			<div class="space-y-4">
				<div
					v-for="i in 4"
					:key="i"
					class="bg-gray-100 dark:bg-gray-800 animate-pulse h-24 rounded-2xl"
				/>
			</div>
		</div>

		<div v-else-if="seriesNotFound" class="text-center py-20 text-gray-500">
			<Icon icon="lucide:layers" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100 mb-4">
				{{ t("series.notFound") }}
			</h1>
			<p class="text-sm mb-6">
				{{ t("series.notFoundHint") }}
			</p>
			<div class="flex items-center justify-center gap-3">
				<NuxtLink
					to="/series"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				>
					{{ t("series.backToAll") }}
				</NuxtLink>
				<NuxtLink
					to="/"
					class="px-4 py-2 rounded-lg text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
				>
					{{ t("common.action.backHome") }}
				</NuxtLink>
			</div>
		</div>

		<div v-else-if="error" class="text-center py-20 text-gray-500" role="alert">
			<Icon icon="lucide:alert-circle" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<p class="mb-4">{{ t("common.state.loadFailed") }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="retryLoad"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div v-else-if="series" class="space-y-8 pt-8">
			<div class="mb-8">
				<NuxtLink
					to="/series"
					class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-blue-600 dark:hover:text-blue-400 transition-colors mb-4"
				>
					<Icon icon="lucide:arrow-left" class="w-4 h-4" />
					{{ t("series.backToAll") }}
				</NuxtLink>
				<div class="flex flex-wrap items-start justify-between gap-3">
					<h1
						class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
					>
						{{ series.title }}
					</h1>
					<LanguageFilter />
				</div>
				<div class="flex items-center gap-3 mt-3 text-sm text-gray-500 dark:text-gray-400">
					<span class="inline-flex items-center gap-1">
						<Icon icon="lucide:layers" class="w-4 h-4" />
						{{ t("series.postsCount", { count: series.post_count }) }}
					</span>
					<span v-if="totalReadingMinutes" class="inline-flex items-center gap-1">
						<Icon icon="lucide:clock" class="w-4 h-4" />
						{{ t("series.totalReadingTime", { count: totalReadingMinutes }) }}
					</span>
					<a
						v-if="feedUrl"
						:href="feedUrl"
						target="_blank"
						rel="noopener"
						:title="t('series.subscribeFeed')"
						class="inline-flex items-center gap-1 text-indigo-500 hover:text-indigo-700 transition-colors"
					>
						<Icon icon="lucide:rss" class="w-4 h-4" />
						{{ t("series.subscribeFeed") }}
					</a>
					<button
						v-if="signedIn && !sessionExpired"
						type="button"
						:disabled="followBusy"
						:title="
							t(followsSeries ? 'series.followingNewPartsTitle' : 'series.followNewPartsTitle')
						"
						class="inline-flex items-center gap-1 text-fuchsia-500 hover:text-fuchsia-700 transition-colors disabled:opacity-60"
						@click="toggleFollow"
					>
						<Icon :icon="followsSeries ? 'lucide:bell-ring' : 'lucide:bell'" class="w-4 h-4" />
						{{ followsSeries ? t("series.followingNewParts") : t("series.followNewParts") }}
					</button>
					<button
						v-if="followsSeries"
						type="button"
						:disabled="followBusy"
						:title="t('series.notifyTitle')"
						class="inline-flex items-center gap-1 text-indigo-500 hover:text-indigo-700 transition-colors disabled:opacity-60"
						@click="toggleNotify"
					>
						<Icon :icon="followNotify ? 'lucide:bell' : 'lucide:bell-off'" class="w-4 h-4" />
						{{ t(followNotify ? "series.notifyOn" : "series.notifyOff") }}
					</button>
				</div>
				<!-- Follow/notify failure (deep-dive finding): never a silent no-op. -->
				<p v-if="followError" role="alert" class="mt-3 text-sm text-red-600 dark:text-red-400">
					{{ t("series.followFailed") }}
				</p>
				<!-- Dead-session prompt (survey finding): the follow control flipped to
             signed-out when the reader token expired — offer the way back in. -->
				<p
					v-if="sessionExpired"
					role="alert"
					class="mt-3 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
				>
					<Icon
						icon="lucide:triangle-alert"
						class="w-4 h-4 shrink-0"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("common.sessionExpired") }}
					<NuxtLink to="/login" class="font-medium underline underline-offset-2 hover:opacity-80">
						{{ t("reader.nav.signIn") }}
					</NuxtLink>
				</p>
				<p
					v-if="series.description"
					class="mt-4 text-lg text-gray-600 dark:text-gray-400 leading-relaxed"
				>
					{{ series.description }}
				</p>

				<!-- Reader series progress (signed-in) -->
				<div
					v-if="signedIn && progress"
					class="mt-6 p-4 rounded-2xl border border-indigo-100 dark:border-indigo-900/40 bg-indigo-50/50 dark:bg-indigo-900/10"
				>
					<div class="flex flex-wrap items-center justify-between gap-3">
						<div class="flex items-center gap-2">
							<Icon icon="lucide:list-checks" class="w-4 h-4 text-indigo-500" />
							<span class="text-sm font-medium text-gray-700 dark:text-gray-200">
								{{ t("series.progressTitle") }}
							</span>
							<span class="text-sm text-gray-500 dark:text-gray-400">
								{{
									t("series.readCountLabel", { read: progress.read_count, total: progress.total })
								}}
							</span>
							<span
								v-if="progress.completed"
								class="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400"
							>
								<Icon icon="lucide:check-circle-2" class="w-3.5 h-3.5" />
								{{ t("series.completed") }}
							</span>
						</div>
						<NuxtLink
							v-if="progress.next_slug"
							:to="`/posts/${progress.next_slug}`"
							class="inline-flex items-center gap-1.5 text-sm font-medium text-indigo-600 dark:text-indigo-400 hover:text-indigo-700 dark:hover:text-indigo-300 transition-colors"
						>
							{{ t("series.continueReading") }}
							<Icon icon="lucide:arrow-right" class="w-4 h-4" />
						</NuxtLink>
					</div>
					<div class="mt-3 h-2 rounded-full bg-indigo-100 dark:bg-indigo-900/30 overflow-hidden">
						<div
							class="h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 transition-all duration-500"
							:style="{ width: progressPercent + '%' }"
						/>
					</div>
				</div>
			</div>

			<!-- Ordered series posts -->
			<div v-if="series.posts?.length" class="space-y-4">
				<div
					v-for="(post, idx) in series.posts"
					:key="post.id"
					class="border border-gray-100 dark:border-gray-800 rounded-2xl p-5 hover:shadow-lg hover:border-blue-200 dark:hover:border-blue-800 transition-all duration-200"
					:class="
						signedIn && isEpisodeNext(post)
							? 'border-indigo-200 dark:border-indigo-700 bg-indigo-50/40 dark:bg-indigo-900/10'
							: ''
					"
				>
					<NuxtLink :to="`/posts/${post.slug}`" class="block group">
						<div class="flex items-center gap-3">
							<!-- Episode number badge: a ✓ marks an already-read episode so a
                   mid-series reader can see where they left off from the list
                   alone; the "up next" episode gets an explicit
                   highlight instead of just the badge colour change. Guests
                   (no progress) keep the plain numbered badge. -->
							<span
								:class="[
									'shrink-0 inline-flex items-center justify-center w-8 h-8 rounded-full text-sm font-semibold transition-colors',
									signedIn && isEpisodeRead(post.id)
										? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-600 dark:text-emerald-400'
										: 'bg-gradient-to-r from-blue-500 to-indigo-500 text-white',
								]"
							>
								<Icon
									v-if="signedIn && isEpisodeRead(post.id)"
									icon="lucide:check"
									class="w-4 h-4"
								/>
								<span v-else>{{ idx + 1 }}</span>
							</span>
							<h2
								class="text-lg font-bold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
							>
								{{ post.title }}
							</h2>
							<span
								v-if="signedIn && isEpisodeNext(post)"
								class="shrink-0 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-indigo-100 dark:bg-indigo-900/50 text-indigo-600 dark:text-indigo-300"
							>
								<Icon icon="lucide:play" class="w-3 h-3" />
								{{ t("series.upNext") }}
							</span>
						</div>
						<div
							v-if="post.excerpt"
							class="mt-2 ml-11 text-sm text-gray-500 dark:text-gray-400 line-clamp-2"
						>
							{{ post.excerpt }}
						</div>
						<div
							class="mt-2 ml-11 flex items-center gap-4 text-xs text-gray-500 dark:text-gray-400"
						>
							<span class="flex items-center gap-1">
								<Icon icon="lucide:calendar" class="w-3.5 h-3.5" />
								{{ formatPostDate(effectivePublishTs(post), locale) }}
							</span>
							<span class="flex items-center gap-1">
								<Icon icon="lucide:eye" class="w-3.5 h-3.5" />
								{{ t("series.views", { count: post.views || 0 }) }}
							</span>
							<span v-if="post.reading_time" class="flex items-center gap-1">
								<Icon icon="lucide:clock" class="w-3.5 h-3.5" />
								{{ t("post.readingTime", { count: post.reading_time }) }}
							</span>
						</div>
					</NuxtLink>
				</div>
			</div>

			<div v-else class="text-center py-12 text-gray-500">
				{{ postsEmptyText }}
			</div>
		</div>
	</div>
</template>
