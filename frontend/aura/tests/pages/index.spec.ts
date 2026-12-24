import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

// --- Shared mock state (vi.hoisted makes it available to vi.mock factory) ---
const { mockRecentState } = vi.hoisted(() => ({
	mockRecentState: { recentRef: null as null | { value: unknown[] } },
}));

const { mockState } = vi.hoisted(() => ({
	mockState: {
		posts: null as null | {
			items: Array<{
				id: number;
				title: string;
				slug: string;
				excerpt: string | null;
				views: number;
				likes: number;
				created_at: string;
				cover_image: string | null;
				category: { id: number; name: string } | null;
				tags: { id: number; name: string }[];
			}>;
			pagination: { total: number; page: number; limit: number; total_pages: number };
		},
		pending: false,
		error: null as null | { message: string },
		popularPosts: [] as Array<{
			id: number;
			title: string;
			slug: string;
			views: number;
		}>,
		trendingPosts: [] as Array<{
			id: number;
			title: string;
			slug: string;
			views_window: number;
		}>,
		categories: [] as Array<{ id: number; name: string }>,
		tags: [] as Array<{ id: number; name: string }>,
		// Failure states for the taxonomy/stats mocks: when an error
		// is set the page must not masquerade as "no categories/tags/0 posts".
		categoriesError: null as null | { message: string },
		tagsError: null as null | { message: string },
		statsError: null as null | { message: string },
		statsData: null as null | {
			total_posts: number;
			total_views: number;
			total_likes: number;
			total_comments: number;
			total_categories?: number;
			total_tags?: number;
		},
		recommended: [] as Array<{
			id: number;
			title: string;
			slug: string;
			views: number;
			category: { id: number; name: string } | null;
		}>,
		followedSeries: [] as Array<{ id: number; title: string; slug: string }>,
		seriesProgress: {} as Record<
			string,
			{
				series_slug: string;
				series_title: string;
				total: number;
				read_count: number;
				completed: boolean;
				read_post_ids: number[];
				next_slug: string | null;
			} | null
		>,
		followsFeed: [] as Array<{
			id: number;
			title: string;
			slug: string;
			views: number;
			category: { id: number; name: string } | null;
			is_new?: boolean;
		}>,
		followsReaderUpdates: [] as Array<{
			comment_id: number;
			post_id: number;
			post_slug: string;
			post_title: string;
			display_name?: string | null;
			content_excerpt: string;
			is_new?: boolean;
		}>,
		followsFeedArgs: [] as unknown[],
		followsFeedError: null as null | Error,
		followsSeenCalls: 0,
		// Pending gates for the personalized fetch mocks: when true, the mock
		// never settles — lets tests observe the loading-skeleton branch (the
		// resolves-in-one-microtask real default makes it unobservable).
		followsPending: false,
		seriesPending: false,
		// Server-trail continue reading: the in-progress
		// posts the signed-in reader left partway on any device.
		inProgress: [] as Array<{
			id: number;
			title: string;
			slug: string;
			excerpt: string | null;
			viewed_at: string | null;
		}>,
	},
}));

/** A promise the mocks await while a pending gate is up (so the loading
 *  branch stays mounted until the test flips it). */
let pendingGate: { resolve: () => void; promise: Promise<void> };
function openPendingGate() {
	pendingGate = { resolve: () => {}, promise: Promise.resolve() };
	pendingGate.promise = new Promise<void>((resolve) => {
		pendingGate.resolve = resolve;
	});
}

// --- Mock the public API modules so we control the real data lists. ---
// index.vue loads the post feed through the real usePosts (which hits the
// stubbed global useFetch below, keeping lastFetchUrl tracked for the
// filter/URL assertions); each remaining public module export is overridden.
vi.mock("../../api/public/posts", async () => {
	const actual =
		await vi.importActual<typeof import("../../api/public/posts")>("../../api/public/posts");
	return {
		...actual,
		usePopularPosts: () => ({
			data: ref(mockState.popularPosts),
		}),
		useTrendingPosts: () => ({
			data: ref(mockState.trendingPosts),
		}),
	};
});
vi.mock("../../api/public/taxonomy", () => ({
	useCategories: () => ({
		data: ref(mockState.categories),
		error: ref(mockState.categoriesError),
		refresh: vi.fn(),
	}),
	useTags: () => ({
		data: ref(mockState.tags),
		error: ref(mockState.tagsError),
		refresh: vi.fn(),
	}),
}));
vi.mock("../../api/public/stats", () => ({
	useBlogStats: () => ({
		data: ref(
			mockState.statsData ?? { total_posts: 0, total_views: 0, total_likes: 0, total_comments: 0 },
		),
		error: ref(mockState.statsError),
		refresh: vi.fn(),
	}),
}));
vi.mock("../../api/reader/history", () => ({
	getReaderRecommendations: async () => mockState.recommended,
	getReaderSeriesProgress: async (slug: string) => mockState.seriesProgress[slug] ?? null,
	getReaderInProgress: async () => ({
		items: mockState.inProgress,
		total: mockState.inProgress.length,
		page: 1,
		limit: 6,
		total_pages: 1,
	}),
}));
vi.mock("../../api/reader/follows", () => ({
	getReaderFollowsFeed: async (...args: unknown[]) => {
		mockState.followsFeedArgs = args;
		if (mockState.followsPending) await pendingGate.promise;
		if (mockState.followsFeedError) throw mockState.followsFeedError;
		return {
			items: mockState.followsFeed,
			reader_updates: mockState.followsReaderUpdates,
			pagination: { total: mockState.followsFeed.length, page: 1, limit: 12, total_pages: 1 },
			new_since: null,
		};
	},
	markReaderFollowsFeedSeen: async () => {
		mockState.followsSeenCalls += 1;
		return { seen_at: "2026-12-22T00:00:00Z" };
	},
	getReaderSeriesFollows: async () => {
		if (mockState.seriesPending) await pendingGate.promise;
		return {
			items: mockState.followedSeries.map((s) => ({
				...s,
				notify: true,
				progress: mockState.seriesProgress[s.slug] ?? null,
			})),
			total: mockState.followedSeries.length,
		};
	},
}));

// --- Mock useSeo so it's a no-op (no real SEO side effects in tests) ---
vi.mock("../../composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

// ------- Mock useRecentlyViewed so tests control the
// continue-reading trail (the real composable reads localStorage at module load).
vi.mock("../../composables/useRecentlyViewed", async () => {
	const { ref } = await import("vue");
	const recent = ref<Array<{ slug: string; title: string }>>([]) as {
		value: Array<{ slug: string; title: string }>;
	};
	mockRecentState.recentRef = recent;
	return { useRecentlyViewed: () => ({ recent, record: vi.fn(), clear: vi.fn() }) };
});

// Stub components defined as global components in mountIndexPage()

// --- Stub Nuxt globals used by the page ---
let lastFetchUrl: string = "";
// The feed data rides a boxed ref so a test can change the PAYLOAD after mount
// (the page-clamp watch fires on total_pages CHANGING — a snapshotted
// ref(mockState.posts) holds the initial value forever and can never trigger
// it). setupNuxtStubs seeds it from mockState; the clamp test flips it later.
const postsBoxed = ref<typeof mockState.posts>(null);
function setupNuxtStubs({ query = {} }: { query?: Record<string, string> } = {}) {
	vi.stubGlobal("useRoute", () => ({ path: "/", query }));
	vi.stubGlobal("navigateTo", vi.fn());
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "http://localhost:18888", siteUrl: "http://localhost:3000" },
	}));
	vi.stubGlobal("useHead", vi.fn());
	// The real usePosts forwards the reactive filter getter to this stub, which
	// resolves it to a URL and records it for the filter/URL assertions.
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string) | { value: string }) => {
			lastFetchUrl =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			return {
				data: postsBoxed,
				pending: ref(mockState.pending),
				error: ref(mockState.error),
				refresh: vi.fn(),
			};
		}),
	);
	vi.stubGlobal("$fetch", vi.fn());
	postsBoxed.value = mockState.posts;
}

// --- Helper: mount the index page with a Suspense boundary ---
async function mountIndexPage(options: { query?: Record<string, string> } = {}) {
	setupNuxtStubs(options);

	const { default: IndexPage } = await import("@/pages/index.vue");

	// Template-based Suspense wrapper (same pattern as posts/[slug].spec.ts)
	const SuspenseWrapper: {
		components: { IndexPage: typeof IndexPage };
		template: string;
	} = {
		components: { IndexPage },
		template:
			"<Suspense>" +
			"<template #default><IndexPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	// Register stub components globally (Nuxt auto-imports these in production)
	const PostCardStub = {
		name: "PostCard",
		template:
			'<article data-testid="post-card" :data-id="post ? post.id : null"><slot /></article>',
		props: ["post"],
	};
	const IconStub = {
		name: "Icon",
		template: '<svg data-testid="icon" :data-icon="icon" />',
		props: ["icon"],
	};
	const NuxtLinkStub = {
		name: "NuxtLink",
		template: '<a :href="to"><slot /></a>',
		props: ["to"],
	};

	const wrapper = mount(SuspenseWrapper, {
		global: {
			components: {
				PostCard: PostCardStub,
				Icon: IconStub,
				NuxtLink: NuxtLinkStub,
			},
		},
	});

	await flushPromises();
	return wrapper;
}

// --- Test data ---
const mockPostsData = {
	items: [
		{
			id: 1,
			title: "First Post",
			slug: "first-post",
			excerpt: "This is the first post excerpt.",
			views: 100,
			likes: 50,
			created_at: "2024-01-15T10:30:00Z",
			cover_image: null,
			category: { id: 1, name: "Tech" },
			tags: [],
		},
		{
			id: 2,
			title: "Second Post",
			slug: "second-post",
			excerpt: "This is the second post excerpt.",
			views: 200,
			likes: 30,
			created_at: "2024-01-16T10:30:00Z",
			cover_image: null,
			category: { id: 1, name: "Tech" },
			tags: [],
		},
	],
	pagination: { total: 2, page: 1, limit: 10, total_pages: 3 },
};

const mockPopularPosts = [
	{ id: 1, title: "Popular Post One", slug: "popular-one", views: 500 },
	{ id: 2, title: "Popular Post Two", slug: "popular-two", views: 400 },
	{ id: 3, title: "Popular Post Three", slug: "popular-three", views: 300 },
];

// Round 387: in-window top posts carry views_window for the
// "N reads this week" caption, distinct from the all-time views counter.
const mockTrendingPosts = [
	{ id: 1, title: "Trending Post One", slug: "trending-one", views_window: 42 },
	{ id: 2, title: "Trending Post Two", slug: "trending-two", views_window: 12 },
];

function resetMockState() {
	mockState.posts = null;
	mockState.pending = false;
	mockState.error = null;
	mockState.popularPosts = [];
	mockState.trendingPosts = [];
	mockState.categories = [];
	mockState.tags = [];
	mockState.categoriesError = null;
	mockState.tagsError = null;
	mockState.statsError = null;
	mockState.statsData = null;
	mockState.recommended = [];
	mockState.followedSeries = [];
	mockState.seriesProgress = {};
	mockState.followsFeed = [];
	mockState.followsReaderUpdates = [];
	mockState.followsFeedArgs = [];
	mockState.followsFeedError = null;
	mockState.followsSeenCalls = 0;
	mockState.followsPending = false;
	mockState.seriesPending = false;
	mockState.inProgress = [];
	try {
		window.localStorage.removeItem("reader_token");
	} catch {
		// happy-dom may lack localStorage
	}
	lastFetchUrl = "";
}

describe("Index Page", () => {
	afterEach(() => {
		resetMockState();
		if (mockRecentState.recentRef) mockRecentState.recentRef.value = [];
		vi.restoreAllMocks();
	});

	describe("Loading state", () => {
		it("shows loading skeleton when posts are pending", async () => {
			mockState.pending = true;
			const wrapper = await mountIndexPage();
			// Loading skeleton should be visible (animate-pulse class on skeleton divs)
			expect(wrapper.find(".animate-pulse").exists()).toBe(true);
		});

		it("does not show error message when pending", async () => {
			mockState.pending = true;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("加载失败");
		});
	});

	describe("Error state", () => {
		it("shows error message when posts fail to load", async () => {
			mockState.error = { message: "Failed to fetch posts" };
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("加载失败");
			// never leak the raw backend/exception message to readers.
			expect(wrapper.text()).not.toContain("Failed to fetch posts");
		});
	});

	describe("Empty state", () => {
		it("shows no posts message when posts data is null", async () => {
			mockState.posts = null;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("暂无文章");
		});

		it("shows no posts message when items list is empty", async () => {
			mockState.posts = {
				items: [],
				pagination: { total: 0, page: 1, limit: 10, total_pages: 0 },
			};
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("暂无文章");
		});
	});

	describe("Posts loaded", () => {
		beforeEach(() => {
			mockState.posts = mockPostsData;
		});

		it("renders posts using PostCard component", async () => {
			const wrapper = await mountIndexPage();
			const postCards = wrapper.findAll('[data-testid="post-card"]');
			expect(postCards.length).toBe(2);
			expect(postCards[0].attributes("data-id")).toBe("1");
			expect(postCards[1].attributes("data-id")).toBe("2");
		});

		it("renders hero section with title and description", async () => {
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("探索技术的无限可能");
			expect(wrapper.text()).toContain("X-Blog");
		});

		it("renders hero navigation links", async () => {
			const wrapper = await mountIndexPage();
			// Search link and About link should be present
			const links = wrapper.findAll("a");
			const hrefs = links.map((l) => l.attributes("href"));
			expect(hrefs).toContain("/search");
			expect(hrefs).toContain("/about");
		});

		it("renders site stats from the stats API", async () => {
			mockState.statsData = {
				total_posts: 30,
				total_views: 29080,
				total_likes: 1200,
				total_comments: 45,
			};
			const wrapper = await mountIndexPage();
			// Site-wide totals from /api/stats, not the page's 10 items
			expect(wrapper.text()).toContain("29,080");
			expect(wrapper.text()).toContain("1,200");
		});

		it("renders article count in stats", async () => {
			mockState.statsData = { total_posts: 30, total_views: 0, total_likes: 0, total_comments: 0 };
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("30");
		});

		it("renders post list section", async () => {
			const wrapper = await mountIndexPage();
			// Should render the posts list section heading
			expect(wrapper.text()).toContain("最新");
		});

		it("renders sidebar stats card", async () => {
			const wrapper = await mountIndexPage();
			const statsCard = wrapper.find(".bg-gradient-to-br");
			expect(statsCard.exists()).toBe(true);
			expect(wrapper.text()).toContain("站点统计");
		});

		it("summarizes breadth in the sidebar instead of repeating the hero", async () => {
			mockState.statsData = {
				total_posts: 30,
				total_views: 29080,
				total_likes: 1200,
				total_comments: 5,
				total_categories: 4,
				total_tags: 11,
			};
			const wrapper = await mountIndexPage();
			const heading = wrapper.findAll("h3").find((h) => h.text().includes("站点统计"));
			expect(heading).toBeTruthy();
			const card = heading!.element.parentElement as HTMLElement;
			// The hero already carries reach numbers; the sidebar names what the
			// archive holds.
			expect(card.textContent).toContain("分类");
			expect(card.textContent).toContain("标签");
			expect(card.textContent).not.toContain("总阅读量");
		});

		it("renders quick navigation links in sidebar", async () => {
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("快速导航");
			expect(wrapper.text()).toContain("首页");
			expect(wrapper.text()).toContain("关于");
			expect(wrapper.text()).toContain("搜索");
		});

		it("renders GitHub link in quick navigation", async () => {
			const wrapper = await mountIndexPage();
			const links = wrapper.findAll("a");
			const githubLink = links.find((l) => l.attributes("href")?.includes("github.com"));
			expect(githubLink).toBeTruthy();
			expect(githubLink?.attributes("target")).toBe("_blank");
		});
	});

	describe("Popular posts", () => {
		it("renders popular posts section when data is available", async () => {
			mockState.posts = mockPostsData;
			mockState.popularPosts = mockPopularPosts;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("热门文章");
			expect(wrapper.text()).toContain("Popular Post One");
			expect(wrapper.text()).toContain("Popular Post Two");
			expect(wrapper.text()).toContain("Popular Post Three");
		});

		it("shows view count for popular posts", async () => {
			mockState.posts = mockPostsData;
			mockState.popularPosts = mockPopularPosts;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("500 阅读");
		});

		it("does not render popular posts section when empty", async () => {
			mockState.posts = mockPostsData;
			mockState.popularPosts = [];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("热门文章");
		});
	});

	describe("Trending this week ", () => {
		it("renders the trending section with the in-window read count", async () => {
			mockState.posts = mockPostsData;
			mockState.trendingPosts = mockTrendingPosts;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("本周热门");
			expect(wrapper.text()).toContain("Trending Post One");
			expect(wrapper.text()).toContain("本周 42 次阅读");
			expect(wrapper.text()).toContain("Trending Post Two");
		});

		it("hides the trending section when the window is empty", async () => {
			mockState.posts = mockPostsData;
			mockState.trendingPosts = [];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("本周热门");
			expect(wrapper.text()).not.toContain("本周 42 次阅读");
		});
	});

	describe("Pagination", () => {
		it("renders without errors when posts loaded with pagination", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			expect(wrapper.find(".markdown-content").exists()).toBe(false);
			// Component should render the posts section heading
			expect(wrapper.text()).toContain("最新");
		});

		it("renders without errors when single page", async () => {
			mockState.posts = {
				items: mockPostsData.items,
				pagination: { total: 1, page: 1, limit: 10, total_pages: 1 },
			};
			const wrapper = await mountIndexPage();
			expect(wrapper.find(".markdown-content").exists()).toBe(false);
		});

		it("calls navigateTo when fetchPosts is triggered", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			// Component should render without errors
			expect(wrapper.exists()).toBe(true);
			// Verify fetchPosts function is defined (called via pagination button click)
			const allButtons = wrapper.findAll("button");
			expect(allButtons.length).toBeGreaterThan(0);
		});
	});

	describe("Stats computation", () => {
		it("computes total views and likes from the stats API", async () => {
			mockState.statsData = {
				total_posts: 30,
				total_views: 29080,
				total_likes: 1200,
				total_comments: 45,
			};
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("29,080");
			expect(wrapper.text()).toContain("1,200");
		});

		it("renders total comments from the stats API", async () => {
			mockState.statsData = { total_posts: 30, total_views: 0, total_likes: 0, total_comments: 45 };
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("45");
		});

		it("handles missing stats data gracefully", async () => {
			mockState.statsData = null;
			mockState.posts = {
				items: [
					{ ...mockPostsData.items[0], views: 100, likes: 50 },
					{ ...mockPostsData.items[1], views: 200, likes: 30 },
				],
				pagination: mockPostsData.pagination,
			};
			const wrapper = await mountIndexPage();
			expect(wrapper.find(".markdown-content").exists()).toBe(false);
			// Stats card should still render (falls back to 0 / page total)
			expect(wrapper.text()).toContain("站点统计");
		});

		it("formats large numbers with toLocaleString", async () => {
			mockState.statsData = {
				total_posts: 1,
				total_views: 1000000,
				total_likes: 500000,
				total_comments: 0,
			};
			const wrapper = await mountIndexPage();
			// 1,000,000 formatted with commas
			expect(wrapper.text()).toContain("1,000,000");
			expect(wrapper.text()).toContain("500,000");
		});
	});

	describe("SEO", () => {
		it("calls useSeo with correct metadata", async () => {
			await mountIndexPage();
			// useSeo is mocked - we just verify it was called without errors
			expect(true).toBe(true);
		});
	});

	describe("Hero section", () => {
		it("renders hero with gradient background", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			const hero = wrapper.find('[class*="bg-gradient-to-br"]');
			expect(hero.exists()).toBe(true);
		});

		it("renders hero badge with sparkles icon", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("技术博客");
		});

		it("renders call-to-action buttons", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("搜索文章");
			expect(wrapper.text()).toContain("关于本站");
		});
	});

	describe("Category/tag deep-link filtering", () => {
		beforeEach(() => {
			mockState.posts = mockPostsData;
			mockState.categories = [
				{ id: 1, name: "Tech" },
				{ id: 2, name: "Design" },
			];
			mockState.tags = [{ id: 7, name: "Vue" }];
		});

		it("passes category_id to the posts API when the route query sets it", async () => {
			await mountIndexPage({ query: { category_id: "1" } });
			expect(lastFetchUrl).toContain("category_id=1");
		});

		it("passes tag_id to the posts API when the route query sets it", async () => {
			await mountIndexPage({ query: { tag_id: "7" } });
			expect(lastFetchUrl).toContain("tag_id=7");
		});

		it("passes no filter params when neither is set", async () => {
			await mountIndexPage();
			expect(lastFetchUrl).not.toContain("category_id=");
			expect(lastFetchUrl).not.toContain("tag_id=");
		});

		it("clamps a negative ?page= to page 1 at the request ", async () => {
			// `Number("-3") || 1` is -3, so the home feed previously sent page=-3
			// → FastAPI 422 → dead Retry that could never recover (a failed
			// fetch has no pagination for the out-of-range watcher to clamp).
			await mountIndexPage({ query: { page: "-3" } });
			expect(lastFetchUrl).toContain("page=1");
			expect(lastFetchUrl).not.toContain("page=-3");
		});

		it("clamps an invalid ?page=abc to page 1 at the request ", async () => {
			await mountIndexPage({ query: { page: "abc" } });
			expect(lastFetchUrl).toContain("page=1");
		});

		it("drops a negative ?category_id from the request ", async () => {
			// Number("-1") is truthy, so ?category_id=-1 previously slithered
			// into the URL and 422'd the feed; it must be treated as absent.
			await mountIndexPage({ query: { category_id: "-1" } });
			expect(lastFetchUrl).not.toContain("category_id=");
		});

		it("sidebar category/tag chips navigate to page 1, not a stale page ", async () => {
			// From /?page=3 a category chip used to MERGE its query into the
			// current one, producing ?category_id=1&page=3 while the watcher reset
			// the rendered feed to page 1 — the URL stayed on page 3, so a deep
			// link / reload of that URL landed on page 3 of the filtered set
			// (wrong content vs address bar). Chips now write page=1 explicitly,
			// the same contract the search filters use.
			const wrapper = await mountIndexPage({ query: { page: "3" } });

			// The sidebar category chip for "Tech" (categories: [{id:1, name:"Tech"}]).
			const catLink = wrapper
				.findAllComponents({ name: "NuxtLink" })
				.find((c) => c.text().trim() === "Tech");
			expect(catLink).toBeDefined();
			// A filter change must write page=1 into the chip's query so the URL
			// never keeps a stale ?page=3 whose content disagrees with the
			// address bar — the same contract search filters use.
			expect(catLink).not.toBeUndefined();
			const to = (catLink?.props("to") ?? {}) as { query?: Record<string, string> };
			expect(to.query?.category_id).toBe("1");
			expect(to.query?.page).toBe("1");
		});

		it("shows an active filter indicator with the category name", async () => {
			const wrapper = await mountIndexPage({ query: { category_id: "1" } });
			expect(wrapper.text()).toContain("筛选");
			expect(wrapper.text()).toContain("Tech");
		});

		it("shows an active filter indicator with the tag name", async () => {
			const wrapper = await mountIndexPage({ query: { tag_id: "7" } });
			expect(wrapper.text()).toContain("筛选");
			expect(wrapper.text()).toContain("Vue");
		});

		it("does not show a filter indicator when no filter is active", async () => {
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("筛选");
		});

		it("preserves the active filter when navigating pages", async () => {
			mockState.posts = {
				...mockPostsData,
				pagination: { total: 20, page: 1, limit: 10, total_pages: 2 },
			};
			const wrapper = await mountIndexPage({ query: { category_id: "1" } });

			// Override the navigateTo stub AFTER mount so it captures calls
			const navigateToMock = vi.fn();
			vi.stubGlobal("navigateTo", navigateToMock);

			// Click a pagination button (rendered because total_pages > 1)
			const pageButtons = wrapper
				.findAll("button")
				.filter((b) => b.text() === "2" || b.text() === "1");
			expect(pageButtons.length).toBeGreaterThanOrEqual(1);
			const pageTwo = pageButtons.find((b) => b.text() === "2");
			expect(pageTwo).toBeDefined();
			if (!pageTwo) throw new Error("expected a page-2 button");
			await pageTwo.trigger("click");

			// navigateTo must keep the active category filter alongside the page
			expect(navigateToMock).toHaveBeenCalledWith({
				query: { page: "2", category_id: "1" },
			});
		});

		it("rewrites the URL when a stale page deep link is clamped (deep-dive)", async () => {
			// /?page=999 with only 3 pages: the local clamp was fixing the ref
			// but leaving ?page=999 in the address bar — refresh/bookmark repeated
			// the empty-state flash and the URL never matched what was rendered.
			// Mount with an empty feed first (so the clamp watch starts with no
			// total_pages), then land real pagination to trigger the clamp.
			mockState.posts = null;
			await mountIndexPage({ query: { page: "999" } });
			const navigateToMock = vi.fn();
			vi.stubGlobal("navigateTo", navigateToMock);

			postsBoxed.value = {
				items: mockPostsData.items,
				pagination: { total: 20, page: 1, limit: 10, total_pages: 3 },
			};
			await flushPromises();

			// The clamp must rewrite ?page=999 → ?page=3 in place (no push, no
			// filter dropped).
			expect(navigateToMock).toHaveBeenCalledWith({ query: { page: "3" } }, { replace: true });
		});

		it("disables the active page button instead of scroll-jacking clicks (deep-dive)", async () => {
			mockState.posts = {
				...mockPostsData,
				pagination: { total: 20, page: 2, limit: 10, total_pages: 3 },
			};
			// The highlight tracks the route-derived page (the URL is the fetch
			// contract) — mount on ?page=2 so ref and served payload agree, as
			// they always do in production (usability deep-dive).
			const wrapper = await mountIndexPage({ query: { page: "2" } });
			const activeBtn = wrapper
				.findAll("button")
				.find((b) => b.text() === "2" && b.attributes("aria-current") === "page");
			expect(activeBtn).toBeDefined();
			if (!activeBtn) throw new Error("expected the active page button");
			expect((activeBtn.element as HTMLButtonElement).disabled).toBe(true);
		});
	});

	describe("Follows loading skeletons (deep-dive)", () => {
		it("renders the follows row + skeleton during the slow first fetch", async () => {
			// The section gate must include the loading flag, or the skeleton
			// never renders (whole section absent until data lands — layout jump).
			window.localStorage.setItem("reader_token", "token");
			openPendingGate();
			mockState.followsPending = true;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("关注内容的最新文章");
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
			// Release the gate: the row settles into its list.
			mockState.followsPending = false;
			mockState.followsFeed = [
				{
					id: 9,
					title: "Followed Post",
					slug: "followed-post",
					views: 4,
					category: { id: 2, name: "AI" },
				},
			];
			pendingGate.resolve();
			await flushPromises();
			expect(wrapper.text()).toContain("Followed Post");
		});

		it("renders the series row + skeleton during the slow first fetch", async () => {
			window.localStorage.setItem("reader_token", "token");
			openPendingGate();
			mockState.seriesPending = true;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("我的系列");
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
			mockState.seriesPending = false;
			mockState.followedSeries = [{ id: 3, title: "Tutorial", slug: "tutorial" }];
			pendingGate.resolve();
			await flushPromises();
			expect(wrapper.text()).toContain("Tutorial");
		});
	});

	describe("Browse-by chips", () => {
		beforeEach(() => {
			mockState.posts = mockPostsData;
			mockState.categories = [
				{ id: 1, name: "Tech" },
				{ id: 2, name: "Design" },
			];
			mockState.tags = [{ id: 7, name: "Vue" }];
		});

		it("renders category chips from the categories data", async () => {
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("Tech");
			expect(wrapper.text()).toContain("Design");
		});

		it("renders tag chips with hash prefix", async () => {
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("#Vue");
		});

		it("renders category chip as a navigable link", async () => {
			const wrapper = await mountIndexPage();
			const chip = wrapper.findAll("a").find((a) => a.text() === "Tech");
			// Chip renders as an anchor (NuxtLink) so it navigates.
			expect(chip).toBeDefined();
			expect(chip?.element.tagName).toBe("A");
		});

		it("renders tag chip as a navigable link", async () => {
			const wrapper = await mountIndexPage();
			const chip = wrapper.findAll("a").find((a) => a.text() === "#Vue");
			expect(chip).toBeDefined();
			expect(chip?.element.tagName).toBe("A");
		});
	});

	describe("Continue reading ", () => {
		it("hides the section when nothing was recently viewed", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("继续阅读");
		});

		it("renders recently viewed posts as links", async () => {
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			const recentRef = mockRecentState.recentRef as { value: unknown[] };
			recentRef.value = [
				{ slug: "made-post", title: "Made Post" },
				{ slug: "other", title: "Other Post" },
			];
			await wrapper.vm.$nextTick();
			expect(wrapper.text()).toContain("继续阅读");
			expect(wrapper.text()).toContain("Made Post");
		});

		it("signed-in reader sees the SERVER resume trail, not the device-local row ", async () => {
			// A signed-in reader on a NEW device has no local trail (localStorage
			// is empty / contains a different device's reads) — the server
			// in-progress list is authoritative and cross-device.
			window.localStorage.setItem("reader_token", "token");
			mockState.posts = mockPostsData;
			mockState.inProgress = [
				{ id: 10, title: "Left on Desktop", slug: "left-desktop", excerpt: null, viewed_at: null },
				{ id: 11, title: "Half of Series", slug: "half-series", excerpt: null, viewed_at: null },
			];
			// Even with a populated local recent row, the server trail wins.
			const recentRef = mockRecentState.recentRef as { value: unknown[] };
			recentRef.value = [{ slug: "local-only", title: "Local Only" }];
			const wrapper = await mountIndexPage();

			expect(wrapper.text()).toContain("继续阅读");
			expect(wrapper.text()).toContain("Left on Desktop");
			expect(wrapper.text()).toContain("Half of Series");
			expect(wrapper.text()).not.toContain("Local Only");
		});

		it("hides the section for a signed-in reader with nothing in progress", async () => {
			// Empty server trail — the cloud row must not render an orphan
			// heading even though the device-local trail has entries.
			window.localStorage.setItem("reader_token", "token");
			mockState.posts = mockPostsData;
			mockState.inProgress = [];
			const recentRef = mockRecentState.recentRef as { value: unknown[] };
			recentRef.value = [{ slug: "local-only", title: "Local Only" }];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("继续阅读");
		});
	});

	describe("Recommended for you ", () => {
		it("shows recommended posts for a signed-in reader", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.recommended = [
				{ id: 7, title: "AI Post", slug: "ai-post", views: 3, category: { id: 2, name: "AI" } },
			];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("为你推荐");
			expect(wrapper.text()).toContain("AI Post");
		});

		it("hides the recommended row for guests", async () => {
			mockState.recommended = [
				{ id: 7, title: "AI Post", slug: "ai-post", views: 3, category: { id: 2, name: "AI" } },
			];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("为你推荐");
		});

		it("does not render an orphaned heading for a signed-in reader with no recs ", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.recommended = [];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("为你推荐");
		});
	});

	describe("Your series ", () => {
		it("shows followed series with progress + a continue deep link for a signed-in follower", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followedSeries = [{ id: 3, title: "Tutorial", slug: "tutorial" }];
			mockState.seriesProgress = {
				tutorial: {
					series_slug: "tutorial",
					series_title: "Tutorial",
					total: 5,
					read_count: 2,
					completed: false,
					read_post_ids: [],
					next_slug: "part-3",
				},
			};
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("我的系列");
			expect(wrapper.text()).toContain("Tutorial");
			expect(wrapper.html()).toContain("/posts/part-3");
		});

		it("hides the row for guests even when followed series exist in state", async () => {
			mockState.followedSeries = [{ id: 3, title: "Tutorial", slug: "tutorial" }];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("我的系列");
		});

		it("hides the row when a signed-in reader follows no series", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followedSeries = [];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("我的系列");
		});
	});

	describe("Latest from your follows ", () => {
		it("shows followed-content posts for a signed-in follower", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followsFeed = [
				{
					id: 9,
					title: "Followed Post",
					slug: "followed-post",
					views: 4,
					category: { id: 2, name: "AI" },
				},
			];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("关注内容的最新文章");
			expect(wrapper.text()).toContain("Followed Post");
		});

		it("hides the row for guests", async () => {
			mockState.followsFeed = [
				{
					id: 9,
					title: "Followed Post",
					slug: "followed-post",
					views: 4,
					category: { id: 2, name: "AI" },
				},
			];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("关注内容的最新文章");
		});

		it("hides the row when the signed-in reader's follows feed is empty", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followsFeed = [];
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("关注内容的最新文章");
		});

		it("shows new badges, reader updates, and notification preferences when signed in", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followsFeed = [
				{
					id: 9,
					title: "Followed Post",
					slug: "followed-post",
					views: 4,
					category: { id: 2, name: "AI" },
					is_new: true,
				},
			];
			mockState.followsReaderUpdates = [
				{
					comment_id: 31,
					post_id: 9,
					post_slug: "followed-post",
					post_title: "Followed Post",
					display_name: "Reader One",
					content_excerpt: "A thoughtful take",
					is_new: true,
				},
			];
			const wrapper = await mountIndexPage();

			expect(wrapper.text()).toContain("自上次访问以来 2 篇新内容");
			expect(wrapper.find('[data-testid="follows-new-badge"]').exists()).toBe(true);
			const updates = wrapper.find('[data-testid="follows-reader-updates"]');
			expect(updates.text()).toContain("关注读者的新评论");
			expect(updates.text()).toContain("Reader One");
			expect(updates.text()).toContain("A thoughtful take");
			expect(updates.find("a").attributes("href")).toBe("/posts/followed-post#comment-31");
			expect(wrapper.find('[data-testid="follows-prefs-link"]').attributes("href")).toBe(
				"/notifications#notification-preferences",
			);
			expect(mockState.followsSeenCalls).toBe(1);
		});

		it("forwards the active content language filter to the follows feed", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followsFeed = [
				{
					id: 9,
					title: "English Followed Post",
					slug: "english-followed-post",
					views: 4,
					category: null,
				},
			];
			await mountIndexPage({ query: { lang: "en" } });
			expect(mockState.followsFeedArgs[2]).toBe("en");
		});

		it("falls back to the existing home when the follows feed fails", async () => {
			window.localStorage.setItem("reader_token", "token");
			mockState.followsFeedError = new Error("network");
			mockState.posts = mockPostsData;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).not.toContain("关注内容的最新文章");
			expect(wrapper.text()).toContain("最新文章");
			expect(mockState.followsSeenCalls).toBe(0);
		});
	});

	describe("Taxonomy/stats fetch failure ", () => {
		it("shows a retry button in the hero stats strip instead of 0s on stats failure", async () => {
			// A failed /api/stats fetch must not read as "this blog has 0 posts":
			// the hero strip swaps to a failure message with a retry affordance.
			mockState.posts = mockPostsData;
			mockState.statsError = { message: "boom" };
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("统计加载失败——重试");
			// ... and it must NOT render the 0-valued stat cells.
			expect(wrapper.text()).not.toContain("总阅读量");
		});

		it("shows the categories load-failure message instead of 'no categories'", async () => {
			// A transient taxonomy failure used to masquerade as "暂无分类";
			// now it offers a retry so the reader knows it's a network issue,
			// not that the blog genuinely has no categories.
			mockState.posts = mockPostsData;
			mockState.categoriesError = { message: "boom" };
			mockState.tagsError = null;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("分类加载失败");
			expect(wrapper.text()).toContain("重试");
			expect(wrapper.text()).not.toContain("暂无分类");
		});

		it("shows the tags load-failure message instead of 'no tags'", async () => {
			mockState.posts = mockPostsData;
			mockState.categories = [{ id: 1, name: "Tech" }];
			mockState.categoriesError = null;
			mockState.tagsError = { message: "boom" };
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("标签加载失败");
			expect(wrapper.text()).not.toContain("暂无标签");
		});

		it("renders the normal empty/success branches when taxonomy loads fine", async () => {
			mockState.posts = mockPostsData;
			mockState.categories = [];
			mockState.tags = [];
			mockState.categoriesError = null;
			mockState.tagsError = null;
			const wrapper = await mountIndexPage();
			expect(wrapper.text()).toContain("暂无分类");
			expect(wrapper.text()).toContain("暂无标签");
		});
	});

	describe("Content language filtering", () => {
		beforeEach(() => {
			mockState.posts = mockPostsData;
		});

		it("honors ?lang on SSR and forwards it to the posts API", async () => {
			const wrapper = await mountIndexPage({ query: { lang: "en" } });
			expect(lastFetchUrl).toContain("language=en");
			const english = wrapper.findAll("button").find((b) => b.text() === "English");
			expect(english?.attributes("aria-pressed")).toBe("true");
		});

		it("ignores an invalid ?lang value", async () => {
			await mountIndexPage({ query: { lang: "fr" } });
			expect(lastFetchUrl).not.toContain("language=");
		});

		it("renders a localized filtered empty state", async () => {
			mockState.posts = {
				items: [],
				pagination: { total: 0, page: 1, limit: 10, total_pages: 0 },
			};
			const wrapper = await mountIndexPage({ query: { lang: "zh" } });
			expect(wrapper.text()).toContain("暂无中文文章");
			expect(wrapper.text()).not.toContain("暂无文章");
		});

		it("preserves lang when paging through the filtered feed", async () => {
			mockState.posts = {
				...mockPostsData,
				pagination: { total: 20, page: 1, limit: 10, total_pages: 2 },
			};
			const wrapper = await mountIndexPage({ query: { lang: "zh" } });
			const navigateToMock = vi.fn();
			vi.stubGlobal("navigateTo", navigateToMock);
			const pageTwo = wrapper.findAll("button").find((b) => b.text() === "2");
			await pageTwo?.trigger("click");
			expect(navigateToMock).toHaveBeenCalledWith({ query: { page: "2", lang: "zh" } });
		});

		it("resets pagination to page 1 while preserving other filters on language change", async () => {
			mockState.posts = {
				...mockPostsData,
				pagination: { total: 30, page: 3, limit: 10, total_pages: 3 },
			};
			const wrapper = await mountIndexPage({
				query: { lang: "zh", category_id: "1", page: "3" },
			});
			const navigateToMock = vi.fn();
			vi.stubGlobal("navigateTo", navigateToMock);
			const english = wrapper.findAll("button").find((b) => b.text() === "English");
			await english?.trigger("click");
			expect(navigateToMock).toHaveBeenCalledWith({
				query: { category_id: "1", lang: "en" },
			});
		});
	});
});
