<script setup lang="ts">
import { computed, watch } from "vue";
import { usePosts } from "~~/api/public/posts";
import { useTags } from "~~/api/public/taxonomy";
import {
	followReaderTag,
	getReaderTagFollows,
	setTagFollowNotify,
	unfollowReaderTag,
} from "~~/api/reader/follows";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useFollowSessionGuard } from "~~/composables/useFollowSessionGuard";
import { paginationPages } from "~~/composables/usePagination";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const route = useRoute();
const { language } = useContentLanguageFilter();
// Reactive sources so SPA navigation that changes only query params
// (tag_id / page) refetches — the computed URL drives useFetch.
// A shared link may carry a non-positive id (?tag_id=-1): the API validates
// tag_id with ge=1 and answers 422, so clamping to "no selection" here keeps
// the all-tags view instead of a dead retry.
const tagId = computed(() => {
	const raw = route.query.tag_id ? Number.parseInt(String(route.query.tag_id), 10) : undefined;
	return raw === undefined || Number.isNaN(raw) || raw < 1 ? undefined : raw;
});
const page = computed(() => (route.query.page ? Number.parseInt(String(route.query.page), 10) : 1));

// `withQuery` omits undefined values, so page 1 or an unset tag leaves no
// trailing query params behind (matches the previous URL construction).
const postsFilters = computed(() => ({
	tag_id: tagId.value,
	page: page.value > 1 ? page.value : undefined,
	language: language.value,
}));

// Only fetch posts when a tag is actually selected — the all-tags view renders
// no post list. `enabled: false` makes Nuxt skip the request without firing it,
// so the unauth'd /api/posts call on the cloud view no longer burns a
// rate-limit slot, and a posts failure can no longer brick the correctly-loaded
// tag cloud (its pending/error used to gate the whole page; same pattern as
// archive.vue's hasPeriod gate, deep-dive).
const hasTag = computed(() => !!tagId.value);

const {
	data: tags,
	pending: tagsPending,
	error: tagsError,
	refresh: refreshTags,
} = await useTags(() => language.value);
const {
	data: posts,
	pending: postsPending,
	error: postsError,
	refresh: refreshPosts,
} = await usePosts(postsFilters, { enabled: hasTag });
// The tag-cloud fetch and the posts fetch are independent. A tag→tag SPA
// navigation refetches only the posts (the cloud URL never changes), so the
// cloud view must NOT be gated on the combined pending — it would flash a
// whole-page skeleton and unmount the cloud on every tag switch. Gate the
// cloud view on the cloud's own pending/error, and the tag view's results
// region on the posts pending/error instead (search.vue pattern).
function retryTags() {
	void refreshTags();
}
function retryPosts() {
	void refreshPosts();
}

// Paging from the bottom of the list swaps it in place; return the reader to
// the top so the new page is visible above the fold (same behaviour the home
// feed established for its pagination).
function goToPage(pg: number | string) {
	navigateTo({
		query: {
			tag_id: tagId.value ? String(tagId.value) : undefined,
			page: pg,
			...(language.value ? { lang: language.value } : {}),
		},
	});
	scrollToPageTop();
}

const postsEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("tags.postsEmpty"),
);

// Windowed, ellipsis-aware pagination buttons.
const paginationTokens = computed(() =>
	paginationPages(posts.value?.pagination?.total_pages ?? 0, posts.value?.pagination?.page ?? 1),
);

// Screen-reader page announcement: pagination
// swaps the list in place, which is invisible to assistive tech — announce the
// landed page when it changes.
const pageAnnouncement = computed(() =>
	t("common.state.pageAnnounce", { page: posts.value?.pagination?.page ?? page.value }),
);

// A stale/out-of-range page deep link would otherwise render "No posts yet"
// with no way back — clamp to the last real page once pagination is known
// (home/search/archive already do this; deep-dive finding).
watch(
	() => posts.value?.pagination,
	(p) => {
		const requested = Number.parseInt(String(route.query.page), 10);
		if (!p || Number.isNaN(requested) || requested < 2) return;
		const last = p.total_pages ?? 1;
		if (requested > last && last >= 1 && tagId.value) {
			navigateTo({
				query: {
					tag_id: String(tagId.value),
					page: String(last),
					...(language.value ? { lang: language.value } : {}),
				},
				replace: true,
			});
		}
	},
);

// Client-side filter for the all-tags view (deep-dive): a real blog's
// tag cloud can hold dozens of pills with no way to find one except scanning.
// A small substring box narrows the cloud as you type; empty filter shows all.
const tagFilter = ref("");
// Most-used tags first: the API returns definition order, so a cloud of equal
// pills buried the tags readers actually write about under one-off ones. Ties
// fall back to name order so the list stays stable between renders.
const orderedTags = computed(() =>
	[...(tags.value ?? [])].sort(
		(a, b) =>
			(b.post_count ?? 0) - (a.post_count ?? 0) || a.name.localeCompare(b.name, locale.value),
	),
);
const filteredTags = computed(() => {
	const q = tagFilter.value.trim().toLowerCase();
	if (!q) return orderedTags.value;
	return orderedTags.value.filter((tag) => tag.name.toLowerCase().includes(q));
});

// Look up the tag name for SEO when a tag is selected
const tagName = computed(() =>
	tagId.value ? tags.value?.find((t) => t.id === tagId.value)?.name : undefined,
);

// SEO: set dynamic head metadata based on view state. Passed as a getter so
// SPA navigation between ?tag_id=X values updates the <title> without a reload
// => SeoOptions). A selected tag's canonical
// points at the tagged feed URL — never the contentless cloud stub, which would
// consolidate the signal-rich tag view away (deep-dive finding).
function tagPagePath(pg: number): string {
	const parts: string[] = [];
	if (tagId.value) parts.push(`tag_id=${tagId.value}`);
	if (language.value) parts.push(`lang=${language.value}`);
	if (pg > 1) parts.push(`page=${pg}`);
	return parts.length > 0 ? `/tags?${parts.join("&")}` : "/tags";
}

useSeo(() => ({
	title: tagName.value ? t("tags.tagTitle", { name: tagName.value }) : t("tags.all"),
	description: tagName.value ? t("tags.tagDesc", { name: tagName.value }) : t("tags.allDesc"),
	path: tagId.value ? tagPagePath(posts.value?.pagination?.page ?? 1) : "/tags",
	locale: locale.value,
	pagination: tagId.value
		? {
				page: posts.value?.pagination?.page ?? 1,
				totalPages: posts.value?.pagination?.total_pages ?? 1,
				pagePath: tagPagePath,
			}
		: undefined,
}));

// Scoped RSS feed: on a selected tag, autodiscovery emits
// <link rel="alternate" type="application/rss+xml"> and the visible button
// shares the tag-scoped feed URL.
const feedUrl = computed(() => {
	const params = new URLSearchParams();
	if (tagId.value) params.set("tag_id", String(tagId.value));
	if (language.value) params.set("lang", language.value);
	const query = params.toString();
	return query ? `/rss/feed.xml?${query}` : "/rss/feed.xml";
});
useHead(() => ({
	link: tagId.value
		? [
				{
					rel: "alternate",
					type: "application/rss+xml",
					title: t("tags.subscribe"),
					href: feedUrl.value,
				},
			]
		: [],
}));

// Durable reader-level tag follow: a signed-in reader can
// follow a tag (persisted, cross-device) — tags are the fine-grained axis
// categories are too coarse for — and manage + toggle notifications on the
// account page. Mirrors the category-follow interaction on categories.vue.
const tagSignedIn = computed(
	() =>
		typeof window !== "undefined" &&
		typeof localStorage?.getItem === "function" &&
		!!localStorage.getItem("reader_token"),
);
const tagFollowing = ref(false);
const tagNotify = ref(true);
const tagFollowBusy = ref(false);
// Follow/notify toggle failures surface here (deep-dive finding): the previous
// empty catch blocks made an offline/429/500 tap a silent no-op.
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
// Dead-session guard (survey finding): the follow APIs are reader-auth-scoped,
// so an expired stored token made the control signed-in-but-broken — the state
// GET silently reset to "Follow" and every tap 401'd with no path back to
// sign-in. On a 401 we drop the dead token (the signed-in gate is localStorage
// presence, so the button flips to signed-out) and prompt to sign back in.
const { sessionExpired, guardFollowFailure } = useFollowSessionGuard();

// Follow-state gets the same stale-response guard the series page uses
// (deep-dive): without it, a slow in-flight GET can overwrite a
// follow toggle the reader just made — the PUT commits and flips the button
// to "following", then the stale pre-follow GET resolver flips it back and
// resets the notify flag; SPA navigation between tags can likewise surface
// the previous tag's state. Declared above the watcher so the immediate
// callback never touches a TDZ binding.
let followSeq = 0;

async function loadTagFollow() {
	if (!tagSignedIn.value || !tagId.value) return;
	const seq = ++followSeq; // invalidate any in-flight older tag request
	try {
		// Imperative $fetch seam: useFetch-based query()
		// wrappers silently no-op when called outside a setup/suspense context —
		// the same class of regression fixed on the account page and
		// extended to SPA navigation. Await the plain response directly.
		const res = await getReaderTagFollows();
		if (seq !== followSeq) return; // stale — a newer tag is in flight
		const item = res.items.find((t) => t.id === tagId.value) ?? null;
		tagFollowing.value = !!item;
		tagNotify.value = item?.notify ?? true;
	} catch (cause) {
		if (seq === followSeq) {
			tagFollowing.value = false;
			tagNotify.value = true;
			// A dead session is not a transient outage: drop the token so the
			// control flips to signed-out, and show the sign-in prompt instead
			// of silently looking like the reader never followed (survey
			// finding: expired-session dead-end).
			guardFollowFailure(cause);
		}
	}
}

async function toggleTagFollow() {
	if (tagFollowBusy.value || !tagId.value) return;
	tagFollowBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	try {
		if (tagFollowing.value) {
			await unfollowReaderTag(tagId.value);
			tagFollowing.value = false;
		} else {
			const res = await followReaderTag(tagId.value);
			tagFollowing.value = true;
			tagNotify.value = res?.notify ?? true;
		}
	} catch (cause) {
		// Dead session: the action can never succeed signed-out, so drop the
		// token + prompt to sign in instead of the transient "failed" toast.
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive:
		// a silent no-op was indistinguishable from "in progress").
		noteFollowError();
	} finally {
		tagFollowBusy.value = false;
	}
}

async function toggleTagNotify() {
	if (tagFollowBusy.value || !tagId.value || !tagFollowing.value) return;
	tagFollowBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	const next = !tagNotify.value;
	try {
		const res = await setTagFollowNotify(tagId.value, next);
		tagNotify.value = res?.notify ?? next;
	} catch (cause) {
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive).
		noteFollowError();
	} finally {
		tagFollowBusy.value = false;
	}
}

// The tag page's sidebar links are query-only NuxtLinks, so SPA navigation
// between values of tag_id reuses this component instance without re-mounting.
// Reload (or reset) the follow state whenever tagId changes, including the
// initial value — otherwise the reader sees the previous tag's follow state.
watch(
	tagId,
	() => {
		if (!tagId.value) {
			tagFollowing.value = false;
			tagNotify.value = true;
			return;
		}
		loadTagFollow();
	},
	{ immediate: true },
);
onUnmounted(() => {
	if (followErrorTimer) clearTimeout(followErrorTimer);
});
</script>

<template>
	<div class="max-w-5xl mx-auto">
		<!-- All tags view (no tag_id selected). Gates on the tag-cloud fetch alone:
         the cloud URL never changes on tag→tag navigation, so this branch stays
         mounted instead of flashing a whole-page skeleton the way the combined
         pending/error did (which also unmounted the cloud mid-refetch). -->
		<div v-if="!tagId">
			<div v-if="tagsPending" class="space-y-4" role="status" aria-busy="true">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div class="flex flex-wrap gap-3">
					<div
						v-for="i in 5"
						:key="i"
						class="bg-gray-100 dark:bg-gray-800 animate-pulse h-10 rounded-xl w-20"
					/>
				</div>
			</div>

			<!-- Cloud load failed — distinct from "empty": never tell the reader the
           cloud has no tags when we simply couldn't load it. -->
			<div v-else-if="tagsError" class="text-center py-12" role="alert">
				<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryTags"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<div v-else class="space-y-6">
				<div class="mb-8">
					<h1
						class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent mb-2"
					>
						{{ t("tags.all") }}
					</h1>
					<p class="text-gray-500 dark:text-gray-400">
						{{ t("tags.countLabel", { count: tags?.length || 0 }) }}
					</p>
				</div>

				<!-- Tag-cloud filter: a large cloud is unscannable without it.
             Client-side substring match so typing narrows the pills in place. -->
				<div v-if="tags?.length" class="max-w-md">
					<div class="relative">
						<Icon
							icon="lucide:search"
							class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
						/>
						<input
							v-model="tagFilter"
							type="search"
							:placeholder="t('tags.filterPlaceholder')"
							:aria-label="t('tags.filterPlaceholder')"
							class="w-full pl-9 pr-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
				</div>

				<div v-if="filteredTags.length" class="flex flex-wrap gap-3">
					<NuxtLink
						v-for="tag in filteredTags"
						:key="tag.id"
						:to="{ query: { tag_id: String(tag.id) } }"
						:aria-label="`${tag.name} · ${t('tags.postsCount', { count: tag.post_count ?? 0 })}`"
						class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium transition-all"
						:class="
							(tag.post_count ?? 0) > 0
								? 'bg-gradient-to-r from-blue-500 to-indigo-500 text-white shadow-md hover:from-blue-600 hover:to-indigo-600 hover:shadow-lg'
								: 'bg-gray-100 text-gray-500 dark:bg-gray-800 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700'
						"
					>
						<span>#{{ tag.name }}</span>
						<span
							class="rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums"
							:class="
								(tag.post_count ?? 0) > 0
									? 'bg-white/20'
									: 'bg-gray-200/70 text-gray-600 dark:bg-gray-700 dark:text-gray-300'
							"
						>
							{{ tag.post_count ?? 0 }}
						</span>
					</NuxtLink>
				</div>

				<div v-else-if="tagFilter.trim()" class="text-center py-12 text-gray-500">
					{{ t("tags.noFilterResults") }}
				</div>
				<div v-else class="text-center py-12 text-gray-500">
					{{ t("tags.empty") }}
				</div>
			</div>
		</div>

		<!-- Tag posts view (tag_id selected). Chrome — back link, follow/notify
         controls, RSS — stays mounted across tag→tag SPA navigation; only the
         posts region below reflects pending/error, so a filter switch refreshes
         the list without the header flickering away (search.vue pattern). -->
		<div v-else>
			<div class="mb-8">
				<NuxtLink
					to="/tags"
					class="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-blue-600 transition-colors mb-4"
				>
					<Icon icon="lucide:arrow-left" class="w-4 h-4" />
					{{ t("tags.backToAll") }}
				</NuxtLink>
				<div class="flex flex-wrap items-center justify-between gap-4">
					<div class="min-w-0">
						<h1
							class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
						>
							<span v-if="tagName" class="text-blue-500">#</span>{{ tagName ?? t("tags.tagPosts") }}
						</h1>
						<p
							v-if="!postsPending && !postsError"
							class="mt-1 text-sm text-gray-500 dark:text-gray-400"
						>
							{{ t("tags.postsCount", { count: posts?.pagination?.total ?? 0 }) }}
						</p>
					</div>
					<div class="flex flex-wrap items-center gap-2">
						<LanguageFilter />
						<button
							v-if="tagSignedIn && !sessionExpired"
							type="button"
							:aria-pressed="tagFollowing"
							:disabled="tagFollowBusy"
							:title="t(tagFollowing ? 'tags.followingTitle' : 'tags.followTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-emerald-600 hover:text-emerald-700 border border-emerald-200 hover:border-emerald-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap disabled:opacity-60"
							@click="toggleTagFollow"
						>
							<Icon
								:icon="tagFollowing ? 'lucide:bookmark-check' : 'lucide:bookmark'"
								class="w-4 h-4"
							/>
							{{ tagFollowing ? t("tags.following") : t("tags.follow") }}
						</button>
						<button
							v-if="tagFollowing"
							type="button"
							:aria-pressed="tagNotify"
							:disabled="tagFollowBusy"
							:title="t('tags.notifyTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-emerald-600 hover:text-emerald-700 border border-emerald-200 hover:border-emerald-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap disabled:opacity-60"
							@click="toggleTagNotify"
						>
							<Icon :icon="tagNotify ? 'lucide:bell' : 'lucide:bell-off'" class="w-4 h-4" />
							{{ t(tagNotify ? "tags.notifyOn" : "tags.notifyOff") }}
						</button>
						<a
							:href="feedUrl"
							target="_blank"
							rel="noopener"
							:title="t('tags.subscribeTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-blue-600 hover:text-blue-700 border border-blue-200 hover:border-blue-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap"
						>
							<Icon icon="lucide:rss" class="w-4 h-4" />
							{{ t("tags.subscribe") }}
						</a>
					</div>
				</div>
				<!-- Follow/notify failure (deep-dive finding): never a silent no-op. -->
				<p v-if="followError" role="alert" class="mt-3 text-sm text-red-600 dark:text-red-400">
					{{ t("tags.followFailed") }}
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
			</div>

			<!-- Posts region: only this swaps on pending/error — the chrome above
           stays mounted while a tag→tag (or page) navigation refetches. -->
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<div v-if="postsPending" class="space-y-4">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div
					v-for="i in 3"
					:key="i"
					class="bg-gray-100 dark:bg-gray-800 animate-pulse h-24 rounded-lg"
				/>
			</div>

			<!-- Posts load failed — distinct from "empty": never tell the reader this
           tag has no posts when we simply couldn't load them. -->
			<div v-else-if="postsError" class="text-center py-12" role="alert">
				<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryPosts"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<!-- Posts list -->
			<div v-else-if="posts?.items?.length" class="space-y-6">
				<div
					v-for="post in posts.items"
					:key="post.id"
					class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
				>
					<NuxtLink :to="`/posts/${post.slug}`" class="text-xl font-bold hover:text-blue-600">
						{{ post.title }}
					</NuxtLink>
					<p v-if="post.excerpt" class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-2">
						{{ post.excerpt }}
					</p>
					<div class="flex gap-4 mt-3 text-sm text-gray-500 dark:text-gray-400">
						<span v-if="post.category">
							{{ post.category.name }}
						</span>
						<span>
							{{ formatPostDate(effectivePublishTs(post), locale) }}
						</span>
						<span>{{ t("tags.views", { count: post.views }) }}</span>
					</div>
				</div>

				<!-- Pagination (windowed with ellipsis) -->
				<div v-if="posts.pagination.total_pages > 1" class="flex justify-center gap-2 mt-8">
					<button
						v-for="(pg, i) in paginationTokens"
						:key="pg === '…' ? `ellipsis-${i}` : pg"
						:disabled="pg === '…' || pg === posts.pagination.page"
						:aria-current="pg !== '…' && pg === posts.pagination.page ? 'page' : undefined"
						:class="[
							'px-3 py-1 rounded',
							pg === '…'
								? 'cursor-default text-gray-400'
								: pg === posts.pagination.page
									? 'bg-blue-600 text-white cursor-default'
									: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
						]"
						@click="pg !== '…' && pg !== posts.pagination.page && goToPage(pg)"
					>
						{{ pg }}
					</button>
				</div>
			</div>

			<!-- Empty posts -->
			<div v-else class="text-center py-12 text-gray-500">
				{{ postsEmptyText }}
			</div>
		</div>
	</div>
</template>
