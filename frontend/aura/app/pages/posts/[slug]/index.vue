<script setup lang="ts">
import { computed, nextTick, ref, watch, watchEffect } from "vue";
import type { Comment, PostList } from "~~/api/contracts/shared";
import CoverArt from "~~/components/CoverArt.vue";
import ArticleCitation from "~~/components/ArticleCitation.vue";
import ArticleListen from "~~/components/ArticleListen.vue";
import OfflineSaveButton from "~~/components/OfflineSaveButton.vue";
import PostAudio from "~~/components/PostAudio.vue";
import PostFeedback from "~~/components/PostFeedback.vue";
import PostReferences from "~~/components/PostReferences.vue";
import ShareButtons from "~~/components/ShareButtons.vue";
import { useAuthorPosts } from "~~/api/public/authors";
import { useSiteInfo } from "~~/api/site";
import {
	getPostTranslation,
	likePost,
	recordPostView,
	useAdjacentPosts,
	usePost,
	useRelatedPosts,
	type PostTranslationPair,
} from "~~/api/public/posts";
import { usePostWebmentions } from "~~/api/public/webmentions";
import { useLatestPostManifest } from "~~/api/public/manifests";
import { usePostUpdates } from "~~/api/public/postUpdates";
import { useSeriesBySlug } from "~~/api/public/series";
import { getReaderRecommendations, recordReaderHistory } from "~~/api/reader/history";
import { formatPostDate, parseApiDate } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import { markdownToHtml } from "~~/composables/useMarkdown";
import { siteConfig, useSiteUrl } from "~~/composables/useSeo";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReadingDensity } from "~~/composables/useReadingDensity";
import { useReadingPreferences } from "~~/composables/useReadingPreferences";
import { readingMinutes } from "~~/composables/useReadingTime";
import { useRecentlyViewed } from "~~/composables/useRecentlyViewed";
import { useResumeReading } from "~~/composables/useResumeReading";
import { useArticleHighlights } from "~~/composables/useArticleHighlights";
import { usePostSeo } from "~~/composables/useSeo";
import { extractToc } from "~~/composables/useToc";
import { experimentEnabled } from "~~/utils/experiments";
import { extractExternalReferences } from "~~/utils/references";

const { t, locale } = useLang();
const route = useRoute();
// Pass a reactive getter (not a static string) so useFetch refetches when the
// slug changes via SPA navigation between posts.
const {
	data: post,
	pending,
	error,
	refresh: refreshPost,
} = await usePost(() => route.params.slug as string);
const { data: siteInfo } = await useSiteInfo();
const defaultPostLanguage = computed(() => siteInfo.value?.default_post_language ?? "zh");

// Slug-change redirect: a re-slugged post's old shared/indexed
// URL must 301 to the canonical new one (emitted during SSR), not dead-end.
const slugRedirect = useSlugRedirect(error.value);

// A failed load/page-miss must not dead-end a reader arriving via a share
// link — offer Retry and a way back home.
function retryLoad() {
	void refreshPost();
}

// Move keyboard/SR focus to the h1 when SPA navigation swaps the post, so the
// reader lands in the new article (not silently dumped to <body>).
const postTitleEl = ref<HTMLHeadingElement | null>(null);
function focusPostTitle() {
	nextTick(() => {
		postTitleEl.value?.focus({ preventScroll: true });
	});
}

// Continue-reading trail: remember this post client-side
// when its detail page loads (dedup/cap/prune live in useRecentlyViewed).
const { record } = useRecentlyViewed();
const { isAuthenticated } = useReaderAuth();
// Reading density: A-/A+ body-text scale, persisted locally.
// The composable sets the scale factor on <html> (documentElement), where the
// Markdown body reads it via the inherited --reader-density CSS var.
const {
	increase: densityIncrease,
	decrease: densityDecrease,
	isMin: densityMin,
	isMax: densityMax,
} = useReadingDensity();

// Long-form comfort preferences (line height, measure width, palette, reduced
// motion, focus mode). Module-scoped + persisted; applied on <html> so every
// page shares the choice and SSR stays at defaults until client hydration.
const {
	prefs: readingPrefs,
	setLeading,
	setWidth,
	setPalette,
	toggleFocusMode,
	toggleReduceMotion,
} = useReadingPreferences();
const leadingOptions = [
	{ value: "compact", labelKey: "post.readingPrefs.leadingCompact" },
	{ value: "standard", labelKey: "post.readingPrefs.leadingStandard" },
	{ value: "relaxed", labelKey: "post.readingPrefs.leadingRelaxed" },
] as const;
const widthOptions = [
	{ value: "standard", labelKey: "post.readingPrefs.widthStandard" },
	{ value: "wide", labelKey: "post.readingPrefs.widthWide" },
] as const;
const paletteOptions = [
	{ value: "default", labelKey: "post.readingPrefs.paletteDefault" },
	{ value: "warm", labelKey: "post.readingPrefs.paletteWarm" },
	{ value: "contrast", labelKey: "post.readingPrefs.paletteContrast" },
] as const;
function prefButtonClass(active: boolean): string {
	return active
		? "bg-gray-900 text-white dark:bg-gray-100 dark:text-gray-900"
		: "text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800";
}
function onToggleFocusMode(): void {
	toggleFocusMode();
	if (readingPrefs.value.focusMode) tocOpen.value = false;
}
watch(
	() => (post.value ? { slug: post.value.slug, title: post.value.title } : null),
	(p) => {
		if (p) record(p);
	},
	{ immediate: true },
);

// Extract TOC from the RENDERED markdown HTML — not the raw markdown. The
// post content is Markdown (`# Heading`), but extractToc only recognises HTML
// `<h1>` tags; feeding it raw Markdown always yielded an empty TOC on real
// posts (tests masked this by mocking content as HTML). markdownToHtml uses
// the same heading renderer/MarkdownContent uses, so the emitted ids match
// what extractToc computes.
const toc = computed(() =>
	post.value?.content ? extractToc(markdownToHtml(post.value.content)) : [],
);
const references = computed(() => extractExternalReferences(post.value?.content ?? ""));
const siteUrl = useSiteUrl();
const citationUrl = computed(
	() => `${siteUrl.replace(/\/+$/, "")}/posts/${post.value?.slug ?? ""}`,
);
const shareImageUrl = computed(() => {
	const current = post.value;
	if (!current) return "";
	if (current.cover_image) return current.cover_image;
	const params = `title=${encodeURIComponent(current.title)}${
		current.category?.name ? `&category=${encodeURIComponent(current.category.name)}` : ""
	}`;
	return `/api/cover?${params}`;
});

// Readers deciding whether an article is still current read the date as a
// signal. Show the publish date always, and a separate "updated" stamp only
// when the revision is more than a day old — same-day typo fixes are noise.
const DAY_MS = 24 * 60 * 60 * 1000;
const publishedAt = computed(() =>
	parseApiDate(post.value?.publish_at ?? post.value?.created_at ?? null),
);
const updatedAt = computed(() => {
	const updated = parseApiDate(post.value?.updated_at ?? null);
	if (!updated || !publishedAt.value) return null;
	return updated.getTime() - publishedAt.value.getTime() > DAY_MS ? updated : null;
});

// Derive the id reactively so related/adjacent follow the post when the slug
// changes via SPA navigation. The per-query `pending` flags
// gate their template sections: on SPA nav they refetch while retaining the
// PREVIOUS post's data, and without the gate the reader would see the old
// post's "Related Posts"/prev-next/series cards under the new article.
const postId = computed(() => post.value?.id);
const { data: relatedPosts, pending: relatedPending } = await useRelatedPosts(() => postId.value);
const webmentionEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).webmentionEnabled,
);
const webmentionState = webmentionEnabled ? await usePostWebmentions(() => postId.value) : null;
const webmentions = computed(() => webmentionState?.data.value?.items ?? []);
const webmentionPending = computed(() => webmentionState?.pending.value ?? false);

function webmentionSourceHost(url: string): string {
	try {
		return new URL(url).host;
	} catch {
		return url;
	}
}

const publicationManifestEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).publicationManifestEnabled,
);
const publicationManifestState = publicationManifestEnabled
	? await useLatestPostManifest(() => post.value?.slug ?? null)
	: null;
const publicationManifestPending = computed(() => publicationManifestState?.pending.value ?? false);

// Public update summaries (default-off experiment): field names and content
// line deltas only. The backend already excludes draft/pre-publication
// revisions; hidden failed/empty states keep the article reading path intact.
const postUpdatesEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).postUpdatesEnabled,
);
const postUpdatesState = postUpdatesEnabled
	? await usePostUpdates(() => post.value?.slug ?? null)
	: null;
const postUpdateEntries = computed(() => {
	const state = postUpdatesState;
	if (!state || state.pending.value || state.error.value) return [];
	const data = state.data.value;
	if (!data || data.slug !== post.value?.slug) return [];
	return data.entries.filter((entry) => entry.changed_fields.length > 0);
});
function postUpdateFieldLabel(field: string): string {
	return t(`post.updates.fields.${field}`);
}
const publicationManifestView = computed(() => {
	const state = publicationManifestState;
	if (!state || publicationManifestPending.value || state.error.value) return null;
	const envelope = state.data.value;
	if (!envelope) return null;
	const manifest = envelope.manifest as Record<string, unknown>;
	return {
		version: typeof manifest.version === "number" ? manifest.version : null,
		signedAt: typeof manifest.signed_at === "string" ? manifest.signed_at : "",
		keyId: typeof manifest.key_id === "string" ? manifest.key_id : "",
		canonicalSha256: envelope.canonical_sha256,
	};
});
const publicationManifestSignedDate = computed(() =>
	publicationManifestView.value?.signedAt
		? formatPostDate(publicationManifestView.value.signedAt, locale.value)
		: "",
);
function shortHash(value: string): string {
	return value.length <= 16 ? value : `${value.slice(0, 12)}…`;
}

// Reader passage highlights: select-to-save
// inside the article for signed-in readers, plus best-effort re-render of the
// reader's saved passages. Non-fatal — reading never depends on it.
const proseEl = ref<HTMLElement | null>(null);
const highlight = useArticleHighlights(proseEl, postId, isAuthenticated);
const { data: adjacent, pending: adjacentPending } = await useAdjacentPosts(() => postId.value);

// "More from this author": the person-shaped discovery strip.
// The author archive endpoint is public + paginated newest-first; we fetch the
// first page and drop the post being read so the strip never re-links the
// article under itself. Refetches on SPA nav like related/adjacent (the
// getter follows post.author → a new post by a different writer swaps the set).
const authorIdForStrip = computed(() => post.value?.author?.id ?? null);
const { data: authorArchive, pending: authorArchivePending } = await useAuthorPosts(
	() => authorIdForStrip.value,
	{ limit: 6 },
);
const moreByAuthor = computed(() =>
	(authorArchive.value?.items ?? []).filter((p) => p.id !== postId.value).slice(0, 4),
);
const moreByAuthorVisible = computed(
	() => authorArchivePending.value !== true && moreByAuthor.value.length > 0,
);

// In-series navigation: when this post belongs to a series, load the
// series' ordered posts and locate this post so we can render a series chip and
// next/previous-in-series links. The getter returns null when the post has no
// series, which makes useFetch skip the request entirely.
const { data: seriesDetail, pending: seriesPending } = await useSeriesBySlug(
	() => post.value?.series?.slug ?? null,
);
const translations = computed(() => post.value?.translations ?? []);
const missingTranslationLanguages = computed(() => post.value?.missing_translation_languages ?? []);
const missingTranslationLabel = computed(() =>
	missingTranslationLanguages.value
		.map((language) => translationLanguageLabel(language))
		.join(" / "),
);
function translationLanguageLabel(language: string | undefined): string {
	return language === "zh" ? t("post.languageZh") : t("post.languageEn");
}

// Side-by-side bilingual reading: the pair endpoint returns only a public
// translation peer (never draft/scheduled content). The query param makes the
// mode shareable/SSR-rendered; failures fall back to the current article.
const bilingual = ref(route.query?.bilingual === "1" && translations.value.length > 0);
const bilingualEnabled = computed(() => bilingual.value && translations.value.length > 0);
const translationPair = ref<PostTranslationPair | null>(null);
const translationPairLoading = ref(false);
const translationPairError = ref(false);
const bilingualPeer = computed(() => translationPair.value?.post ?? null);
let translationPairSeq = 0;

async function loadTranslationPair() {
	if (!bilingualEnabled.value || !post.value?.slug) return;
	const seq = ++translationPairSeq;
	translationPairLoading.value = true;
	translationPairError.value = false;
	try {
		const pair = await getPostTranslation(post.value.slug);
		if (seq !== translationPairSeq) return;
		translationPair.value = pair;
	} catch {
		if (seq !== translationPairSeq) return;
		translationPair.value = null;
		translationPairError.value = true;
	} finally {
		if (seq === translationPairSeq) translationPairLoading.value = false;
	}
}

if (bilingualEnabled.value) {
	await loadTranslationPair();
}

function toggleBilingual() {
	if (!translations.value.length) return;
	bilingual.value = !bilingual.value;
	if (bilingualEnabled.value) void loadTranslationPair();
	else translationPair.value = null;
	void navigateTo({
		query: {
			...route.query,
			bilingual: bilingual.value ? "1" : undefined,
		},
		replace: true,
	});
}

watch(
	() => route.query?.bilingual,
	(value) => {
		const next = translations.value.length > 0 && value === "1";
		if (next === bilingual.value) return;
		bilingual.value = next;
		if (bilingualEnabled.value) void loadTranslationPair();
		else translationPair.value = null;
	},
);

watch(
	() => post.value?.slug,
	() => {
		bilingual.value = translations.value.length > 0 && route.query?.bilingual === "1";
		translationPair.value = null;
		if (bilingualEnabled.value) void loadTranslationPair();
	},
);

const seriesNav = computed(() => {
	if (!post.value?.series || !seriesDetail.value?.posts) return null;
	const idx = seriesDetail.value.posts.findIndex((p) => p.id === post.value?.id);
	if (idx === -1) return null;
	return {
		series: post.value.series,
		position: idx + 1,
		total: seriesDetail.value.posts.length,
		previous: idx > 0 ? seriesDetail.value.posts[idx - 1] : null,
		next: idx < seriesDetail.value.posts.length - 1 ? seriesDetail.value.posts[idx + 1] : null,
	};
});

// Apply post SEO; re-run when the post changes via SPA navigation so the
// title/og:image/canonical/JSON-LD follow the new slug.
watchEffect(() => {
	if (post.value) {
		usePostSeo(post.value, {
			homeLabel: t("common.nav.home"),
			defaultLanguage: defaultPostLanguage.value,
		});
	}
});

// A deleted/renamed post must answer 404, not 200 with an in-page notice:
// search engines index soft 404s. On the server the status is writable; SPA
// navigation reuses the mounted page, so only SSR sets it. A re-slugged post
// already emitted its 301 in useSlugRedirect — writing 404 afterwards would
// overwrite it, so the redirect wins.
const postMissing = computed(
	() => !pending.value && (error.value?.statusCode === 404 || (!error.value && !post.value)),
);
if (import.meta.server && postMissing.value && !slugRedirect) {
	setResponseStatus(404);
}
useHead(() => {
	if (postMissing.value) {
		return {
			title: t("post.notFoundTitle"),
			meta: [
				{ name: "description", content: t("post.notFoundDesc") },
				{ name: "robots", content: "noindex" },
			],
		};
	}
	const slug = post.value?.slug;
	if (!slug) return {};
	const feedBase = `/rss/posts/${encodeURIComponent(slug)}/comments`;
	const title = post.value?.title || slug;
	return {
		link: [
			{
				rel: "alternate",
				type: "application/rss+xml",
				title: `${title} — Comments RSS`,
				href: `${feedBase}.xml`,
			},
			{
				rel: "alternate",
				type: "application/atom+xml",
				title: `${title} — Comments Atom`,
				href: `${feedBase}.atom.xml`,
			},
			{
				rel: "alternate",
				type: "application/feed+json",
				title: `${title} — Comments JSON Feed`,
				href: `${feedBase}.json`,
			},
		],
	};
});

const likeLoading = ref(false);
const likeError = ref<string | null>(null);
// A transient like failure must not leave a persistent red banner under the
// action bar for the whole article visit; auto-dismiss after a few seconds
// (mirrors the resume-chip timer pattern).
let likeErrorTimer: ReturnType<typeof setTimeout> | null = null;
// "Liked this post" state. Guests: a client-side dedup marker
// so an anonymous visitor can like at most once, driving the one-shot button
// and the anonymous POST /like counter bump. Signed-in readers: the marker is
// the UI mirror of a durable cloud like — like()/unlike() mirror
// to the reader likes API (a real unlike decrements the counter), and the
// button becomes a toggle instead of a one-shot.
const { isLiked, recordLike, undoLike, persist } = useLikes();
const { like: likeSync, unlike: unlikeSync } = useLikeSync();
const likedThisPost = computed(() => (post.value?.id ? isLiked(post.value.id) : false));

function clearLikeError() {
	if (likeErrorTimer) clearTimeout(likeErrorTimer);
	likeErrorTimer = null;
	likeError.value = null;
}

/** Optimistically flip a like state with a server round-trip, then reconcile
 *  the rendered count from the response. Shared by like and unlike so the two
 *  directions keep the same id/scoping discipline. */
async function flipLike(op: "like" | "unlike") {
	if (!post.value?.id || likeLoading.value) return;
	const targetId = post.value.id;
	const wasLiked = isLiked(targetId);
	// A signed-in reader toggles; a guest's like is a one-shot (the button is
	// disabled once liked, so the unlike path is unreachable for guests).
	if (op === "unlike" && !wasLiked) return;
	if (op === "like" && wasLiked) return;
	likeLoading.value = true;
	clearLikeError();
	// Optimistic local flip (persist so SPA nav keeps the state).
	if (op === "like") {
		recordLike(targetId);
	} else {
		undoLike(targetId);
	}
	persist();
	try {
		if (isAuthenticated.value && op === "unlike") {
			// Real unlike: DELETE the cloud row (decrements the counter) — the
			// count comes back via a refetch since DELETE returns 204.
			await unlikeSync(targetId);
			if (post.value?.id === targetId) await refreshPost();
		} else if (isAuthenticated.value) {
			// Signed-in like: idempotent cloud POST (bumps once). The response
			// is a 200/201 envelope without a Post body, so refetch the count.
			await likeSync(targetId);
			if (post.value?.id === targetId) await refreshPost();
		} else {
			// Guest like: anonymous POST /like returns the updated Post; use it
			// to refresh the rendered count instead of a discarded refetch.
			const liked = await likePost(targetId);
			if (liked) {
				// /like returns the plain Post shape; keep the detail page's
				// translations field when merging the refreshed counters.
				if (post.value?.id === targetId) post.value = { ...post.value, ...liked };
			} else if (post.value?.id === targetId) {
				await refreshPost();
			}
		}
	} catch (_err) {
		// Show the banner only on the post the click was for: a failure that
		// lands after an SPA navigation to another post must not blame the new
		// post's action bar (the postId watch cleared likeError at nav time).
		if (post.value?.id === targetId) {
			likeError.value = t("post.likeError");
			// Auto-dismiss so a transient failure doesn't linger for the whole
			// visit; a newer failure re-arms the timer on top of this one.
			if (likeErrorTimer) clearTimeout(likeErrorTimer);
			likeErrorTimer = setTimeout(() => {
				likeError.value = null;
			}, 5000);
		}
		// Roll the optimistic marker back so a failed flip doesn't leave the
		// button stuck pre-filled. Use the captured id — undoing
		// `post.value` here could flip the wrong (new) post's marker.
		if (op === "like") {
			undoLike(targetId);
		} else {
			recordLike(targetId);
		}
		persist();
	} finally {
		likeLoading.value = false;
	}
}

function handleLike() {
	void flipLike("like");
}

function handleUnlike() {
	void flipLike("unlike");
}

const scrollProgress = ref(0);
const activeTocId = ref("");
// Mobile/tablet TOC: the sticky sidebar is xl+ only, so below that
// width a floating trigger opens a slide-up sheet with the same outline. The
// trigger appears once the reader scrolls past the header so it never covers
// the cover image; the sheet locks background scroll and shares the desktop
// scroll-spy so the active heading stays in sync while reading.
const tocOpen = ref(false);
const tocFabVisible = ref(false);
const tocFabEl = ref<HTMLButtonElement | null>(null);
const tocSheetEl = ref<HTMLElement | null>(null);
const TOC_FAB_SCROLL_PX = 160;

function openToc() {
	tocOpen.value = true;
	// Lock the article behind the sheet so it neither scrolls nor jumps while
	// the reader picks a section (restored in closeToc / onUnmounted).
	document.body.style.overflow = "hidden";
	nextTick(() => tocSheetEl.value?.focus());
}

function closeToc(restoreFocus = true) {
	if (!tocOpen.value) return;
	tocOpen.value = false;
	document.body.style.overflow = "";
	// Return focus to the trigger so keyboard users resume where they left off.
	// Selecting a section instead hands focus to that heading (see
	// handleSheetTocSelect), so the sheet must not pull it back to the trigger.
	if (restoreFocus) tocFabEl.value?.focus();
}

// Keep Tab inside the sheet (aria-modal dialog): without a trap, a keyboard
// user tabs out of the outline into the article that is supposed to be inert
// behind the backdrop. Wraps between the first and last focusable inside the
// panel (the backdrop is deliberately non-focusable, see template).
function onSheetKeydown(event: KeyboardEvent) {
	if (event.key !== "Tab") return;
	const panel = tocSheetEl.value;
	if (!panel) return;
	const focusables = panel.querySelectorAll<HTMLElement>(
		'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
	);
	const first = focusables[0];
	const last = focusables[focusables.length - 1];
	if (!first || !last) return;
	const active = document.activeElement;
	// The panel root carries tabindex="-1" (programmatic focus on open) and is
	// not in the focusable list, so a bare Tab from it also leaks past the
	// backdrop — wrap it to first/last (same guard as the image lightbox).
	const atRoot = active === panel;
	if (event.shiftKey && (atRoot || active === first)) {
		event.preventDefault();
		last.focus();
	} else if (!event.shiftKey && (atRoot || active === last)) {
		event.preventDefault();
		first.focus();
	}
}

// Re-created per post so SPA navigation between posts re-observes the new
// article's headings (era deep-dive finding): the old single-shot
// onMounted observer stayed pinned to the first post's headings and the TOC
// highlight froze on SPA nav.
let tocObserver: IntersectionObserver | null = null;
// The settle timer that defers the heading scan until the article renders
//: tracked so SPA navigation between posts and unmount clear it —
// an untracked timer fired against the NEXT post's DOM (double-observing its
// headings) or scanned a dismantled document after teardown.
let tocSettleTimer: ReturnType<typeof setTimeout> | null = null;
function setupTocObserver() {
	tocObserver?.disconnect();
	// A re-setup (SPA nav within the settle window) must cancel the previous
	// post's pending scan, or both passes would race on the same headings.
	if (tocSettleTimer) {
		clearTimeout(tocSettleTimer);
		tocSettleTimer = null;
	}
	activeTocId.value = "";
	tocObserver = new IntersectionObserver(
		(entries) => {
			for (const entry of entries) {
				if (entry.isIntersecting) {
					activeTocId.value = entry.target.id;
					break;
				}
			}
		},
		{ rootMargin: "-80px 0px -60% 0px" },
	);
	// Headings render with the content; a short settle lets the new post's
	// article fully replace the previous one before we query for them.
	tocSettleTimer = setTimeout(() => {
		tocSettleTimer = null;
		// Guard the post-teardown race: an unmount can clear the timer between
		// its dispatch and this callback's turn; if the observer was already
		// disconnected, skip the (pointless) scan entirely.
		if (!tocObserver) return;
		document.querySelectorAll("h1[id], h2[id], h3[id]").forEach((el) => {
			tocObserver?.observe(el);
		});
	}, 500);
}
// Per-post resume reading: restore a signed-in reader's
// saved scroll offset when the post opens, and save it (debounced) while they
// scroll. Only active client-side for authenticated readers (the server trail
// is reader-only); guests are unaffected.
const resume = useResumeReading(() => post.value?.id);
const resumeChipVisible = ref(false);
let resumeChipTimer: ReturnType<typeof setTimeout> | null = null;
// Percentage of the page the restored offset corresponds to, for the chip.
const resumePercent = computed(() => {
	if (typeof window === "undefined" || resume.restoredPosition.value == null) return null;
	const maxScroll = document.body.scrollHeight - window.innerHeight;
	if (maxScroll <= 0) return null;
	const pct = Math.round((resume.restoredPosition.value / maxScroll) * 100);
	return Math.min(99, Math.max(1, pct));
});

function showResumeChip() {
	if (resumeChipTimer) clearTimeout(resumeChipTimer);
	resumeChipTimer = setTimeout(() => {
		resumeChipVisible.value = false;
	}, 8000);
}

/** Post ids whose view was already counted this client session: an SPA
 * A→B→A round-trip must not re-inflate the public counter (the metric is meant
 * to count real reads, not navigation cycles). Module-scoped so it spans the
 * whole page instance; a full reload resets it, which is a fresh session.
 * History/resume still re-record on return — the reader deliberately came back
 * to a saved place. */
const countedViewsThisSession = new Set<number>();

/** Client-only per-post session: count the view, sync reading history, and
 * restore/save the signed-in reader's resume position. */
function beginReadingSession(postId: number) {
	if (!countedViewsThisSession.has(postId)) {
		countedViewsThisSession.add(postId);
		recordPostView(postId).catch(() => {});
	}
	if (isAuthenticated.value) {
		recordReaderHistory(postId).catch(() => {});
		// Drop the reader back where they left off, surfacing a small chip so
		// the jump is not unexplained.
		resume.restore().then((pos) => {
			if (pos != null) {
				resumeChipVisible.value = true;
				showResumeChip();
			}
		});
	}
}

// Personalized "Recommended for you": the homepage has
// the affinity-based strip but the post page — the
// highest-intent "what should I read next?" moment — only offered topic-similar
// Related Posts and person-shaped More-from-this-author. A signed-in reader who
// finishes an article now gets posts scored from THEIR history/bookmark
// affinity, reusing the same /api/reader/me/recommendations endpoint the
// homepage calls. Guests and signed-out readers see nothing. Recommendations
// are reader-affinity (not post-specific), so they load once on mount and clear
// on sign-out — no per-post refetch.
const personalRecs = ref<PostList[]>([]);
const personalRecsLoading = ref(false);
async function loadPersonalRecs() {
	if (!isAuthenticated.value) {
		personalRecs.value = [];
		return;
	}
	personalRecsLoading.value = true;
	try {
		const recs = await getReaderRecommendations(6);
		personalRecs.value = recs ?? [];
	} catch {
		personalRecs.value = [];
	} finally {
		personalRecsLoading.value = false;
	}
}
watch(isAuthenticated, (authed) => {
	if (!authed) {
		personalRecs.value = [];
		personalRecsLoading.value = false;
	}
});

// SPA navigation between posts (prev/next, related, TOC) reuses this component
// instance, so onMounted never re-fires for the new post. Watch the loaded id:
// reset the previous post's resume state (stale chip included) and start a
// fresh session. The initial load (oldId undefined) is still handled once by
// onMounted so the view is not double-counted.
watch(postId, (newId, oldId) => {
	if (oldId === undefined || newId === oldId) return;
	resumeChipVisible.value = false;
	// A previous post's like failure must not blame the new one's action bar.
	clearLikeError();
	resume.reset();
	if (newId) {
		beginReadingSession(newId);
		// Re-observe the new post's headings so the TOC highlight tracks it
		// instead of staying pinned to the previous article.
		setupTocObserver();
		// Announce the new article to keyboard/SR users (the previous post's
		// focused element was torn down with the swap).
		focusPostTitle();
	}
});

onMounted(() => {
	// Client-only view counter: reflects real human reads, not crawlers/bots
	// or SSR pre-renders (running this in top-level setup inflated counts on
	// every server render and search-engine visit). SPA navigations to a
	// different post are handled by the postId watcher above.
	const postId = post.value?.id;
	if (postId) {
		beginReadingSession(postId);
	}
	// Personalized recommendations: affinity-based strip
	// at the article end for signed-in readers; loads once per mount.
	void loadPersonalRecs();
	// A heading deep link (#section-id, as opposed to CommentList's
	// #comment-<id>) must land the reader ON the section, not at the article
	// top with a dead hash in the address bar.
	scrollToHeadingHash();
	const updateProgress = () => {
		const scrolled = window.scrollY;
		const maxScroll = document.body.scrollHeight - window.innerHeight;
		scrollProgress.value = maxScroll > 0 ? (scrolled / maxScroll) * 100 : 0;
		// Reveal the mobile TOC trigger once the reader scrolls past the header
		// (safe to read here on the shared scroll handler — one listener for both).
		tocFabVisible.value = scrolled > TOC_FAB_SCROLL_PX;
		// Best-effort, debounced in the composable; no-ops for guests.
		resume.save(scrolled);
	};
	window.addEventListener("scroll", updateProgress);
	updateProgress();
	setupTocObserver();
	onUnmounted(() => {
		window.removeEventListener("scroll", updateProgress);
		tocObserver?.disconnect();
		tocObserver = null;
		// Cancel the pending heading scan when the reader leaves before the
		// article settles: an untracked timer would fire against a
		// dismantled document — or the NEXT post's DOM after an SPA nav —
		// and re-observe headings nobody is looking at.
		if (tocSettleTimer) {
			clearTimeout(tocSettleTimer);
			tocSettleTimer = null;
		}
		// Never leave the background scroll locked if the reader navigates away
		// while the mobile TOC sheet is open (SPA nav / unmount).
		document.body.style.overflow = "";
		if (resumeChipTimer) {
			clearTimeout(resumeChipTimer);
			resumeChipTimer = null;
		}
		// A like-failure auto-dismiss that never fired must not survive the
		// unmount: it would only null a detached ref, but the repo pattern is
		// every timer in this file is cleared here.
		// clearLikeError() also nulls the banner — harmless on teardown.
		clearLikeError();
	});
});

// Mount-time heading deep link: #section-id in the URL (opened in a new tab
// via a TOC anchor's middle/cmd-click, a shared link, or a manual edit) must
// scroll to that section instead of leaving the reader at the top with a dead
// hash. comment-* hashes belong to CommentList's own deep-link
// handling below the article.
function scrollToHeadingHash(): void {
	if (typeof window === "undefined") return;
	const id = window.location.hash.slice(1);
	if (!id || id.startsWith("comment-")) return;
	// Headings render after the async content fetch; give it a beat before
	// looking them up, then scroll. Only the ANCHOR is a hard requirement —
	// heading ids are machine-generated from the markdown.
	requestAnimationFrame(() => {
		const el = document.getElementById(id);
		if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
	});
}

// Native anchor scrolling moves the viewport but leaves DOM focus on the TOC
// link, so screen readers keep announcing the navigation instead of the
// section. Give the target heading programmatic focus (tabindex -1 keeps it
// out of the tab order) once the browser has scrolled it into view.
function focusHeading(id: string): void {
	const el = document.getElementById(id);
	if (!el) return;
	if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
	el.focus({ preventScroll: true });
}

function scrollToHeading(event: MouseEvent): boolean {
	// A real <a href="#id"> must behave like a link: Ctrl/Cmd/Shift/middle-
	// click opens the heading URL in a new tab instead of only smooth-scrolling
	// the current page. Let the browser's default action run for modified/
	// auxiliary clicks; only plain left-clicks get the SPA scroll.
	if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
		return false;
	}
	event.preventDefault();
	const href = (event.currentTarget as HTMLAnchorElement)?.getAttribute("href");
	if (!href?.startsWith("#")) return false;
	const id = href.slice(1);
	const el = document.getElementById(id);
	if (!el) return false;
	el.scrollIntoView({ behavior: "smooth", block: "start" });
	history.replaceState(null, "", `#${id}`);
	focusHeading(id);
	return true;
}

// Tapping a section in the mobile sheet scrolls to it (shared smooth-scroll
// logic with the desktop sidebar) then dismisses the sheet. Focus moves to the
// chosen heading rather than back to the floating trigger.
function handleSheetTocSelect(event: MouseEvent) {
	const focused = scrollToHeading(event);
	closeToc(!focused);
}

// Reading time (shared with the print/PDF view so they agree). The CJK-aware
// logic lives in composables/useReadingTime to keep the detail page and the
// print route consistent with backend crud.reading_minutes.
const readingTime = computed(() => readingMinutes(post.value?.content));

// After the standalone top-level form submits, surface the new comment: the
// list jumps to the page that holds it, refreshes, and scrolls it into view —
// a mere refreshList() was a silent failure for anyone above the fold or on
// page 2+, because the top-level form on "newest" sorts the new comment to
// page 1 which the current-page refresh never fetched.
const commentListRef = ref<{ surfaceComment: (c?: Comment) => Promise<void> } | null>(null);
function handleCommentSubmitted(created: Comment | undefined) {
	void commentListRef.value?.surfaceComment(created);
}
</script>

<template>
	<div class="max-w-7xl mx-auto">
		<!-- Reading progress bar. Exposed as a progressbar so assistive tech can
         report how far through the article the reader is; the inner fill is
         purely visual. -->
		<div
			class="fixed top-0 left-0 right-0 z-50 h-1 bg-gray-100 dark:bg-gray-800"
			role="progressbar"
			aria-valuemin="0"
			aria-valuemax="100"
			:aria-valuenow="Math.round(scrollProgress)"
			:aria-label="t('post.readingProgress')"
			data-testid="reading-progress"
		>
			<div
				aria-hidden="true"
				class="h-full bg-gradient-to-r from-blue-500 via-indigo-500 to-purple-500 transition-all duration-150 ease-out"
				:style="{ width: scrollProgress + '%' }"
			/>
		</div>

		<!-- Resume-reading chip: shown briefly when the page
         jumped the reader back to their saved position; lets them return to
         the top in one click and then fades. -->
		<transition name="fade">
			<div
				v-if="resumeChipVisible && resumePercent != null"
				class="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 flex items-center gap-3 rounded-full bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 shadow-lg px-4 py-2 text-sm text-gray-700 dark:text-gray-200"
				role="status"
				data-testid="resume-chip"
			>
				<Icon icon="lucide:bookmark" class="w-4 h-4 text-blue-600" />
				<span>{{ t("post.resumeReading", { percent: resumePercent }) }}</span>
				<button
					class="text-blue-600 dark:text-blue-400 font-medium hover:underline shrink-0"
					data-testid="resume-back-to-top"
					@click="
						resume.jumpToTop();
						resumeChipVisible = false;
					"
				>
					{{ t("post.backToTop") }}
				</button>
			</div>
		</transition>

		<!-- Mobile/tablet TOC: below xl the sticky sidebar is hidden, so
         a floating trigger opens a slide-up sheet with the same outline. The
         trigger appears once the reader scrolls past the header (never over the
         hero); the sheet reuses the shared scroll-spy to highlight the active
         section. -->
		<button
			v-if="toc.length > 1 && tocFabVisible"
			ref="tocFabEl"
			type="button"
			data-reading-chrome="toc"
			class="xl:hidden fixed bottom-20 right-4 z-40 inline-flex items-center gap-1.5 rounded-full bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 shadow-lg px-4 py-2.5 text-sm font-medium text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
			:aria-expanded="tocOpen ? 'true' : 'false'"
			aria-controls="mobile-toc-sheet"
			:aria-label="t('post.tableOfContents')"
			data-testid="toc-fab"
			@click="openToc"
		>
			<Icon icon="lucide:list-tree" class="w-4 h-4 text-blue-600" />
			{{ t("post.tableOfContents") }}
		</button>

		<transition name="toc-sheet">
			<div
				v-if="tocOpen"
				id="mobile-toc-sheet"
				class="xl:hidden fixed inset-0 z-50"
				role="dialog"
				aria-modal="true"
				data-reading-chrome="toc"
				:aria-label="t('post.tableOfContents')"
				data-testid="mobile-toc-sheet"
			>
				<!-- Backdrop: click anywhere outside the panel to dismiss. A plain div
             (role=presentation, aria-hidden) so it is NOT a focusable tab stop —
             the sheet's dialog must keep keyboard focus inside the panel; Escape
             and the close button cover keyboard dismissal. -->
				<div
					role="presentation"
					aria-hidden="true"
					class="absolute inset-0 w-full h-full bg-black/40 backdrop-blur-[2px] cursor-default"
					data-testid="toc-backdrop"
					@click="closeToc()"
				/>
				<div
					ref="tocSheetEl"
					tabindex="-1"
					class="toc-sheet-panel absolute bottom-0 inset-x-0 max-h-[70vh] overflow-y-auto rounded-t-2xl bg-white dark:bg-gray-900 shadow-2xl outline-none p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]"
					@keydown.esc="closeToc()"
					@keydown="onSheetKeydown"
				>
					<div class="flex items-center justify-between mb-3">
						<h2
							class="text-base font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
						>
							<Icon icon="lucide:list-tree" class="w-4 h-4 text-blue-600" />
							{{ t("post.tableOfContents") }}
						</h2>
						<button
							type="button"
							class="p-1.5 rounded-lg text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800 transition-colors"
							:aria-label="t('common.action.close')"
							data-testid="toc-close"
							@click="closeToc()"
						>
							<Icon icon="lucide:x" class="w-5 h-5" />
						</button>
					</div>
					<nav class="space-y-1" :aria-label="t('post.tableOfContents')">
						<a
							v-for="item in toc"
							:key="item.id"
							:href="`#${item.id}`"
							:aria-current="activeTocId === item.id ? 'location' : undefined"
							:style="{ paddingLeft: `${(item.level - 1) * 12 + 8}px` }"
							:class="[
								'block text-sm py-1.5 rounded-lg transition-colors',
								activeTocId === item.id
									? 'text-blue-600 dark:text-blue-400 bg-blue-50 dark:bg-blue-900/30 font-medium'
									: 'text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800',
							]"
							@click="handleSheetTocSelect"
						>
							{{ item.text }}
						</a>
					</nav>
				</div>
			</div>
		</transition>

		<!-- In-place refetch bar: SPA navigation to the prev/next post keeps the
         current article mounted (reading continuity — no full-page pulse) while
         the new post loads; the article below swaps when it resolves. -->
		<div v-if="pending && post" class="fixed top-1 left-0 right-0 z-40 h-0.5 overflow-hidden">
			<div class="h-full w-full bg-blue-500/60 animate-pulse" />
		</div>

		<!-- Loading skeleton: only the very first load, when no content exists yet. -->
		<div v-if="pending && !post" class="max-w-4xl mx-auto space-y-6 pt-8">
			<div class="h-8 bg-gray-200 dark:bg-gray-800 rounded-lg w-3/4 animate-pulse" />
			<div class="h-64 bg-gray-200 dark:bg-gray-800 rounded-2xl animate-pulse" />
			<div class="space-y-3">
				<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded animate-pulse" />
				<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-5/6 animate-pulse" />
				<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-4/6 animate-pulse" />
			</div>
		</div>

		<!-- A real 404 (deleted/renamed post opened from a share/bookmark link):
         the friendly not-found state, not "load failed" + a Retry that can
         never succeed. A useFetch 404 sets `error` (statusCode 404), so without
         this branch the not-found message below was unreachable for real 404s. -->
		<div v-else-if="error && error.statusCode === 404" class="text-center py-20 text-gray-500">
			<Icon icon="lucide:file-question" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100 mb-4">
				{{ t("post.notFound") }}
			</h1>
			<NuxtLink
				to="/"
				class="px-4 py-2 rounded-lg text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
			>
				{{ t("common.action.backHome") }}
			</NuxtLink>
		</div>

		<!-- Load error (or a failed refetch to a new slug): give the reader a way
         onward instead of a dead end (they often arrive via a share link). -->
		<div v-else-if="error && error.statusCode !== 404" class="text-center py-20 text-gray-500">
			<Icon icon="lucide:alert-circle" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<p class="mb-4">{{ t("common.state.loadFailed") }}</p>
			<div class="flex items-center justify-center gap-3">
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryLoad"
				>
					{{ t("common.action.retry") }}
				</button>
				<NuxtLink
					to="/"
					class="px-4 py-2 rounded-lg text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
				>
					{{ t("common.action.backHome") }}
				</NuxtLink>
			</div>
		</div>

		<!-- Not found: a path back home instead of a bare dead end. -->
		<div v-else-if="!post" class="text-center py-20 text-gray-500">
			<Icon icon="lucide:file-question" class="w-12 h-12 mx-auto mb-4 text-gray-300" />
			<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100 mb-4">
				{{ t("post.notFound") }}
			</h1>
			<NuxtLink
				to="/"
				class="px-4 py-2 rounded-lg text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
			>
				{{ t("common.action.backHome") }}
			</NuxtLink>
		</div>

		<div v-else class="flex gap-10 relative">
			<!-- TOC sidebar -->
			<nav
				v-if="toc.length > 1"
				:aria-label="t('post.tableOfContents')"
				data-reading-chrome="toc"
				class="hidden xl:block w-64 shrink-0"
			>
				<div class="sticky top-24">
					<div class="border-l-2 border-gray-100 dark:border-gray-800 pl-4 space-y-1">
						<a
							v-for="item in toc"
							:key="item.id"
							:href="`#${item.id}`"
							:aria-current="activeTocId === item.id ? 'location' : undefined"
							:style="{ marginLeft: item.level === 1 ? '0px' : `${(item.level - 1) * 16}px` }"
							:class="[
								'block text-sm py-1.5 transition-all duration-200 border-l-2 -ml-[18px] pl-3',
								activeTocId === item.id
									? 'text-blue-600 dark:text-blue-400 border-blue-500 font-medium'
									: 'text-gray-600 dark:text-gray-300 border-transparent hover:text-gray-700 dark:hover:text-gray-300 hover:border-gray-300',
							]"
							@click="scrollToHeading"
						>
							{{ item.text }}
						</a>
					</div>
				</div>
			</nav>

			<!-- Main content -->
			<article class="post-article flex-1 min-w-0" style="max-width: var(--reader-measure, 56rem)">
				<!-- Header -->
				<header class="mb-10">
					<NuxtLink
						to="/"
						class="inline-flex items-center gap-1.5 text-sm text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400 transition-colors mb-6"
					>
						<Icon icon="lucide:arrow-left" class="w-3.5 h-3.5" />
						{{ t("common.action.backHome") }}
					</NuxtLink>

					<!-- Category badge + meta -->
					<div class="flex flex-wrap items-center gap-3 mb-4">
						<NuxtLink
							v-if="post.category"
							:to="{ path: '/', query: { category_id: String(post.category.id) } }"
							class="inline-flex items-center gap-1 px-3 py-1 bg-blue-50 dark:bg-blue-900/30 text-blue-600 dark:text-blue-400 rounded-full text-xs font-medium hover:bg-blue-100 dark:hover:bg-blue-800/40 transition-colors"
						>
							<Icon icon="lucide:folder" class="w-3 h-3" />
							{{ post.category.name }}
						</NuxtLink>
						<div
							data-testid="post-language"
							class="inline-flex items-center gap-0.5 rounded-full bg-gray-100 dark:bg-gray-800 p-0.5 text-xs"
							:aria-label="t('post.languageLabel')"
						>
							<span
								class="px-2 py-1 rounded-full bg-white dark:bg-gray-700 font-medium text-gray-900 dark:text-gray-100"
								aria-current="page"
							>
								{{ translationLanguageLabel(post.language) }}
							</span>
							<NuxtLink
								v-for="translation in translations"
								:key="translation.slug"
								:to="`/posts/${translation.slug}`"
								:hreflang="translation.language"
								class="inline-flex items-center gap-1 px-2 py-1 rounded-full text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ translationLanguageLabel(translation.language) }}
								<span
									v-if="translation.ai_assisted"
									data-testid="translation-ai-marker"
									class="inline-flex items-center"
									:title="t('post.aiAssistedHint')"
								>
									<Icon icon="lucide:sparkles" class="w-3 h-3 text-violet-500" />
									<span class="sr-only">{{ t("post.aiAssisted") }}</span>
								</span>
							</NuxtLink>
						</div>
						<span
							v-if="post.ai_assisted"
							data-testid="post-ai-assisted"
							class="inline-flex items-center gap-1 rounded-full bg-violet-50 dark:bg-violet-900/30 text-violet-700 dark:text-violet-300 px-3 py-1 text-xs font-medium"
							:title="t('post.aiAssistedHint')"
						>
							<Icon icon="lucide:sparkles" class="w-3 h-3" />
							{{ t("post.aiAssisted") }}
						</span>
						<button
							v-if="translations.length > 0"
							type="button"
							data-testid="bilingual-toggle"
							:aria-pressed="bilingual"
							class="inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors"
							:class="
								bilingual
									? 'border-blue-600 bg-blue-600 text-white hover:bg-blue-700'
									: 'border-gray-200 text-gray-600 hover:bg-gray-100 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-800'
							"
							@click="toggleBilingual"
						>
							<Icon icon="lucide:columns-2" class="w-3 h-3" />
							{{ t("post.bilingual.toggle") }}
						</button>
						<NuxtLink
							v-if="post.series"
							:to="`/series/${post.series.slug}`"
							class="inline-flex items-center gap-1 px-3 py-1 bg-gradient-to-r from-indigo-50 dark:from-indigo-900/30 to-purple-50 dark:to-purple-900/30 text-indigo-600 dark:text-indigo-400 rounded-full text-xs font-medium hover:from-indigo-100 dark:hover:from-indigo-900/50 hover:to-purple-100 dark:hover:to-purple-900/50 transition-colors"
						>
							<Icon icon="lucide:layers" class="w-3 h-3" />
							<span v-if="seriesNav">{{
								t("series.partLabel", { position: seriesNav.position, count: seriesNav.total })
							}}</span>
							<span v-else>{{ post.series.title }}</span>
						</NuxtLink>
						<span class="text-xs text-gray-600 dark:text-gray-300 flex items-center gap-1">
							<Icon icon="lucide:clock" class="w-3 h-3" />
							{{ t("post.readingTime", { count: readingTime }) }}
						</span>
						<span class="text-xs text-gray-600 dark:text-gray-300 flex items-center gap-1">
							<Icon icon="lucide:eye" class="w-3 h-3" />
							{{ t("post.views", { count: post.views }) }}
						</span>

						<ArticleListen :key="post.id" :markdown="post.content" :language="post.language" />
						<!-- Print / PDF view: SEO-consistent link to the
                 print-friendly route; the print button itself calls window.print(). -->
						<NuxtLink
							:to="`/posts/${post.slug}/print`"
							class="inline-flex items-center gap-1 text-xs text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							:aria-label="t('post.printPdf')"
						>
							<Icon icon="lucide:printer" class="w-3.5 h-3.5" />
							{{ t("post.printPdf") }}
						</NuxtLink>
						<!-- On a long article the thread is many screens away; this
                 skips straight to its heading (which takes focus so the
                 keyboard reader continues inside the discussion). -->
						<a
							href="#comments"
							class="inline-flex items-center gap-1 text-xs text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						>
							<Icon icon="lucide:message-circle" class="w-3.5 h-3.5" />
							{{ t("components.commentList.title") }}
						</a>
					</div>

					<p
						v-if="missingTranslationLanguages.length"
						data-testid="translation-incomplete-note"
						class="mt-3 mb-4 inline-flex items-start gap-2 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50/60 dark:bg-amber-900/20 px-3 py-2 text-xs text-amber-800 dark:text-amber-300"
					>
						<Icon icon="lucide:info" class="w-4 h-4 shrink-0 mt-0.5" />
						<span>
							{{
								t("post.translationIncomplete", {
									missing: missingTranslationLabel,
									current: translationLanguageLabel(post.language),
								})
							}}
						</span>
					</p>

					<h1
						ref="postTitleEl"
						tabindex="-1"
						:lang="post.language"
						class="text-3xl sm:text-4xl lg:text-5xl font-bold text-gray-900 dark:text-gray-100 leading-tight mb-6 text-balance focus:outline-none"
					>
						{{ post.title }}
					</h1>

					<div class="flex flex-wrap items-center gap-4 text-sm text-gray-600 dark:text-gray-300">
						<!-- Author byline: present only when the writing
                 admin chose a public pen name; links to their archive. The
                 inline follow control is the primary surface where
                 a reader subscribes to this writer's new posts. -->
						<NuxtLink
							v-if="post.author"
							:to="`/authors/${post.author.id}`"
							class="flex items-center gap-1.5 hover:text-blue-600 transition-colors"
						>
							<img
								v-if="post.author.avatar_url"
								:src="post.author.avatar_url"
								alt=""
								class="w-4 h-4 rounded-full object-cover"
							/>
							<Icon v-else icon="lucide:user" class="w-3.5 h-3.5" />
							{{ post.author.display_name }}
						</NuxtLink>
						<AuthorFollowButton
							v-if="post.author"
							:author-id="post.author.id"
							:author-name="post.author.display_name"
						/>
						<span class="flex items-center gap-1.5">
							<Icon icon="lucide:calendar" class="w-3.5 h-3.5" />
							{{ formatPostDate(publishedAt, locale) }}
						</span>
						<span v-if="updatedAt" class="flex items-center gap-1.5">
							<Icon icon="lucide:history" class="w-3.5 h-3.5" />
							{{ t("post.updated", { date: formatPostDate(updatedAt, locale) }) }}
						</span>
					</div>

					<p
						v-if="post.excerpt"
						:lang="post.language"
						class="mt-6 text-lg text-gray-600 dark:text-gray-400 leading-relaxed border-l-4 border-blue-200 dark:border-blue-800 pl-4 italic"
					>
						{{ post.excerpt }}
					</p>
				</header>

				<!-- Cover image: generated from the title, so it repeats the H1
             text verbatim. Decorative — an empty alt keeps screen readers from
             announcing the title twice. -->
				<div class="relative w-full aspect-[2/1] rounded-2xl overflow-hidden mb-10 shadow-lg">
					<CoverArt :title="post.title" />
					<div class="absolute inset-0 bg-gradient-to-t from-black/10 to-transparent" />
				</div>

				<PostAudio
					v-if="post.audio_url"
					:audio-url="post.audio_url"
					:transcript="post.audio_transcript"
					:duration-seconds="post.audio_duration_seconds"
					:language="post.language"
				/>

				<!-- Markdown content (density: the em-based body font/leading in
             MarkdownContent scale with the inherited --reader-density var set
             on <html> by useReadingDensity). Bilingual mode puts the current
             post and its public paired translation side by side (stacked on
             narrow screens) without changing the primary canonical URL. -->
				<div
					v-if="post.content && !bilingualEnabled"
					ref="proseEl"
					:lang="post.language"
					class="prose-config"
					@mouseup="highlight.onMouseUp"
				>
					<MarkdownContent :content="post.content" :image-metadata="post.image_metadata" />
				</div>
				<div
					v-else-if="post.content && bilingualEnabled"
					data-testid="bilingual-view"
					class="grid gap-8 lg:grid-cols-2"
				>
					<section class="min-w-0" :lang="post.language">
						<div class="mb-3 flex flex-wrap items-center gap-2">
							<span
								class="inline-flex rounded-full bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-700 dark:bg-blue-950/40 dark:text-blue-300"
							>
								{{ translationLanguageLabel(post.language) }}
							</span>
							<span
								v-if="post.ai_assisted"
								data-testid="bilingual-current-ai"
								class="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-xs font-medium text-violet-700 dark:bg-violet-950/40 dark:text-violet-300"
							>
								<Icon icon="lucide:sparkles" class="w-3 h-3" />
								{{ t("post.aiAssisted") }}
							</span>
						</div>
						<div ref="proseEl" class="prose-config" @mouseup="highlight.onMouseUp">
							<MarkdownContent :content="post.content" :image-metadata="post.image_metadata" />
						</div>
					</section>
					<section
						v-if="bilingualPeer"
						data-testid="bilingual-peer"
						class="min-w-0 border-t border-gray-100 pt-8 dark:border-gray-800 lg:border-l lg:border-t-0 lg:pl-8 lg:pt-0"
						:lang="bilingualPeer.language"
					>
						<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
							<span class="inline-flex flex-wrap items-center gap-2">
								<span
									class="inline-flex rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-950/40 dark:text-amber-300"
								>
									{{ translationLanguageLabel(bilingualPeer.language) }}
								</span>
								<span
									v-if="bilingualPeer.ai_assisted"
									data-testid="bilingual-peer-ai"
									class="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-xs font-medium text-violet-700 dark:bg-violet-950/40 dark:text-violet-300"
								>
									<Icon icon="lucide:sparkles" class="w-3 h-3" />
									{{ t("post.aiAssisted") }}
								</span>
							</span>
							<NuxtLink
								:to="`/posts/${bilingualPeer.slug}`"
								class="text-xs text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
							>
								{{ t("post.bilingual.openTranslation") }}
							</NuxtLink>
						</div>
						<div class="prose-config">
							<MarkdownContent
								:content="bilingualPeer.content"
								:image-metadata="bilingualPeer.image_metadata"
							/>
						</div>
					</section>
					<div
						v-else-if="translationPairLoading"
						data-testid="bilingual-loading"
						class="space-y-3"
						role="status"
						aria-busy="true"
					>
						<div class="h-4 w-2/3 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
						<div class="h-4 w-full rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
						<div class="h-4 w-5/6 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
					</div>
					<div
						v-else-if="translationPairError"
						data-testid="bilingual-error"
						class="rounded-xl border border-dashed border-gray-200 p-4 text-sm text-gray-500 dark:border-gray-700 dark:text-gray-400"
					>
						<p>{{ t("post.bilingual.loadFailed") }}</p>
						<button
							type="button"
							class="mt-2 text-sm font-medium text-blue-600 hover:underline dark:text-blue-400"
							@click="void loadTranslationPair()"
						>
							{{ t("post.bilingual.retry") }}
						</button>
					</div>
				</div>

				<!-- Select-to-highlight toolbar: appears at the
             selection while a signed-in reader selects text in the article. -->
				<Teleport to="body">
					<div
						v-if="highlight.selection.active"
						role="toolbar"
						:aria-label="t('post.highlight.save')"
						class="fixed z-[90] flex -translate-x-1/2 items-center gap-2 rounded-lg border border-gray-200 bg-white p-2 shadow-xl dark:border-gray-700 dark:bg-gray-900"
						:style="{
							left: highlight.selection.x + 'px',
							top: highlight.selection.y + 'px',
						}"
					>
						<input
							v-model="highlight.note"
							type="text"
							maxlength="1000"
							:placeholder="t('post.highlight.notePlaceholder')"
							class="w-40 rounded-md border border-gray-200 bg-gray-50 px-2 py-1 text-xs dark:border-gray-700 dark:bg-gray-800"
						/>
						<button
							type="button"
							class="inline-flex items-center gap-1 rounded-md bg-yellow-400/20 px-2.5 py-1 text-xs font-medium text-yellow-700 hover:bg-yellow-400/30 dark:text-yellow-300"
							@mousedown.prevent
							@click="highlight.save()"
						>
							<Icon icon="lucide:pencil" class="h-3.5 w-3.5" />
							{{ t("post.highlight.save") }}
						</button>
						<button
							type="button"
							class="px-1 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
							aria-label="cancel"
							@mousedown.prevent
							@click="highlight.cancel()"
						>
							<Icon icon="lucide:x" class="h-3.5 w-3.5" />
						</button>
					</div>
				</Teleport>
				<p
					v-if="highlight.saved"
					role="status"
					class="mt-2 text-sm text-emerald-700 dark:text-emerald-300"
				>
					{{ t("post.highlight.saved") }}
				</p>
				<p v-if="highlight.error" role="alert" class="mt-2 text-sm text-red-700 dark:text-red-400">
					{{ t("post.highlight.saveFailed") }}
				</p>

				<!-- Tags (each chip is followable in place for signed-in readers) -->
				<footer
					v-if="post.tags?.length"
					class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<div class="flex flex-wrap gap-2">
						<span
							v-for="tag in post.tags"
							:key="tag.id"
							class="inline-flex items-center bg-gray-100 dark:bg-gray-800 rounded-full text-xs font-medium"
						>
							<NuxtLink
								:to="{ path: '/', query: { tag_id: String(tag.id) } }"
								class="inline-flex items-center gap-1.5 px-3 py-1.5 text-gray-600 dark:text-gray-400 hover:bg-blue-50 dark:hover:bg-blue-900/30 hover:text-blue-600 dark:hover:text-blue-400 rounded-full transition-colors"
							>
								<Icon icon="lucide:tag" class="w-3 h-3" />
								{{ tag.name }}
							</NuxtLink>
							<TagFollowButton :tag-id="tag.id" :tag-name="tag.name" />
						</span>
					</div>
				</footer>

				<!-- Actions. While the main post is mid-SPA-refetch (prev/next or
             in-series "next part"), these controls still visibly belong to the
             OLD article the reader is looking at — a click would act on the
             wrong post. Disable them during the in-place refetch window (deep-
             dive: the related/adjacent/series sections already gate on their
             own pending; the action row was the one live surface left). -->
				<div
					class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800 flex flex-wrap items-center gap-4"
					:class="{ 'opacity-60': pending }"
				>
					<BookmarkButton :post-id="post.id" :post="post" variant="full" :disabled="pending" />
					<OfflineSaveButton :slug="post.slug" :title="post.title" :disabled="pending" />
					<span class="w-px h-6 bg-gray-200 dark:bg-gray-700" />
					<!-- Like: a signed-in reader's like is a durable cloud
               row and the button is a real toggle (second click un-likes and
               decrements the count); a guest's like stays the one-shot
               client-deduped POST /like (disabled once liked, no unlike). -->
					<button
						type="button"
						data-testid="like-button"
						:disabled="likeLoading || (!isAuthenticated && likedThisPost) || pending"
						:title="likedThisPost ? t('post.liked') : t('post.likes')"
						:aria-pressed="likedThisPost ? 'true' : 'false'"
						:aria-label="t('post.likesCount', { count: post.likes ?? 0 })"
						class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium transition-all duration-200 border disabled:opacity-60 disabled:cursor-not-allowed"
						:class="
							likedThisPost
								? 'border-pink-200 dark:border-pink-800 bg-pink-50 dark:bg-pink-900/20 text-pink-600 dark:text-pink-400'
								: 'border-gray-200 dark:border-gray-700 hover:bg-pink-50 dark:hover:bg-pink-900/20 hover:text-pink-600 dark:hover:text-pink-400 hover:border-pink-200 dark:hover:border-pink-800 active:scale-95'
						"
						@click="likedThisPost && isAuthenticated ? handleUnlike() : handleLike()"
					>
						<Icon
							:icon="likeLoading ? 'lucide:loader-2' : 'lucide:heart'"
							class="w-4 h-4"
							:class="{ 'animate-spin': likeLoading }"
						/>
						{{ (post.likes ?? 0).toLocaleString(localeTag(locale)) }}
					</button>
					<!-- Live region: the like count mutates after a round-trip; a screen
               reader that has moved focus never sees the button aria-label
               change, so announce the settled count here (HeaderSearch
               pattern). -->
					<span class="sr-only" role="status" aria-live="polite">
						{{ likedThisPost ? t("post.liked") : t("post.likes") }} ·
						{{ t("post.likesCount", { count: post.likes ?? 0 }) }}
					</span>
					<span v-if="likeError" role="alert" class="text-sm text-red-700 dark:text-red-400">{{
						likeError
					}}</span>
				</div>

				<!-- Share -->
				<div class="mt-6">
					<ShareButtons :title="post.title" :markdown="post.content" :image-url="shareImageUrl" />
				</div>

				<!-- Reading controls: A-/A+ body scale (existing), line height,
             measure width, focus mode and reduced motion. All are device-local,
             persisted, and never affect SSR/default output until toggled. -->
				<div
					class="mt-8 flex flex-wrap items-center gap-x-5 gap-y-3"
					data-testid="reading-preferences"
					:aria-label="t('post.readingPrefs.label')"
				>
					<div class="flex items-center gap-2">
						<span class="text-sm text-gray-600 dark:text-gray-300">{{
							t("post.density.label")
						}}</span>
						<span
							class="inline-flex items-center gap-1 border border-gray-200 dark:border-gray-700 rounded-full px-1 py-0.5"
							role="group"
							:aria-label="t('post.density.label')"
						>
							<button
								type="button"
								:disabled="densityMin"
								:aria-label="`A− ${t('post.density.decrease')}`"
								class="w-7 h-7 min-w-[44px] min-h-[44px] inline-flex items-center justify-center rounded-full text-sm text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 hover:text-gray-700 dark:hover:text-gray-200 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
								@click="densityDecrease"
							>
								A−
							</button>
							<button
								type="button"
								:disabled="densityMax"
								:aria-label="`A+ ${t('post.density.increase')}`"
								class="w-7 h-7 min-w-[44px] min-h-[44px] inline-flex items-center justify-center rounded-full text-base text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 hover:text-gray-700 dark:hover:text-gray-200 transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
								@click="densityIncrease"
							>
								A+
							</button>
						</span>
					</div>

					<div class="flex items-center gap-2">
						<span class="text-sm text-gray-600 dark:text-gray-300">{{
							t("post.readingPrefs.leading")
						}}</span>
						<span
							class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
							role="group"
							:aria-label="t('post.readingPrefs.leading')"
						>
							<button
								v-for="option in leadingOptions"
								:key="option.value"
								type="button"
								:data-testid="`reader-leading-${option.value}`"
								:aria-pressed="readingPrefs.leading === option.value"
								:class="[
									'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
									prefButtonClass(readingPrefs.leading === option.value),
								]"
								@click="setLeading(option.value)"
							>
								{{ t(option.labelKey) }}
							</button>
						</span>
					</div>

					<div class="flex items-center gap-2">
						<span class="text-sm text-gray-600 dark:text-gray-300">{{
							t("post.readingPrefs.width")
						}}</span>
						<span
							class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
							role="group"
							:aria-label="t('post.readingPrefs.width')"
						>
							<button
								v-for="option in widthOptions"
								:key="option.value"
								type="button"
								:data-testid="`reader-width-${option.value}`"
								:aria-pressed="readingPrefs.width === option.value"
								:class="[
									'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
									prefButtonClass(readingPrefs.width === option.value),
								]"
								@click="setWidth(option.value)"
							>
								{{ t(option.labelKey) }}
							</button>
						</span>
					</div>

					<div class="flex items-center gap-2">
						<span class="text-sm text-gray-600 dark:text-gray-300">{{
							t("post.readingPrefs.palette")
						}}</span>
						<span
							class="inline-flex items-center gap-0.5 border border-gray-200 dark:border-gray-700 rounded-full p-0.5"
							role="group"
							:aria-label="t('post.readingPrefs.palette')"
						>
							<button
								v-for="option in paletteOptions"
								:key="option.value"
								type="button"
								:data-testid="`reader-palette-${option.value}`"
								:aria-pressed="readingPrefs.palette === option.value"
								:class="[
									'px-2.5 py-1 rounded-full text-xs font-medium transition-colors',
									prefButtonClass(readingPrefs.palette === option.value),
								]"
								@click="setPalette(option.value)"
							>
								{{ t(option.labelKey) }}
							</button>
						</span>
					</div>

					<div class="flex flex-wrap items-center gap-2">
						<button
							type="button"
							data-testid="reader-focus-toggle"
							:aria-pressed="readingPrefs.focusMode"
							:class="[
								'inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium transition-colors',
								prefButtonClass(readingPrefs.focusMode),
							]"
							@click="onToggleFocusMode"
						>
							<Icon icon="lucide:focus" class="w-3.5 h-3.5" />
							{{ t("post.readingPrefs.focusMode") }}
						</button>
						<button
							type="button"
							data-testid="reader-motion-toggle"
							:aria-pressed="readingPrefs.reduceMotion"
							:class="[
								'inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium transition-colors',
								prefButtonClass(readingPrefs.reduceMotion),
							]"
							@click="toggleReduceMotion"
						>
							<Icon icon="lucide:sparkles" class="w-3.5 h-3.5" />
							{{ t("post.readingPrefs.reduceMotion") }}
						</button>
					</div>
				</div>

				<!-- Public update history (default-off experiment): summarizes what
             changed between published versions without exposing old content. -->
				<section
					v-if="postUpdatesEnabled && postUpdateEntries.length"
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
							v-for="entry in postUpdateEntries"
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
											field === 'content' &&
											(entry.content_added_lines || entry.content_removed_lines)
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

				<PostReferences v-if="references.length" :references="references" />

				<ArticleCitation
					v-if="post"
					:title="post.title"
					:url="citationUrl"
					:author="post.author?.display_name"
					:site-name="siteConfig.name"
					:published-at="post.publish_at ?? post.created_at"
					:slug="post.slug"
				/>

				<PostFeedback
					:key="post.id"
					:slug="post.slug"
					:initial-helpful="post.helpful_count ?? 0"
					:initial-unhelpful="post.unhelpful_count ?? 0"
					:disabled="pending"
				/>

				<!-- Comments: keyed by post id so SPA navigation (prev/next, related,
             TOC) between posts remounts the thread — useComments builds its path
             once at setup, so a reused instance would keep showing the previous
             article's comments (deep-dive finding). -->
				<section
					v-if="post.id"
					data-reading-chrome="comments"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<CommentList
						:key="post.id"
						ref="commentListRef"
						:post-id="post.id"
						:post-slug="post.slug"
					/>
					<!-- Closed posts keep existing comments but hide the comment form. -->
					<div
						v-if="post.comments_enabled !== false"
						class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800"
						:class="{ 'opacity-60': pending }"
					>
						<CommentForm
							:key="post.id"
							:post-id="post.id"
							:disabled="pending"
							@submitted="handleCommentSubmitted"
						/>
					</div>
					<p
						v-else
						role="note"
						class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800 text-sm text-gray-600 dark:text-gray-300 flex items-center gap-2"
					>
						<Icon icon="lucide:message-square-off" class="w-4 h-4" />
						{{ t("post.commentsClosed") }}
					</p>
				</section>

				<!-- Related Posts (gated on its own pending; on SPA nav it refetches for
             the new post and would otherwise keep showing the old post's set) -->
				<section
					v-if="!relatedPending && relatedPosts?.length"
					data-reading-chrome="related"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<h2
						class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2"
					>
						<Icon icon="lucide:file-text" class="w-5 h-5 text-blue-600" />
						{{ t("post.related") }}
					</h2>
					<div class="grid gap-4 sm:grid-cols-2">
						<NuxtLink
							v-for="rp in relatedPosts"
							:key="rp.id"
							:to="`/posts/${rp.slug}`"
							class="group relative p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-blue-200 dark:hover:border-blue-800 hover:shadow-lg transition-all duration-200"
						>
							<h3
								class="font-semibold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
							>
								{{ rp.title }}
							</h3>
							<p
								v-if="rp.excerpt"
								class="text-sm text-gray-600 dark:text-gray-400 mt-2 line-clamp-2"
							>
								{{ rp.excerpt }}
							</p>
							<div class="flex items-center gap-3 mt-3 text-xs text-gray-600 dark:text-gray-300">
								<span>{{ rp.category?.name }}</span>
								<span>{{ t("post.views", { count: rp.views }) }}</span>
							</div>
						</NuxtLink>
					</div>
				</section>

				<!-- Approved external mentions (Webmention), server-rendered when enabled. -->
				<section
					v-if="webmentionEnabled && !webmentionPending && webmentions.length"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<h2
						class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2"
					>
						<Icon icon="lucide:at-sign" class="w-5 h-5 text-emerald-500" />
						{{ t("post.webmentions") }}
					</h2>
					<ul class="grid gap-3 sm:grid-cols-2">
						<li v-for="mention in webmentions" :key="mention.id">
							<a
								:href="mention.source_url"
								target="_blank"
								rel="noopener noreferrer nofollow ugc"
								class="block p-4 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-emerald-200 dark:hover:border-emerald-800 hover:shadow-sm transition-all duration-200"
							>
								<span
									class="block font-medium text-gray-900 dark:text-gray-100 line-clamp-2 break-words"
								>
									{{ mention.source_title || webmentionSourceHost(mention.source_url) }}
								</span>
								<span class="mt-1 block text-xs text-gray-500 dark:text-gray-400 break-all">
									{{ webmentionSourceHost(mention.source_url) }}
								</span>
							</a>
						</li>
					</ul>
				</section>

				<!-- Latest signed publication manifest (default-off experiment).
             Renders only when the frontend flag is enabled and the post has
             a signed version; hidden while an SPA refetch is pending. -->
				<section
					v-if="publicationManifestEnabled && publicationManifestView"
					data-testid="post-publication-manifest"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<div class="flex flex-wrap items-start justify-between gap-4">
						<div class="min-w-0">
							<h2
								class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
							>
								<Icon icon="lucide:badge-check" class="w-5 h-5 text-emerald-500" />
								{{ t("post.manifest.title") }}
							</h2>
							<p class="mt-2 text-sm text-gray-600 dark:text-gray-400 flex flex-wrap gap-x-2">
								<span v-if="publicationManifestView.version != null">
									{{ t("post.manifest.version", { version: publicationManifestView.version }) }}
								</span>
								<span v-if="publicationManifestSignedDate">
									{{ t("post.manifest.signedAt", { date: publicationManifestSignedDate }) }}
								</span>
								<span v-if="publicationManifestView.keyId">{{
									publicationManifestView.keyId
								}}</span>
							</p>
							<p class="mt-1 text-xs text-gray-500 dark:text-gray-400 font-mono break-all">
								{{ t("post.manifest.canonicalHash") }}:
								<span :title="publicationManifestView.canonicalSha256">
									{{ shortHash(publicationManifestView.canonicalSha256) }}
								</span>
							</p>
							<p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
								{{ t("post.manifest.hint") }}
							</p>
						</div>
						<div class="flex flex-wrap items-center gap-2 shrink-0">
							<a
								:href="`/api/posts/${encodeURIComponent(post.slug)}/manifests/latest`"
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

				<!-- More from this author: the person-shaped discovery strip.
             Related Posts is topic-shaped; this is the writer's own recent work,
             so a reader who just enjoyed one post can browse the author in place.
             Hidden when the writer has nothing else public (or no pen name). -->
				<section
					v-if="post.author && moreByAuthorVisible"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<h2
						class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2"
					>
						<img
							v-if="post.author.avatar_url"
							:src="post.author.avatar_url"
							alt=""
							class="w-6 h-6 rounded-full object-cover"
						/>
						<Icon v-else icon="lucide:user" class="w-5 h-5 text-fuchsia-500" />
						{{ t("post.moreFromAuthor", { author: post.author.display_name }) }}
						<NuxtLink
							:to="`/authors/${post.author.id}`"
							class="ml-auto inline-flex items-center gap-1 text-xs font-medium text-fuchsia-600 dark:text-fuchsia-400 hover:text-fuchsia-700 dark:hover:text-fuchsia-300 transition-colors"
						>
							{{ t("post.moreFromAuthorAll") }}
							<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
						</NuxtLink>
					</h2>
					<div class="grid gap-4 sm:grid-cols-2">
						<NuxtLink
							v-for="ap in moreByAuthor"
							:key="ap.id"
							:to="`/posts/${ap.slug}`"
							class="group relative p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-fuchsia-200 dark:hover:border-fuchsia-800 hover:shadow-lg transition-all duration-200"
						>
							<h3
								class="font-semibold text-gray-900 dark:text-gray-100 group-hover:text-fuchsia-600 dark:group-hover:text-fuchsia-400 transition-colors line-clamp-2"
							>
								{{ ap.title }}
							</h3>
							<p
								v-if="ap.excerpt"
								class="text-sm text-gray-600 dark:text-gray-400 mt-2 line-clamp-2"
							>
								{{ ap.excerpt }}
							</p>
							<div class="flex items-center gap-3 mt-3 text-xs text-gray-600 dark:text-gray-300">
								<span v-if="ap.category">{{ ap.category.name }}</span>
								<span>{{ t("post.views", { count: ap.views }) }}</span>
							</div>
						</NuxtLink>
					</div>
				</section>

				<!-- Recommended for you: personalized, signed-in
             only, affinity-scored from this reader's history/bookmarks. Related
             Posts is topic-similar to THIS article; this strip is keyed to what
             the reader actually likes across the whole site — the article-end
             "what should I read next?" moment. Hidden for guests and when the
             response is empty/loading (no orphaned heading pattern). -->
				<section
					v-if="isAuthenticated && (personalRecsLoading || personalRecs.length)"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
				>
					<h2
						class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2"
					>
						<Icon icon="lucide:sparkles" class="w-5 h-5 text-fuchsia-500" />
						{{ t("post.recommendedForYou") }}
					</h2>
					<div v-if="personalRecsLoading" class="grid gap-4 sm:grid-cols-2">
						<div
							v-for="i in 2"
							:key="i"
							class="h-28 rounded-2xl border border-gray-100 dark:border-gray-800 animate-pulse"
						/>
					</div>
					<div v-else class="grid gap-4 sm:grid-cols-2">
						<NuxtLink
							v-for="rp in personalRecs.slice(0, 6)"
							:key="rp.id"
							:to="`/posts/${rp.slug}`"
							class="group relative p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-fuchsia-200 dark:hover:border-fuchsia-800 hover:shadow-lg transition-all duration-200"
						>
							<h3
								class="font-semibold text-gray-900 dark:text-gray-100 group-hover:text-fuchsia-600 dark:group-hover:text-fuchsia-400 transition-colors line-clamp-2"
							>
								{{ rp.title }}
							</h3>
							<p
								v-if="rp.excerpt"
								class="text-sm text-gray-600 dark:text-gray-400 mt-2 line-clamp-2"
							>
								{{ rp.excerpt }}
							</p>
							<div class="flex items-center gap-3 mt-3 text-xs text-gray-600 dark:text-gray-300">
								<span>{{ rp.category?.name }}</span>
								<span>{{ t("post.views", { count: rp.views }) }}</span>
							</div>
						</NuxtLink>
					</div>
				</section>

				<!-- Prev / Next linear navigation (public feed order); gated on its
             pending like Related so the old post's neighbors vanish on SPA nav -->
				<nav
					v-if="!adjacentPending && (adjacent?.previous || adjacent?.next)"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800 grid gap-4 sm:grid-cols-2"
					:aria-label="t('post.navigation')"
				>
					<NuxtLink
						v-if="adjacent?.previous"
						:to="`/posts/${adjacent.previous.slug}`"
						class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-blue-200 dark:hover:border-blue-800 hover:shadow-lg transition-all duration-200"
					>
						<span
							class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-blue-600 transition-colors"
						>
							<Icon icon="lucide:arrow-left" class="w-3.5 h-3.5" />
							{{ t("post.previousPost") }}
						</span>
						<h3
							class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
						>
							{{ adjacent.previous.title }}
						</h3>
					</NuxtLink>

					<NuxtLink
						v-if="adjacent?.next"
						:to="`/posts/${adjacent.next.slug}`"
						class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-blue-200 dark:hover:border-blue-800 hover:shadow-lg transition-all duration-200 sm:text-right"
					>
						<span
							class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-blue-600 transition-colors sm:flex-row-reverse"
						>
							{{ t("post.nextPost") }}
							<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
						</span>
						<h3
							class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
						>
							{{ adjacent.next.title }}
						</h3>
					</NuxtLink>
				</nav>

				<!-- In-series navigation: prev/next within the series order,
             shown only when the post belongs to a series with a resolved
             position. Gated on seriesPending so an SPA switch to a post from a
             DIFFERENT series never shows the old series' next/prev links. -->
				<nav
					v-if="!seriesPending && seriesNav"
					class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
					:aria-label="t('series.serialLabel')"
				>
					<div class="flex items-center justify-between gap-4 mb-4">
						<NuxtLink
							:to="`/series/${seriesNav.series.slug}`"
							class="inline-flex items-center gap-1.5 text-sm font-medium text-indigo-600 dark:text-indigo-400 hover:text-indigo-700 dark:hover:text-indigo-300 transition-colors"
						>
							<Icon icon="lucide:layers" class="w-4 h-4" />
							<span>{{ t("series.serialLabel") }} — {{ seriesNav.series.title }}</span>
						</NuxtLink>
						<span class="flex items-center gap-3 shrink-0">
							<!-- In-place series-follow: a signed-in reader
                   reading part N can subscribe to future parts without leaving
                   the post — the identical discoverability gap closed
                   for tags. Renders nothing for guests. -->
							<SeriesFollowButton
								:series-id="seriesNav.series.id"
								:series-title="seriesNav.series.title"
							/>
							<span class="text-xs text-gray-600 dark:text-gray-300">
								{{
									t("series.partLabel", { position: seriesNav.position, count: seriesNav.total })
								}}
							</span>
						</span>
					</div>
					<div class="grid gap-4 sm:grid-cols-2">
						<NuxtLink
							v-if="seriesNav.previous"
							:to="`/posts/${seriesNav.previous.slug}`"
							class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-indigo-200 dark:hover:border-indigo-800 hover:shadow-lg transition-all duration-200"
						>
							<span
								class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-indigo-600 transition-colors"
							>
								<Icon icon="lucide:arrow-left" class="w-3.5 h-3.5" />
								{{ t("series.previousPart") }}
							</span>
							<h3
								class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-indigo-600 dark:group-hover:text-indigo-400 transition-colors line-clamp-2"
							>
								{{ seriesNav.previous.title }}
							</h3>
						</NuxtLink>
						<NuxtLink
							v-if="seriesNav.next"
							:to="`/posts/${seriesNav.next.slug}`"
							class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-indigo-200 dark:hover:border-indigo-800 hover:shadow-lg transition-all duration-200 sm:text-right"
						>
							<span
								class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-indigo-600 transition-colors sm:flex-row-reverse"
							>
								{{ t("series.nextPart") }}
								<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
							</span>
							<h3
								class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-indigo-600 dark:group-hover:text-indigo-400 transition-colors line-clamp-2"
							>
								{{ seriesNav.next.title }}
							</h3>
						</NuxtLink>
					</div>
				</nav>
			</article>
		</div>
	</div>
</template>
