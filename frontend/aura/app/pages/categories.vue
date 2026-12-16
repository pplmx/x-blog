<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { usePosts } from "~~/api/public/posts";
import { useCategories } from "~~/api/public/taxonomy";
import {
	followReaderCategory,
	getReaderCategoryFollows,
	setCategoryFollowNotify,
	unfollowReaderCategory,
} from "~~/api/reader/follows";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useFollowSessionGuard } from "~~/composables/useFollowSessionGuard";
import { paginationPages } from "~~/composables/usePagination";
import { usePushSubscription } from "~~/composables/usePushSubscription";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const route = useRoute();
const { language } = useContentLanguageFilter();
// Reactive sources so SPA navigation that changes only query params
// (category_id / page) refetches — the computed URL drives useFetch.
// A shared link may carry a non-positive id (?category_id=-1): the API
// validates category_id with ge=1 and answers 422, so clamping to "no
// selection" here keeps the all-categories view instead of a dead retry.
const categoryId = computed(() => {
	const raw = route.query.category_id
		? Number.parseInt(String(route.query.category_id), 10)
		: undefined;
	return raw === undefined || Number.isNaN(raw) || raw < 1 ? undefined : raw;
});
const page = computed(() => (route.query.page ? Number.parseInt(String(route.query.page), 10) : 1));

// `withQuery` omits undefined values, so page 1 or an unset category leaves no
// trailing query params behind (matches the previous URL construction).
const postsFilters = computed(() => ({
	category_id: categoryId.value,
	page: page.value > 1 ? page.value : undefined,
	language: language.value,
}));

// Only fetch posts when a category is actually selected — the all-categories
// view renders no post list. `enabled: false` makes Nuxt skip the request
// without firing it, so the unauth'd /api/posts call on the cloud view no
// longer burns a rate-limit slot, and a posts failure can no longer brick the
// correctly-loaded category cloud (same pattern as archive.vue's hasPeriod
// gate and tags.vue's hasTag, deep-dive).
const hasCategory = computed(() => !!categoryId.value);

const {
	data: categories,
	pending: categoriesPending,
	error: categoriesError,
	refresh: refreshCategories,
} = await useCategories(() => language.value);
const {
	data: posts,
	pending: postsPending,
	error: postsError,
	refresh: refreshPosts,
} = await usePosts(postsFilters, { enabled: hasCategory });
// The category-cloud fetch and the posts fetch are independent. A
// category→category SPA navigation refetches only the posts (the cloud URL
// never changes), so the cloud view must NOT be gated on the combined pending —
// it would flash a whole-page skeleton and unmount the cloud on every switch.
// Gate the cloud view on its own pending/error, and the category view's results
// region on the posts pending/error instead (search.vue pattern).
function retryCategories() {
	void refreshCategories();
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
			category_id: categoryId.value ? String(categoryId.value) : undefined,
			page: pg,
			...(language.value ? { lang: language.value } : {}),
		},
	});
	scrollToPageTop();
}

const postsEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("categories.postsEmpty"),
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

// A stale/out-of-range page deep link (e.g. /categories?category_id=2&page=999
// after posts were deleted) would otherwise render "No posts yet" with the
// pagination bar hidden and no way back — clamp to the last real page once
// pagination is known (home/search already do this; deep-dive finding
//). Loop-safe: the clamp target is valid by construction.
watch(
	() => posts.value?.pagination,
	(p) => {
		const requested = Number.parseInt(String(route.query.page), 10);
		if (!p || Number.isNaN(requested) || requested < 2) return;
		const last = p.total_pages ?? 1;
		if (requested > last && last >= 1 && categoryId.value) {
			navigateTo({
				query: {
					category_id: String(categoryId.value),
					page: String(last),
					...(language.value ? { lang: language.value } : {}),
				},
				replace: true,
			});
		}
	},
);

// Client-side filter for the all-categories view (deep-dive): a large
// category cloud is unscannable without a way to narrow it. Substring match on
// the name; empty filter shows everything.
const categoryFilter = ref("");
// Most-used categories first: the API returns creation order, so a lightly used
// category could outrank the one readers actually browse. Ties fall back to
// name order so the grid stays stable between renders.
const orderedCategories = computed(() =>
	[...(categories.value ?? [])].sort(
		(a, b) =>
			(b.post_count ?? 0) - (a.post_count ?? 0) || a.name.localeCompare(b.name, locale.value),
	),
);
const filteredCategories = computed(() => {
	const q = categoryFilter.value.trim().toLowerCase();
	if (!q) return orderedCategories.value;
	return orderedCategories.value.filter((c) => c.name.toLowerCase().includes(q));
});

// Look up the category name for SEO when a category is selected
const categoryName = computed(() =>
	categoryId.value ? categories.value?.find((c) => c.id === categoryId.value)?.name : undefined,
);

// SEO: set dynamic head metadata based on view state. Passed as a getter so
// SPA navigation between ?category_id=X values updates the <title> => SeoOptions). A selected category's canonical
// points at the filtered feed URL — never the contentless cloud stub
// (deep-dive finding).
function categoryPagePath(pg: number): string {
	const parts: string[] = [];
	if (categoryId.value) parts.push(`category_id=${categoryId.value}`);
	if (language.value) parts.push(`lang=${language.value}`);
	if (pg > 1) parts.push(`page=${pg}`);
	return parts.length > 0 ? `/categories?${parts.join("&")}` : "/categories";
}

useSeo(() => ({
	title: categoryName.value
		? t("categories.categoryTitle", { name: categoryName.value })
		: t("categories.all"),
	description: categoryName.value
		? t("categories.categoryDesc", { name: categoryName.value })
		: t("categories.allDesc"),
	path: categoryId.value ? categoryPagePath(posts.value?.pagination?.page ?? 1) : "/categories",
	locale: locale.value,
	pagination: categoryId.value
		? {
				page: posts.value?.pagination?.page ?? 1,
				totalPages: posts.value?.pagination?.total_pages ?? 1,
				pagePath: categoryPagePath,
			}
		: undefined,
}));

// Scoped RSS feed: on a selected category, autodiscovery
// emits <link rel="alternate" type="application/rss+xml"> so browsers/feed
// readers offer "subscribe to this category", and the visible button shares
// the same feed URL.
// Scoped RSS feed: use the stable per-category feed URL
// (category has no slug — unique name is the path segment) when a category is
// selected; fall back to the global feed on the all-categories view.
const feedUrl = computed(() => {
	const base = categoryName.value
		? `/rss/category/${encodeURIComponent(categoryName.value)}.xml`
		: "/rss/feed.xml";
	return language.value ? `${base}?lang=${language.value}` : base;
});
useHead(() => ({
	link: categoryId.value
		? [
				{
					rel: "alternate",
					type: "application/rss+xml",
					title: t("categories.subscribe"),
					href: feedUrl.value,
				},
			]
		: [],
}));

// New-post push follow on this category: a one-tap way to
// be notified when the author publishes here. Shares the header push state.
const {
	status: pushStatus,
	init: initPush,
	subscribe: pushSubscribe,
	setNewPostPrefs,
	newPostPrefs,
} = usePushSubscription();
onMounted(() => initPush());
const pushVisible = computed(
	() => pushStatus.value !== "unsupported" && pushStatus.value !== "unconfigured",
);
const pushBusy = computed(
	() => pushStatus.value === "subscribing" || pushStatus.value === "unsubscribing",
);
const followingThisCategory = computed(
	() => newPostPrefs.value.want && newPostPrefs.value.categoryId === categoryId.value,
);

async function toggleFollowNewPosts() {
	if (!categoryId.value || pushBusy.value) return;
	try {
		if (followingThisCategory.value) {
			await setNewPostPrefs({ want: false, categoryId: null });
		} else if (pushStatus.value === "subscribed") {
			// Already subscribed (perhaps following all, or replies only) — upsert
			// the follow for this category without re-asking permission.
			await setNewPostPrefs({ want: true, categoryId: categoryId.value });
		} else {
			await pushSubscribe({ want: true, categoryId: categoryId.value });
		}
	} catch {
		// Transient push/network failure: the composable reverts to a retryable
		// state, so a later tap retries. Never let a click handler reject
		// unhandled (the composable rethrows so the initiating caller decides
		// feedback — deep-dive finding, surface it rather than staying silent).
		noteFollowError();
	}
}

const followIcon = computed(() =>
	followingThisCategory.value ? "lucide:bell-ring" : "lucide:bell",
);

// Durable reader-level category follow: a signed-in reader
// can follow a category (persisted, cross-device) distinct from the per-device
// new-post pin above, and manage + toggle notifications on the account page.
const catSignedIn = computed(
	() =>
		typeof window !== "undefined" &&
		typeof localStorage?.getItem === "function" &&
		!!localStorage.getItem("reader_token"),
);
const catFollowing = ref(false);
const catNotify = ref(true);
const catFollowBusy = ref(false);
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
// resets the notify flag; SPA navigation between categories can likewise
// surface the previous category's state. Declared above the watcher so the
// immediate callback never touches a TDZ binding.
let followSeq = 0;

async function loadCategoryFollow() {
	if (!catSignedIn.value || !categoryId.value) return;
	const seq = ++followSeq; // invalidate any in-flight older category request
	try {
		// Imperative $fetch seam: useFetch-based query()
		// wrappers silently no-op when called from onMounted in a sync-setup
		// component — the same class of regression fixed on the account
		// page. Await the plain response directly.
		const res = await getReaderCategoryFollows();
		if (seq !== followSeq) return; // stale — a newer category is in flight
		const item = res.items.find((c) => c.id === categoryId.value) ?? null;
		catFollowing.value = !!item;
		catNotify.value = item?.notify ?? true;
	} catch (cause) {
		if (seq === followSeq) {
			catFollowing.value = false;
			catNotify.value = true;
			// A dead session is not a transient outage: drop the token so the
			// control flips to signed-out, and show the sign-in prompt instead
			// of silently looking like the reader never followed (survey
			// finding: expired-session dead-end).
			guardFollowFailure(cause);
		}
	}
}

async function toggleCategoryFollow() {
	if (catFollowBusy.value || !categoryId.value) return;
	catFollowBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	try {
		if (catFollowing.value) {
			await unfollowReaderCategory(categoryId.value);
			catFollowing.value = false;
		} else {
			const res = await followReaderCategory(categoryId.value);
			catFollowing.value = true;
			catNotify.value = res?.notify ?? true;
		}
	} catch (cause) {
		// Dead session: the action can never succeed signed-out, so drop the
		// token + prompt to sign in instead of the transient "failed" toast.
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive
		// finding: a silent no-op was indistinguishable from "in progress").
		noteFollowError();
	} finally {
		catFollowBusy.value = false;
	}
}

async function toggleCategoryNotify() {
	if (catFollowBusy.value || !categoryId.value || !catFollowing.value) return;
	catFollowBusy.value = true;
	followSeq++; // a user action supersedes any in-flight follow-state loader
	const next = !catNotify.value;
	try {
		const res = await setCategoryFollowNotify(categoryId.value, next);
		catNotify.value = res?.notify ?? next;
	} catch (cause) {
		if (guardFollowFailure(cause)) return;
		// best-effort — keep current state on failure, but say so (deep-dive).
		noteFollowError();
	} finally {
		catFollowBusy.value = false;
	}
}

onMounted(loadCategoryFollow);
// SPA navigation between categories (query-only change: /categories →
// /categories?category_id=2) reuses this component instance, so onMounted does
// not re-fire — the follow/notify buttons would keep the PREVIOUS category's
// state (and a "follow" click would double-follow). Re-load whenever the
// active category changes even on the same mount (deep-dive finding).
watch(categoryId, () => {
	catFollowing.value = false;
	catNotify.value = true;
	void loadCategoryFollow();
});
onUnmounted(() => {
	if (followErrorTimer) clearTimeout(followErrorTimer);
});
</script>

<template>
	<div class="max-w-5xl mx-auto">
		<!-- All categories view (no category_id selected). Gates on the
         category-cloud fetch alone: the cloud URL never changes on
         category→category navigation, so this branch stays mounted instead of
         flashing a whole-page skeleton the way the combined pending/error did
         (which also unmounted the cloud mid-refetch). -->
		<div v-if="!categoryId">
			<div v-if="categoriesPending" class="space-y-4" role="status" aria-busy="true">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div class="grid gap-4 sm:grid-cols-2">
					<div
						v-for="i in 4"
						:key="i"
						class="bg-gray-100 dark:bg-gray-800 animate-pulse h-[86px] rounded-2xl"
					/>
				</div>
			</div>

			<!-- Cloud load failed — distinct from "empty": never tell the reader the
           cloud has no categories when we simply couldn't load it. -->
			<div v-else-if="categoriesError" class="text-center py-12" role="alert">
				<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryCategories"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<div v-else class="space-y-6">
				<div class="mb-8">
					<h1
						class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent mb-2"
					>
						{{ t("categories.all") }}
					</h1>
					<p class="text-gray-500 dark:text-gray-400">
						{{ t("categories.countLabel", { count: categories?.length || 0 }) }}
					</p>
				</div>

				<!-- Category-cloud filter: same substring narrowing the tags
             page got, so a large category set stays scannable. -->
				<div v-if="categories?.length" class="max-w-md">
					<div class="relative">
						<Icon
							icon="lucide:search"
							class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
						/>
						<input
							v-model="categoryFilter"
							type="search"
							:placeholder="t('categories.filterPlaceholder')"
							:aria-label="t('categories.filterPlaceholder')"
							class="w-full pl-9 pr-4 py-2.5 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
					</div>
				</div>

				<div v-if="filteredCategories.length" class="grid gap-4 sm:grid-cols-2">
					<NuxtLink
						v-for="category in filteredCategories"
						:key="category.id"
						:to="{ query: { category_id: String(category.id) } }"
						class="group flex items-center justify-between gap-4 rounded-2xl border border-gray-200 bg-white p-5 shadow-sm transition-all hover:-translate-y-0.5 hover:border-purple-300 hover:shadow-md dark:border-gray-800 dark:bg-gray-900 dark:hover:border-purple-700"
					>
						<span class="flex min-w-0 items-center gap-3">
							<span
								class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-purple-50 text-purple-600 dark:bg-purple-950/50 dark:text-purple-300"
							>
								<Icon icon="lucide:folder" class="h-5 w-5" />
							</span>
							<span class="min-w-0">
								<span
									class="block truncate text-base font-semibold text-gray-900 dark:text-gray-100"
								>
									{{ category.name }}
								</span>
								<span class="mt-1 block text-sm text-gray-500 dark:text-gray-400">
									{{ t("categories.postCount", { count: category.post_count ?? 0 }) }}
								</span>
							</span>
						</span>
						<Icon
							icon="lucide:arrow-right"
							class="h-4 w-4 shrink-0 text-gray-300 transition-colors group-hover:text-purple-500 dark:text-gray-600"
						/>
					</NuxtLink>
				</div>

				<div v-else-if="categoryFilter.trim()" class="text-center py-12 text-gray-500">
					{{ t("categories.noFilterResults") }}
				</div>
				<div v-else class="text-center py-12 text-gray-500">
					{{ t("categories.empty") }}
				</div>
			</div>
		</div>
		<!-- Category posts view (category_id selected). Chrome — back link,
         follow/notify/push controls, RSS — stays mounted across
         category→category SPA navigation; only the posts region below reflects
         pending/error, so a filter switch refreshes the list without the header
         flickering away (search.vue pattern). -->
		<div v-else>
			<div class="mb-8">
				<NuxtLink
					to="/categories"
					class="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-purple-600 transition-colors mb-4"
				>
					<Icon icon="lucide:arrow-left" class="w-4 h-4" />
					{{ t("categories.backToAll") }}
				</NuxtLink>
				<div class="flex flex-wrap items-center justify-between gap-4">
					<div class="min-w-0">
						<h1
							class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
						>
							{{ categoryName ?? t("categories.categoryPosts") }}
						</h1>
						<p
							v-if="!postsPending && !postsError"
							class="mt-1 text-sm text-gray-500 dark:text-gray-400"
						>
							{{ t("categories.postCount", { count: posts?.pagination?.total ?? 0 }) }}
						</p>
					</div>
					<div class="flex flex-wrap items-center gap-2">
						<LanguageFilter />
						<button
							v-if="catSignedIn && !sessionExpired"
							type="button"
							:aria-pressed="catFollowing"
							:disabled="catFollowBusy"
							:title="t(catFollowing ? 'categories.followingTitle' : 'categories.followTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-emerald-600 hover:text-emerald-700 border border-emerald-200 hover:border-emerald-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap disabled:opacity-60"
							@click="toggleCategoryFollow"
						>
							<Icon
								:icon="catFollowing ? 'lucide:bookmark-check' : 'lucide:bookmark'"
								class="w-4 h-4"
							/>
							{{ catFollowing ? t("categories.following") : t("categories.follow") }}
						</button>
						<button
							v-if="catFollowing"
							type="button"
							:aria-pressed="catNotify"
							:disabled="catFollowBusy"
							:title="t('categories.notifyTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-emerald-600 hover:text-emerald-700 border border-emerald-200 hover:border-emerald-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap disabled:opacity-60"
							@click="toggleCategoryNotify"
						>
							<Icon :icon="catNotify ? 'lucide:bell' : 'lucide:bell-off'" class="w-4 h-4" />
							{{ t(catNotify ? "categories.notifyOn" : "categories.notifyOff") }}
						</button>
						<button
							v-if="pushVisible"
							type="button"
							:disabled="pushBusy"
							:title="t('categories.followPushTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-purple-600 hover:text-purple-700 border border-purple-200 hover:border-purple-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap disabled:opacity-60"
							@click="toggleFollowNewPosts"
						>
							<Icon :icon="followIcon" class="w-4 h-4" :class="{ 'animate-pulse': pushBusy }" />
							{{
								followingThisCategory ? t("categories.followingPush") : t("categories.followPush")
							}}
						</button>
						<a
							:href="feedUrl"
							target="_blank"
							rel="noopener"
							:title="t('categories.subscribeTitle')"
							class="inline-flex items-center gap-1.5 text-sm text-purple-600 hover:text-purple-700 border border-purple-200 hover:border-purple-300 rounded-full px-3 py-1.5 transition-colors whitespace-nowrap"
						>
							<Icon icon="lucide:rss" class="w-4 h-4" />
							{{ t("categories.subscribe") }}
						</a>
					</div>
				</div>
				<!-- Follow/notify failure (deep-dive finding): never a silent no-op. -->
				<p v-if="followError" role="alert" class="mt-3 text-sm text-red-600 dark:text-red-400">
					{{ t("categories.followFailed") }}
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
           stays mounted while a category→category (or page) navigation
           refetches. -->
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
           category has no posts when we simply couldn't load them. -->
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
					<NuxtLink :to="`/posts/${post.slug}`" class="text-xl font-bold hover:text-purple-600">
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
						<span>{{ t("categories.views", { count: post.views }) }}</span>
					</div>
				</div>

				<!-- Pagination (windowed with ellipsis) -->
				<div v-if="posts.pagination.total_pages > 1" class="flex justify-center gap-2 mt-8">
					<button
						v-for="(pg, i) in paginationTokens"
						:key="pg === '…' ? `ellipsis-${i}` : pg"
						:disabled="pg === '…' || pg === page"
						:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
						:class="[
							'px-3 py-1 rounded',
							pg === '…'
								? 'cursor-default text-gray-400'
								: pg === page
									? 'bg-purple-600 text-white cursor-default'
									: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
						]"
						@click="pg !== '…' && pg !== page && goToPage(pg)"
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
