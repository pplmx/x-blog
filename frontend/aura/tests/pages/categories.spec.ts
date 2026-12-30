/**
 * Categories page tests
 * Tests rendering states: loading, all categories view, category posts view,
 * post metadata, pagination, and back link.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute, navigateTo)
 * and stubs NuxtLink and Icon components.
 *
 * The categories page uses `await useCategories(...)` and `await useApi(...)`
 * in <script setup>, making the setup async. We wrap in a <Suspense> boundary.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { computed, reactive, ref } from "vue";

// Mock data
const mockCategories = [
	{ id: 1, name: "Tech" },
	{ id: 2, name: "Design" },
	{ id: 3, name: "Life" },
];

const mockCategoryPosts = {
	items: [
		{
			id: 1,
			title: "Categorized Post One",
			slug: "categorized-post-one",
			excerpt: "First categorized post excerpt.",
			published: true,
			created_at: "2024-01-20T10:00:00Z",
			views: 100,
			cover_image: null,
			category: { id: 1, name: "Tech" },
			tags: [],
		},
	],
	pagination: {
		total: 1,
		page: 1,
		limit: 10,
		total_pages: 1,
	},
};

const mockEmptyPosts = {
	items: [],
	pagination: {
		total: 0,
		page: 1,
		limit: 10,
		total_pages: 1,
	},
};

// Reader-level category follow state, served to the page's
// fetchReaderCategoryFollows() via the stubbed global useFetch.
const catFollowsState = {
	items: [] as Array<{ id: number; name: string; notify: boolean }>,
	total: 0,
};

// New-post push follow on this category: mock the push
// composable so tests can drive status/newPostPrefs like any other state.
const pushStatus = ref("unsupported");
const newPostPrefs = ref({ want: false, categoryId: null as number | null });
const mockInitPush = vi.fn();
const mockPushSubscribe = vi.fn();
const mockPushUnsubscribe = vi.fn().mockResolvedValue(undefined);
const mockSetNewPostPrefs = vi.fn();

vi.mock("~~/composables/usePushSubscription", () => ({
	usePushSubscription: () => ({
		status: pushStatus,
		init: mockInitPush,
		subscribe: mockPushSubscribe,
		unsubscribe: mockPushUnsubscribe,
		setNewPostPrefs: mockSetNewPostPrefs,
		newPostPrefs,
	}),
}));

// Captured by the useFetch mock for the /api/posts URL — assert the
// enabled-gate (no posts fetch on the all-categories view; fire once a category
// is picked) and the language query.
let lastPostsEnabled: unknown;
let lastPostsUrl = "";
let lastCategoriesUrl = "";

async function mountCategoriesPage({
	categories = mockCategories,
	posts = mockCategoryPosts,
	pending = false,
	categoriesPending = false,
	postsError = null,
	customFetch = undefined,
	routeQuery = {},
}: {
	categories?: typeof mockCategories | null;
	posts?: typeof mockCategoryPosts | null;
	pending?: boolean;
	categoriesPending?: boolean;
	postsError?: unknown;
	customFetch?: unknown;
	routeQuery?: Record<string, string>;
} = {}) {
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: {
			apiUrl: "http://localhost:18888",
		},
	}));

	vi.stubGlobal("useRoute", () => reactive({ query: routeQuery }));

	vi.stubGlobal("navigateTo", vi.fn());

	vi.stubGlobal("useHead", vi.fn());

	// The categories page uses computed without importing it (Nuxt auto-imports it)
	vi.stubGlobal("computed", computed);

	// Mock useFetch (used by useApi/useCategories internally)
	// The reader's category-follow load runs through the imperative $fetch seam
	// (getReaderCategoryFollows pattern) — not useFetch.
	vi.stubGlobal(
		"$fetch",
		customFetch ??
			vi.fn((url: unknown, opts: { method?: string } = {}) => {
				if (
					String(url).includes("/me/category-follows") &&
					!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
				) {
					// snapshot the shared state so tests can mutate it between mounts
					return Promise.resolve({
						items: [...catFollowsState.items],
						total: catFollowsState.items.length,
					});
				}
				return Promise.resolve({});
			}),
	);

	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string) | { value: string }, opts: { enabled?: unknown } = {}) => {
			const urlStr =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			if (urlStr.includes("/api/categories") && !urlStr.includes("/posts")) {
				lastCategoriesUrl = urlStr;
				return {
					data: ref(categories),
					pending: ref(categoriesPending),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (urlStr.includes("/api/posts")) {
				lastPostsUrl = urlStr;
				// enabled arrives as a Vue computed ref (the page passes
				// { enabled: hasCategory }) — resolve it to its boolean value.
				lastPostsEnabled = Boolean(
					(opts.enabled as { value?: unknown } | undefined)?.value ?? opts.enabled,
				);
				return {
					data: ref(posts),
					pending: ref(pending),
					error: ref(postsError),
					refresh: vi.fn(),
				};
			}
			return {
				data: ref(null),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			};
		}),
	);

	const { default: CategoriesPage } = await import("../../app/pages/categories.vue");

	const SuspenseWrapper: any = {
		components: { CategoriesPage },
		template:
			"<Suspense>" +
			"<template #default><CategoriesPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	const wrapper = mount(SuspenseWrapper, {
		global: {
			stubs: {
				NuxtLink: {
					template: '<a :href="to"><slot/></a>',
					props: ["to"],
				},
				Icon: {
					template: '<svg class="iconstub" :data-icon="icon"></svg>',
					props: ["icon"],
				},
			},
		},
	});

	await flushPromises();
	return wrapper;
}

describe("Categories Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		lastPostsEnabled = undefined;
		lastPostsUrl = "";
		pushStatus.value = "unsupported";
		newPostPrefs.value = { want: false, categoryId: null };
		window.localStorage.removeItem("reader_token");
	});

	describe("Posts fetch gating ", () => {
		it("does not enable the /api/posts fetch on the all-categories view", async () => {
			await mountCategoriesPage({ routeQuery: {} });
			expect(lastPostsEnabled).toBe(false);
		});

		it("enables the /api/posts fetch once a category is selected", async () => {
			await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(lastPostsEnabled).toBe(true);
		});

		it("treats a non-positive category id as no selection", async () => {
			// /categories?category_id=-1 would reach the API's ge=1 validation
			// and 422 into a retry that can never succeed.
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "-1" } });
			expect(lastPostsEnabled).toBe(false);
			expect(wrapper.text()).toContain("全部分类");
			expect(wrapper.text()).not.toContain("返回所有分类");
		});
	});

	describe("All categories view (no category_id)", () => {
		it("renders the all categories header", async () => {
			const wrapper = await mountCategoriesPage();
			expect(wrapper.text()).toContain("全部分类");
		});

		it("renders the category count", async () => {
			const wrapper = await mountCategoriesPage();
			expect(wrapper.text()).toContain("共 3 个分类");
		});

		it("renders all categories as links", async () => {
			const wrapper = await mountCategoriesPage();
			expect(wrapper.text()).toContain("Tech");
			expect(wrapper.text()).toContain("Design");
			expect(wrapper.text()).toContain("Life");
		});

		it("orders categories by post count, most used first", async () => {
			const categoriesWithCounts = [
				{ id: 1, name: "Quiet", post_count: 1 },
				{ id: 2, name: "Busiest", post_count: 12 },
				{ id: 3, name: "Middle", post_count: 4 },
			];
			const wrapper = await mountCategoriesPage({ categories: categoriesWithCounts });
			const cards = wrapper.findAll("a");
			const positions = ["Busiest", "Middle", "Quiet"].map((name) =>
				cards.findIndex((card) => card.text().startsWith(name)),
			);
			expect(positions).toEqual([0, 1, 2]);
		});

		it("narrows the category cloud via the filter box ", async () => {
			const wrapper = await mountCategoriesPage();
			const input = wrapper.find('input[type="search"]');
			expect(input.exists()).toBe(true);

			await input.setValue("tech");
			await flushPromises();
			expect(wrapper.text()).toContain("Tech");
			expect(wrapper.text()).not.toContain("Design");
			expect(wrapper.text()).not.toContain("Life");
		});

		it("shows all categories again when the filter is cleared ", async () => {
			const wrapper = await mountCategoriesPage();
			const input = wrapper.find('input[type="search"]');
			await input.setValue("design");
			await flushPromises();
			expect(wrapper.text()).not.toContain("Tech");

			await input.setValue("");
			await flushPromises();
			expect(wrapper.text()).toContain("Tech");
			expect(wrapper.text()).toContain("Life");
		});

		it("shows a no-results message when the filter matches nothing ", async () => {
			// A non-matching filter must say "no categories match your filter",
			// not the genuinely-empty "暂无分类" (which implies no categories exist).
			const wrapper = await mountCategoriesPage();
			const input = wrapper.find('input[type="search"]');
			await input.setValue("zzz-no-such-category");
			await flushPromises();
			expect(wrapper.text()).toContain("没有分类匹配你的过滤条件");
			expect(wrapper.text()).not.toContain("暂无分类");
		});
	});

	describe("Loading state", () => {
		it("renders the cloud skeleton when the category cloud is pending", async () => {
			const wrapper = await mountCategoriesPage({ categoriesPending: true });
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
		});

		it("keeps the all-categories view mounted when only posts are pending", async () => {
			// Posts pending must NOT unmount the cloud into a whole-page
			// skeleton — on the all-categories view the posts fetch is disabled
			// and a /posts refetch no longer gates this branch (search.vue
			// gating).
			const wrapper = await mountCategoriesPage({ pending: true });
			expect(wrapper.text()).toContain("Life");
			expect(wrapper.findAll(".animate-pulse").length).toBe(0);
		});

		it("renders a posts-region skeleton while keeping the category-view chrome mounted", async () => {
			// The category view keeps its header/back-link/follow controls
			// mounted during a category→category refetch; only the posts region
			// shows a skeleton.
			const wrapper = await mountCategoriesPage({
				pending: true,
				routeQuery: { category_id: "1" },
			});
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
			expect(wrapper.find('a[href="/categories"]').exists()).toBe(true);
		});
	});

	describe("Empty categories state", () => {
		it("renders empty state when no categories", async () => {
			const wrapper = await mountCategoriesPage({ categories: [] });
			expect(wrapper.text()).toContain("暂无分类");
		});
	});

	describe("Category posts view (category_id selected)", () => {
		it("renders back to all categories link", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const backLink = wrapper.find('a[href="/categories"]');
			expect(backLink.exists()).toBe(true);
			expect(backLink.text()).toContain("返回");
		});

		it("names the selected category in the heading", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.find("h1").text()).toContain("Tech");
			expect(wrapper.text()).toContain("1 篇文章");
		});

		it("renders post titles", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("Categorized Post One");
		});

		it("renders post excerpts", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("First categorized post excerpt.");
		});

		it("renders post category names", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("Tech");
		});

		it("renders post view counts", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("100 次阅读");
		});

		it("renders post links with correct hrefs", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const links = wrapper.findAll('a[href^="/posts/"]');
			expect(links.length).toBeGreaterThanOrEqual(1);
		});
	});

	describe("Scoped RSS feed ", () => {
		function alternateLinksFromHead(): Array<{ rel: string; href?: string; type?: string }> {
			const useHeadMock = (
				globalThis as unknown as { useHead: { mock: { calls: Array<[unknown]> } } }
			).useHead;
			return useHeadMock.mock.calls
				.map(([arg]) => arg)
				.filter((arg): arg is () => { link?: unknown[] } => typeof arg === "function")
				.map((getter) => getter())
				.flatMap((h) => (h?.link ?? []) as Array<{ rel: string; href?: string; type?: string }>);
		}

		it("renders a subscribe link pointing at the category-scoped feed", async () => {
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const link = wrapper.find('a[href="/rss/category/Tech.xml"]');
			expect(link.exists()).toBe(true);
			expect(link.text()).toContain("RSS 订阅");
		});

		it("emits an alternate autodiscovery link for the selected category", async () => {
			await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const links = alternateLinksFromHead();
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/category/Tech.xml" &&
						l.type === "application/rss+xml",
				),
			).toBe(true);
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/category/Tech.json" &&
						l.type === "application/feed+json",
				),
			).toBe(true);
		});

		it("emits no autodiscovery link on the all-categories view", async () => {
			await mountCategoriesPage();
			const links = alternateLinksFromHead();
			expect(links.some((l) => l.rel === "alternate")).toBe(false);
		});

		it("keeps the active language filter on the category subscribe link", async () => {
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1", lang: "en" },
			});
			expect(wrapper.find('a[href="/rss/category/Tech.xml?lang=en"]').exists()).toBe(true);
			const links = alternateLinksFromHead();
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/category/Tech.xml?lang=en" &&
						l.type === "application/rss+xml",
				),
			).toBe(true);
		});
	});

	describe("Empty category posts", () => {
		it("renders empty state when category has no posts", async () => {
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1" },
				posts: mockEmptyPosts,
			});
			expect(wrapper.text()).toContain("暂无文章");
		});
	});

	describe("Pagination navigation", () => {
		it("calls navigateTo with correct query when clicking a pagination button", async () => {
			const navigateToMock = vi.fn();

			const mockMultiPagePosts = {
				items: [
					{
						id: 1,
						title: "Categorized Post One",
						slug: "categorized-post-one",
						excerpt: "First categorized post excerpt.",
						published: true,
						created_at: "2024-01-20T10:00:00Z",
						views: 100,
						cover_image: null,
						category: { id: 1, name: "Tech" },
						tags: [],
					},
				],
				pagination: {
					total: 2,
					page: 1,
					limit: 10,
					total_pages: 2,
				},
			};

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => reactive({ query: { category_id: "1" } }));

			vi.stubGlobal("useHead", vi.fn());

			// Page navigation now runs through goToPage (script scope) after the
			// shared paginate-and-scroll refactor, so stub the auto-import the way
			// search.spec does — VTU's template-only `mocks:` no longer applies.
			vi.stubGlobal("navigateTo", navigateToMock);

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string | (() => string) | { value: string }) => {
					const urlStr =
						typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
					if (urlStr.includes("/api/categories") && !urlStr.includes("/posts")) {
						return {
							data: ref(mockCategories),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					if (urlStr.includes("/api/posts")) {
						return {
							data: ref(mockMultiPagePosts),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return {
						data: ref(null),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);

			const { default: CategoriesPage } = await import("@/pages/categories.vue");

			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
							props: ["to"],
						},
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
					},
				},
			});

			await flushPromises();

			// Find the page 2 button and click it
			const pageButtons = wrapper.findAll("button").filter((b) => /\d/.test(b.text()));
			expect(pageButtons.length).toBeGreaterThan(1);

			await pageButtons[1].trigger("click");

			// Verify navigateTo was called with category_id and page 2
			expect(navigateToMock).toHaveBeenCalledWith({
				query: { category_id: "1", page: 2 },
			});
		});
	});

	describe("Reader-level category follow ", () => {
		it("shows the follow + notify state for a signed-in follower of the active category", async () => {
			window.localStorage.setItem("reader_token", "token");
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;

			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("已关注分类");
			expect(wrapper.text()).toContain("通知已开");

			window.localStorage.removeItem("reader_token");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("hides the reader-level follow control after sign-out on the same page", async () => {
			window.localStorage.setItem("reader_token", "token");
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("已关注分类");

			const { useReaderAuth } = await import("~~/composables/useReaderAuth");
			useReaderAuth().logout();
			await flushPromises();

			expect(wrapper.text()).not.toContain("已关注分类");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("hides the reader-level follow control for guests", async () => {
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;

			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).not.toContain("关注分类");

			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("reloads follow state on SPA navigation to a different category", async () => {
			// SPA navigation between categories is a query-only change that reuses
			// the component instance — onMounted does not re-fire, so the follow
			// buttons must reload via the categoryId watcher instead of showing the
			// previous category's state (deep-dive finding, same fix as on
			// tags.vue).
			window.localStorage.setItem("reader_token", "token");
			// Category 1 is followed; category 2 is not.
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;

			const route = reactive({ query: { category_id: "1" } });
			vi.stubGlobal("useRoute", () => route);

			vi.stubGlobal(
				"$fetch",
				vi.fn((url: unknown, opts: { method?: string } = {}) => {
					if (
						String(url).includes("/me/category-follows") &&
						!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
					) {
						return Promise.resolve({
							items: [...catFollowsState.items],
							total: catFollowsState.items.length,
						});
					}
					return Promise.resolve({});
				}),
			);

			const { default: CategoriesPage } = await import("../../app/pages/categories.vue");
			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
							props: ["to"],
						},
						Icon: { template: '<svg class="iconstub" />' },
					},
				},
			});
			await flushPromises();
			// Followed category 1 → the following state is shown.
			expect(wrapper.text()).toContain("已关注分类");

			// SPA-navigate to category 2 (not followed): the watcher must reload
			// and flip the button back to "not following".
			route.query = { category_id: "2" };
			await flushPromises();
			expect(wrapper.text()).toContain("关注分类");
			expect(wrapper.text()).not.toContain("已关注分类");

			window.localStorage.removeItem("reader_token");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("surfaces a follow failure instead of a silent no-op (deep-dive finding)", async () => {
			window.localStorage.setItem("reader_token", "token");
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;

			// Unfollow (DELETE) fails — the toggle must say so.
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: unknown, opts: { method?: string } = {}) => {
					if (String(url).includes("/me/categories/") && opts.method === "DELETE") {
						return Promise.reject(new Error("offline"));
					}
					if (
						String(url).includes("/me/category-follows") &&
						!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
					) {
						return Promise.resolve({
							items: [...catFollowsState.items],
							total: catFollowsState.items.length,
						});
					}
					return Promise.resolve({});
				}),
			);

			vi.stubGlobal("useRoute", () => reactive({ query: { category_id: "1" } }));

			const { default: CategoriesPage } = await import("../../app/pages/categories.vue");
			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: { template: '<svg class="iconstub" />' },
					},
				},
			});
			await flushPromises();
			// Following state shown; click the follow/unfollow button (its label is
			// the localized "Following category" text) → the DELETE fails.
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("已关注分类"));
			expect(followBtn).toBeDefined();
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("关注操作失败，请检查网络后重试。");

			window.localStorage.removeItem("reader_token");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("drops a stale follow-state response so it can't clobber a newer toggle ", async () => {
			window.localStorage.setItem("reader_token", "token");
			// The initial follow-state GET stays in flight (slow).
			let resolveStale!: (v: unknown) => void;
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: unknown, opts: { method?: string } = {}) => {
					if (
						String(url).includes("/me/category-follows") &&
						!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
					) {
						return new Promise((res) => {
							resolveStale = res;
						});
					}
					return Promise.resolve({});
				}),
			);

			const { default: CategoriesPage } = await import("../../app/pages/categories.vue");
			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: { template: '<svg class="iconstub" />' },
					},
				},
			});
			await flushPromises();

			// The reader follows while the stale GET is still in flight — the PUT
			// commits and flips the button to following.
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("关注分类"));
			expect(followBtn).toBeDefined();
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注分类");

			// The OLD GET (a pre-follow snapshot saying "not following") resolves
			// late — the seq guard must drop it, not flip the button back. The
			// unfollow button must NOT revert to the "Following category" prompt.
			resolveStale({ items: [], total: 0 });
			await flushPromises();
			const followingBtn = wrapper.findAll("button").find((b) => b.text().includes("已关注分类"));
			expect(followingBtn).toBeDefined();
			// The exact "关注分类" prompt (excluding the "已关注分类" following label).
			const promptBtn = wrapper
				.findAll("button")
				.find((b) => b.text().includes("关注分类") && !b.text().includes("已关注分类"));
			expect(promptBtn).toBeUndefined();

			window.localStorage.removeItem("reader_token");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("dead session: drops the broken token, hides the button, and offers sign-in (survey finding)", async () => {
			window.localStorage.setItem("reader_token", "expired-jwt");
			const staleCause = new Error("401");
			(staleCause as { response?: unknown }).response = {
				status: 401,
				_data: { detail: "Not authenticated" },
			};
			vi.stubGlobal("useRoute", () => reactive({ query: { category_id: "1" } }));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string | (() => string) | { value: string }) => {
					const urlStr =
						typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
					if (urlStr.includes("/api/categories") && !urlStr.includes("/posts")) {
						return {
							data: ref(mockCategories),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					if (urlStr.includes("/api/posts")) {
						return {
							data: ref(mockCategoryPosts),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return { data: ref(null), pending: ref(false), error: ref(null), refresh: vi.fn() };
				}),
			);
			// The follow-state GET is auth-scoped: an expired token 401s.
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: unknown, opts: { method?: string } = {}) =>
					String(url).includes("/me/category-follows") &&
					!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
						? Promise.reject(staleCause)
						: Promise.resolve({}),
				),
			);

			const { default: CategoriesPage } = await import("../../app/pages/categories.vue");
			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: { template: '<svg class="iconstub" />' },
					},
				},
			});
			await flushPromises();

			// The dead token is dropped → the signed-in gate (localStorage
			// presence) flips to signed-out, so the broken follow button no
			// longer renders instead of failing forever...
			expect(window.localStorage.getItem("reader_token")).toBeNull();
			expect(wrapper.text()).not.toContain("关注分类");
			// ...and the sign-in prompt offers the way back in.
			expect(wrapper.text()).toContain("登录已过期，请重新登录后继续。");
			expect(wrapper.find('a[href="/login"]').exists()).toBe(true);

			window.localStorage.removeItem("reader_token");
		});
	});

	describe("out-of-range page clamp ", () => {
		it("clamps a stale page=999 deep link back to the last real page once pagination arrives", async () => {
			const navMock = vi.fn();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useRoute", () => reactive({ query: { category_id: "1", page: "999" } }));
			vi.stubGlobal("navigateTo", navMock);
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("computed", computed);
			// Posts load AFTER mount (a watch, which is non-immediate, only fires
			// on a change — mirror the async arrival instead of seeding data at
			// setup, which would be the watcher's baseline).
			const postsData = ref<null | { items: unknown[]; pagination: Record<string, number> }>(null);
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string | (() => string) | { value: string }) => {
					const urlStr =
						typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
					if (urlStr.includes("/api/categories") && !urlStr.includes("/posts")) {
						return {
							data: ref(mockCategories),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					if (urlStr.includes("/api/posts")) {
						return {
							data: postsData,
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return { data: ref(null), pending: ref(false), error: ref(null), refresh: vi.fn() };
				}),
			);
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: unknown, opts: { method?: string } = {}) => {
					if (
						String(url).includes("/me/category-follows") &&
						!["PUT", "PATCH", "DELETE"].includes(opts.method ?? "")
					) {
						return Promise.resolve({ items: [], total: 0 });
					}
					return Promise.resolve({});
				}),
			);

			const { default: CategoriesPage } = await import("../../app/pages/categories.vue");
			const SuspenseWrapper: any = {
				components: { CategoriesPage },
				template:
					"<Suspense>" +
					"<template #default><CategoriesPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: { stubs: { Icon: { template: "<svg />" } } },
			});
			await flushPromises();
			expect(wrapper.exists()).toBe(true);
			expect(navMock).not.toHaveBeenCalled();

			// The response lands with total_pages=1 while the URL asks for 999 →
			// the clamp rewrites the URL (replace) to the last real page.
			postsData.value = {
				items: [],
				pagination: { total: 0, page: 1, limit: 10, total_pages: 1 },
			};
			await flushPromises();
			expect(navMock).toHaveBeenCalledWith(
				{ query: { category_id: "1", page: "1" } },
				{ replace: true },
			);
		});
	});

	describe("Category posts failure", () => {
		it("surfaces a load-failed message with retry instead of an empty state", async () => {
			const wrapper = await mountCategoriesPage({
				postsError: { message: "boom" },
				routeQuery: { category_id: "1" },
			});
			expect(wrapper.text()).toContain("加载失败");
			expect(wrapper.text()).not.toContain("暂无文章");
			const retry = wrapper.findAll("button").find((b) => b.text() === "重试");
			expect(retry).toBeDefined();
			// Retry re-runs the refreshes (the error state's recovery action).
			await retry?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("加载失败");
		});
	});

	describe("Post card edge cases", () => {
		it("handles a post without an excerpt or category", async () => {
			const bare = {
				items: [
					{
						...mockCategoryPosts.items[0],
						excerpt: "",
						category: null,
					},
				],
				pagination: mockCategoryPosts.pagination,
			};
			const wrapper = await mountCategoriesPage({
				posts: bare as unknown as typeof mockCategoryPosts,
				routeQuery: { category_id: "1" },
			});
			expect(wrapper.text()).toContain("Categorized Post One");
			expect(wrapper.find("p.line-clamp-2").exists()).toBe(false);
		});

		it("renders an empty date for a post with an unparseable timestamp", async () => {
			const badDate = {
				items: [
					{
						...mockCategoryPosts.items[0],
						created_at: "not-a-date",
					},
				],
				pagination: mockCategoryPosts.pagination,
			};
			const wrapper = await mountCategoriesPage({
				posts: badDate as unknown as typeof mockCategoryPosts,
				routeQuery: { category_id: "1" },
			});
			expect(wrapper.text()).toContain("Categorized Post One");
			expect(wrapper.text()).toContain("100 次阅读");
		});
	});

	describe("Windowed pagination ellipsis", () => {
		it("renders ellipsis tokens and disables the active page on a 20-page result set", async () => {
			const manyPages = {
				items: [mockCategoryPosts.items[0]],
				pagination: {
					total: 200,
					page: 1,
					limit: 10,
					total_pages: 20,
				},
			};
			const wrapper = await mountCategoriesPage({
				posts: manyPages as unknown as typeof mockCategoryPosts,
				routeQuery: { category_id: "1" },
			});
			const pageBtns = wrapper.findAll("button").filter((b) => /\d|…/.test(b.text()));
			expect(pageBtns.length).toBe(9);
			const current = pageBtns.find((b) => b.text() === "1");
			expect(current?.attributes("disabled")).toBeDefined();
			expect(current?.attributes("aria-current")).toBe("page");
			const ellipsis = pageBtns.find((b) => b.text() === "…");
			expect(ellipsis?.attributes("disabled")).toBeDefined();
		});
	});

	describe("Reader-level category notify + failures", () => {
		function customFetch(handlers: {
			put?: () => Promise<unknown>;
			patch?: () => Promise<unknown>;
			followsGet?: () => Promise<unknown>;
			del?: () => Promise<unknown>;
		}) {
			return vi.fn((url: string, opts: { method?: string } = {}) => {
				const u = String(url);
				const method = opts.method ?? "GET";
				if (u.includes("/me/category-follows") && method === "GET") {
					return handlers.followsGet?.() ?? Promise.resolve({ items: [], total: 0 });
				}
				if (u.includes("/me/categories/") && method === "PUT") {
					return handlers.put?.() ?? Promise.resolve({});
				}
				if (u.includes("/me/categories/") && method === "PATCH") {
					return handlers.patch?.() ?? Promise.resolve({});
				}
				if (u.includes("/me/categories/") && method === "DELETE") {
					return handlers.del?.() ?? Promise.resolve({});
				}
				return Promise.resolve({});
			});
		}

		it("toggles the notify bell off after following ", async () => {
			window.localStorage.setItem("reader_token", "token");
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1" },
				customFetch: customFetch({
					put: () =>
						Promise.resolve({
							category_id: 1,
							category_name: "Tech",
							following: true,
							notify: true,
						}),
					patch: () =>
						Promise.resolve({
							category_id: 1,
							category_name: "Tech",
							following: true,
							notify: false,
						}),
				}),
			});
			const followBtn = wrapper.findAll("button").find((b) => b.text() === "关注分类");
			expect(followBtn).toBeDefined();
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注分类");
			expect(wrapper.text()).toContain("通知已开");

			const notifyBtn = wrapper.findAll("button").find((b) => b.text() === "通知已开");
			expect(notifyBtn).toBeDefined();
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("通知已关");

			window.localStorage.removeItem("reader_token");
		});

		it("surfaces a follow failure on the follow tap (not a silent no-op)", async () => {
			window.localStorage.setItem("reader_token", "token");
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1" },
				customFetch: customFetch({
					put: () => Promise.reject(new Error("offline")),
				}),
			});
			const followBtn = wrapper.findAll("button").find((b) => b.text() === "关注分类");
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("关注操作失败，请检查网络后重试。");

			window.localStorage.removeItem("reader_token");
		});

		it("unfollows an already-followed category (DELETE succeeds) and flips the button back", async () => {
			window.localStorage.setItem("reader_token", "token");
			catFollowsState.items = [{ id: 1, name: "Tech", notify: true }];
			catFollowsState.total = 1;
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1" },
				customFetch: customFetch({
					followsGet: () =>
						Promise.resolve({
							items: [...catFollowsState.items],
							total: catFollowsState.items.length,
						}),
					del: () => Promise.resolve(null),
				}),
			});
			expect(wrapper.text()).toContain("已关注分类");
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("已关注分类"));
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("关注分类");
			expect(wrapper.text()).not.toContain("已关注分类");

			window.localStorage.removeItem("reader_token");
			catFollowsState.items = [];
			catFollowsState.total = 0;
		});

		it("surfaces a notify-toggle failure (not a silent no-op)", async () => {
			window.localStorage.setItem("reader_token", "token");
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1" },
				customFetch: customFetch({
					put: () =>
						Promise.resolve({
							category_id: 1,
							category_name: "Tech",
							following: true,
							notify: true,
						}),
					patch: () => Promise.reject(new Error("offline")),
				}),
			});
			const followBtn = wrapper.findAll("button").find((b) => b.text() === "关注分类");
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("通知已开");

			const notifyBtn = wrapper.findAll("button").find((b) => b.text() === "通知已开");
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("关注操作失败，请检查网络后重试。");

			window.localStorage.removeItem("reader_token");
		});
	});

	describe("Content language filter", () => {
		it("passes ?lang to the posts API and marks the option active", async () => {
			const wrapper = await mountCategoriesPage({
				routeQuery: { category_id: "1", lang: "en" },
			});
			expect(lastPostsUrl).toContain("language=en");
			expect(lastCategoriesUrl).toContain("language=en");
			const english = wrapper.findAll("button").find((b) => b.text() === "English");
			expect(english?.attributes("aria-pressed")).toBe("true");
		});

		it("renders a localized filtered empty state", async () => {
			const wrapper = await mountCategoriesPage({
				posts: mockEmptyPosts,
				routeQuery: { category_id: "1", lang: "zh" },
			});
			expect(wrapper.text()).toContain("暂无中文文章");
		});
	});

	describe("New-post push follow ", () => {
		it("hides the push follow button before push is configured", async () => {
			pushStatus.value = "unsupported";
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).not.toContain("关注新文章");
		});

		it("subscribes when the reader taps follow on an unsubscribed browser", async () => {
			pushStatus.value = "idle";
			mockPushSubscribe.mockResolvedValue(undefined);
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const pushBtn = wrapper.findAll("button").find((b) => b.text().includes("关注新文章"));
			expect(pushBtn).toBeDefined();
			await pushBtn?.trigger("click");
			await flushPromises();
			expect(mockPushSubscribe).toHaveBeenCalledWith({ want: true, categoryId: 1 });
		});

		it("upserts the follow without re-asking when the browser is already subscribed", async () => {
			pushStatus.value = "subscribed";
			newPostPrefs.value = { want: false, categoryId: null };
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const pushBtn = wrapper.findAll("button").find((b) => b.text().includes("关注新文章"));
			await pushBtn?.trigger("click");
			await flushPromises();
			expect(mockSetNewPostPrefs).toHaveBeenCalledWith({ want: true, categoryId: 1 });
		});

		it("turns the push follow back off when already following this category", async () => {
			pushStatus.value = "idle";
			newPostPrefs.value = { want: true, categoryId: 1 };
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			expect(wrapper.text()).toContain("已关注新文章");
			const pushBtn = wrapper.findAll("button").find((b) => b.text().includes("已关注新文章"));
			await pushBtn?.trigger("click");
			await flushPromises();
			expect(mockSetNewPostPrefs).toHaveBeenCalledWith({ want: false, categoryId: null });
		});

		it("disables the push button and shows busy feedback while subscribing", async () => {
			pushStatus.value = "subscribing";
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const pushBtn = wrapper.findAll("button").find((b) => b.text().includes("关注新文章"));
			expect(pushBtn?.attributes("disabled")).toBeDefined();
		});

		it("surfaces a push subscribe failure instead of a silent no-op", async () => {
			pushStatus.value = "idle";
			mockPushSubscribe.mockRejectedValue(new Error("denied"));
			const wrapper = await mountCategoriesPage({ routeQuery: { category_id: "1" } });
			const pushBtn = wrapper.findAll("button").find((b) => b.text().includes("关注新文章"));
			await pushBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("关注操作失败，请检查网络后重试。");
		});
	});
});
