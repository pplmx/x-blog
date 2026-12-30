/**
 * Tags page tests
 * Tests rendering states: loading, all tags view, tag posts view,
 * post metadata, pagination, and back link.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute, navigateTo)
 * and stubs NuxtLink and Icon components.
 *
 * The tags page uses `await useTags(...)` and `await usePosts(...)` in
 * <script setup>, making the setup async. We wrap in a <Suspense> boundary.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { computed, reactive, ref } from "vue";

// Mock data
const mockTags = [
	{ id: 1, name: "React" },
	{ id: 2, name: "TypeScript" },
	{ id: 3, name: "Vue" },
];

const mockTagPosts = {
	items: [
		{
			id: 1,
			title: "Tagged Post One",
			slug: "tagged-post-one",
			excerpt: "First tagged post excerpt.",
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

// Captured by the useFetch mock for the /api/posts URL — assert the
// enabled-gate (no posts fetch on the all-tags view; fire once a tag is picked)
// and the language query.
let lastPostsEnabled: unknown;
let lastPostsUrl = "";
let lastTagsUrl = "";

const mockEmptyPosts = {
	items: [],
	pagination: {
		total: 0,
		page: 1,
		limit: 10,
		total_pages: 1,
	},
};

async function mountTagsPage({
	tags = mockTags,
	posts = mockTagPosts,
	pending = false,
	tagsPending = false,
	postsError = null,
	routeQuery = {},
}: {
	tags?: typeof mockTags | null;
	posts?: typeof mockTagPosts | null;
	pending?: boolean;
	tagsPending?: boolean;
	postsError?: unknown;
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

	// The tags page uses computed without importing it (Nuxt auto-imports it)
	vi.stubGlobal("computed", computed);

	// Mock useFetch (used by useApi/useTags/usePosts internally)
	// Return different data based on URL path. The URL may be a string or a
	// reactive getter (the tags page passes a computed URL so it refetches
	// when route query params change).
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string) | { value: string }, opts: { enabled?: unknown } = {}) => {
			const urlStr =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			if (urlStr.includes("/api/tags") && !urlStr.includes("/posts")) {
				lastTagsUrl = urlStr;
				return {
					data: ref(tags),
					pending: ref(tagsPending),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (urlStr.includes("/api/posts")) {
				lastPostsUrl = urlStr;
				// enabled arrives as a Vue computed ref (the page passes
				// { enabled: hasTag }) — resolve it to its boolean value.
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

	const { default: TagsPage } = await import("../../app/pages/tags.vue");

	// Template-based Suspense wrapper
	const SuspenseWrapper: any = {
		components: { TagsPage },
		template:
			"<Suspense>" +
			"<template #default><TagsPage /></template>" +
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

describe("Tags Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		lastPostsEnabled = undefined;
		lastPostsUrl = "";
	});

	describe("Posts fetch gating ", () => {
		it("does not enable the /api/posts fetch on the all-tags view", async () => {
			await mountTagsPage({ routeQuery: {} });
			expect(lastPostsEnabled).toBe(false);
		});

		it("enables the /api/posts fetch once a tag is selected", async () => {
			await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(lastPostsEnabled).toBe(true);
		});

		it("treats a non-positive tag id as no selection", async () => {
			// /tags?tag_id=-1 would reach the API's ge=1 validation and 422 into
			// a retry that can never succeed.
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "-1" } });
			expect(lastPostsEnabled).toBe(false);
			expect(wrapper.text()).toContain("所有标签");
			expect(wrapper.text()).not.toContain("返回所有标签");
		});
	});

	describe("All tags view (no tag_id)", () => {
		it("renders the all tags header", async () => {
			const wrapper = await mountTagsPage();
			expect(wrapper.text()).toContain("所有标签");
		});

		it("renders the tag count", async () => {
			const wrapper = await mountTagsPage();
			expect(wrapper.text()).toContain("共 3 个标签");
		});

		it("renders all tags as links", async () => {
			const wrapper = await mountTagsPage();
			expect(wrapper.text()).toContain("React");
			expect(wrapper.text()).toContain("TypeScript");
			expect(wrapper.text()).toContain("Vue");
		});

		it("renders tags with hash prefix", async () => {
			const wrapper = await mountTagsPage();
			expect(wrapper.text()).toContain("#React");
			expect(wrapper.text()).toContain("#TypeScript");
		});

		it("orders the cloud by post count, most used first", async () => {
			const tagsWithCounts = [
				{ id: 1, name: "Rare", post_count: 0 },
				{ id: 2, name: "Busy", post_count: 12 },
				{ id: 3, name: "Mid", post_count: 3 },
			];
			const wrapper = await mountTagsPage({ tags: tagsWithCounts });
			const pills = wrapper.findAll("a").filter((link) => link.text().startsWith("#"));
			// The count badge sits in the same pill, so match pills by name and
			// assert their positions rather than parsing the concatenated text.
			const positions = ["Busy", "Mid", "Rare"].map((name) =>
				pills.findIndex((pill) => pill.text().includes(name)),
			);
			expect(positions).toEqual([0, 1, 2]);
		});

		it("names each tag pill with its post count", async () => {
			const wrapper = await mountTagsPage({
				tags: [
					{ id: 1, name: "Busy", post_count: 12 },
					{ id: 2, name: "Rare", post_count: 0 },
				],
			});
			const pills = wrapper.findAll("a").filter((link) => link.text().startsWith("#"));
			// "#Busy 12" reads as a bare number; the label says what it counts.
			expect(pills[0].attributes("aria-label")).toBe("Busy · 共 12 篇文章");
			expect(pills[1].attributes("aria-label")).toBe("Rare · 共 0 篇文章");
		});

		it("narrows the cloud via the filter box ", async () => {
			const wrapper = await mountTagsPage();
			// Filter input present on the all-tags view.
			const input = wrapper.find('input[type="search"]');
			expect(input.exists()).toBe(true);

			await input.setValue("react");
			await flushPromises();
			expect(wrapper.text()).toContain("#React");
			expect(wrapper.text()).not.toContain("#TypeScript");
			expect(wrapper.text()).not.toContain("#Vue");
		});

		it("shows all tags again when the filter is cleared ", async () => {
			const wrapper = await mountTagsPage();
			const input = wrapper.find('input[type="search"]');
			await input.setValue("typescript");
			await flushPromises();
			expect(wrapper.text()).not.toContain("#React");

			await input.setValue("");
			await flushPromises();
			expect(wrapper.text()).toContain("#React");
			expect(wrapper.text()).toContain("#Vue");
		});

		it("shows a no-results message when the filter matches nothing ", async () => {
			// A non-matching filter must say "no results for this filter", not the
			// genuinely-empty "暂无标签" (which implies the blog has no tags at all).
			const wrapper = await mountTagsPage();
			const input = wrapper.find('input[type="search"]');
			await input.setValue("zzz-no-such-tag");
			await flushPromises();
			expect(wrapper.text()).toContain("没有标签匹配你的过滤条件");
			expect(wrapper.text()).not.toContain("暂无标签");
		});
	});

	describe("Loading state", () => {
		it("renders the cloud skeleton when the tag cloud is pending", async () => {
			const wrapper = await mountTagsPage({ tagsPending: true });
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
		});

		it("keeps the all-tags view mounted when only posts are pending", async () => {
			// Posts pending must NOT unmount the cloud into a whole-page
			// skeleton — on the all-tags view the posts fetch is disabled and
			// a /posts refetch (e.g. a tag switch elsewhere) no longer gates
			// this branch (pattern, search.vue gating).
			const wrapper = await mountTagsPage({ pending: true });
			expect(wrapper.text()).toContain("所有标签");
			expect(wrapper.findAll(".animate-pulse").length).toBe(0);
		});

		it("renders a posts-region skeleton while keeping the tag-view chrome mounted", async () => {
			// The tag view keeps its header/back-link/follow controls mounted
			// during a tag→tag refetch; only the posts region shows a skeleton.
			const wrapper = await mountTagsPage({ pending: true, routeQuery: { tag_id: "1" } });
			expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
			expect(wrapper.text()).toContain("返回所有标签");
			expect(wrapper.find('a[href="/rss/feed.xml?tag_id=1"]').exists()).toBe(true);
		});
	});

	describe("Empty tags state", () => {
		it("renders empty state when no tags", async () => {
			const wrapper = await mountTagsPage({ tags: [] });
			expect(wrapper.text()).toContain("暂无标签");
		});
	});

	describe("Tag posts view (tag_id selected)", () => {
		it("renders back to all tags link", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const backLink = wrapper.find('a[href="/tags"]');
			expect(backLink.exists()).toBe(true);
			expect(backLink.text()).toContain("返回");
		});

		it("names the selected tag in the heading", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.find("h1").text()).toContain("#React");
			expect(wrapper.text()).toContain("共 1 篇文章");
		});

		it("renders post titles", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).toContain("Tagged Post One");
		});

		it("renders post excerpts", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).toContain("First tagged post excerpt.");
		});

		it("renders post category names", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).toContain("Tech");
		});

		it("renders post view counts", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).toContain("100 次阅读");
		});

		it("renders post links with correct hrefs", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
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

		it("renders a subscribe link pointing at the tag-scoped feed", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const link = wrapper.find('a[href="/rss/feed.xml?tag_id=1"]');
			expect(link.exists()).toBe(true);
			expect(link.text()).toContain("RSS 订阅");
		});

		it("emits an alternate autodiscovery link for the selected tag", async () => {
			await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const links = alternateLinksFromHead();
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/feed.xml?tag_id=1" &&
						l.type === "application/rss+xml",
				),
			).toBe(true);
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/feed.json?tag_id=1" &&
						l.type === "application/feed+json",
				),
			).toBe(true);
		});

		it("emits no autodiscovery link on the all-tags view", async () => {
			await mountTagsPage();
			const links = alternateLinksFromHead();
			expect(links.some((l) => l.rel === "alternate")).toBe(false);
		});

		it("keeps the active language filter on the tag subscribe link", async () => {
			const wrapper = await mountTagsPage({
				routeQuery: { tag_id: "1", lang: "en" },
			});
			expect(wrapper.find('a[href="/rss/feed.xml?tag_id=1&lang=en"]').exists()).toBe(true);
			const links = alternateLinksFromHead();
			expect(
				links.some(
					(l) =>
						l.rel === "alternate" &&
						l.href === "/rss/feed.xml?tag_id=1&lang=en" &&
						l.type === "application/rss+xml",
				),
			).toBe(true);
		});
	});

	describe("Empty tag posts", () => {
		it("renders empty state when tag has no posts", async () => {
			const wrapper = await mountTagsPage({
				routeQuery: { tag_id: "1" },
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
						title: "Tagged Post One",
						slug: "tagged-post-one",
						excerpt: "First tagged post excerpt.",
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

			vi.stubGlobal("useRoute", () => reactive({ query: { tag_id: "1" } }));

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
					if (urlStr.includes("/api/tags") && !urlStr.includes("/posts")) {
						return {
							data: ref(mockTags),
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

			const { default: TagsPage } = await import("@/pages/tags.vue");

			const SuspenseWrapper: any = {
				components: { TagsPage },
				template:
					"<Suspense>" +
					"<template #default><TagsPage /></template>" +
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

			// Verify navigateTo was called with tag_id and page 2
			expect(navigateToMock).toHaveBeenCalledWith({
				query: { tag_id: "1", page: 2 },
			});
		});
	});

	describe("Tag follow ", () => {
		afterEach(() => {
			window.localStorage.removeItem("reader_token");
			vi.unstubAllGlobals();
		});

		it("hides the follow button for signed-out readers", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).not.toContain("关注标签");
		});

		it("shows the follow button for a signed-in reader on a selected tag", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.text()).toContain("关注标签");
			expect(wrapper.text()).not.toContain("已关注");
		});

		it("no follow button on the all-tags view even when signed in", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			const wrapper = await mountTagsPage();
			expect(wrapper.text()).not.toContain("关注标签");
		});

		it("follows the tag with PUT and flips to the following state", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			const fetchMock = vi.fn((url: string, opts: { method?: string } = {}) =>
				Promise.resolve(
					url.includes("/tag-follows") && opts.method !== "PUT"
						? { items: [], total: 0 }
						: { tag_id: 1, tag_name: "React", following: true, notify: true },
				),
			);
			vi.stubGlobal("$fetch", fetchMock);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followButton = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			expect(followButton).toBeTruthy();

			await followButton?.trigger("click");
			await flushPromises();

			expect(fetchMock).toHaveBeenCalledWith(
				"/api/reader/me/tags/1/follow",
				expect.objectContaining({ method: "PUT" }),
			);
			expect(wrapper.text()).toContain("已关注");
			// the notify bell toggle appears once following
			expect(wrapper.text()).toContain("通知已开");
		});

		it("unfollows the tag when clicking an already-followed tag", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			const putMock = vi.fn(() =>
				Promise.resolve({ tag_id: 1, tag_name: "React", following: true, notify: true }),
			);
			const deleteMock = vi.fn(() => Promise.resolve(null));
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string, opts: { method?: string } = {}) =>
					opts.method === "DELETE"
						? deleteMock()
						: url.includes("/tag-follows") && opts.method !== "PUT"
							? Promise.resolve({ items: [], total: 0 })
							: putMock(),
				),
			);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followButton = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			await followButton?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注");

			// second click unfollows (the button now reads 已关注)
			await followButton?.trigger("click");
			await flushPromises();
			expect(deleteMock).toHaveBeenCalled();
			expect(wrapper.text()).toContain("关注标签");
		});

		it("drops a stale follow-state response so it can't clobber a newer toggle ", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			// The initial follow-state GET stays in flight (slow).
			let resolveStale!: (v: unknown) => void;
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string, opts: { method?: string } = {}) =>
					url.includes("/tag-follows") && opts.method !== "PUT"
						? new Promise((res) => {
								resolveStale = res;
							})
						: Promise.resolve({ tag_id: 1, tag_name: "React", following: true, notify: true }),
				),
			);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followButton = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			expect(followButton).toBeTruthy();

			// The reader follows while the stale GET is still in flight — the PUT
			// commits and flips the button to following.
			await followButton?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注");

			// The OLD GET (a pre-follow snapshot saying "not following") resolves
			// late — the seq guard must drop it, not flip the button back.
			resolveStale({ items: [], total: 0 });
			await flushPromises();
			expect(wrapper.text()).toContain("已关注");
			expect(wrapper.text()).not.toContain("关注标签");
		});

		it("dead session: drops the broken token, hides the button, and offers sign-in (survey finding)", async () => {
			window.localStorage.setItem("reader_token", "expired-jwt");
			const staleCause = new Error("401");
			(staleCause as { response?: unknown }).response = {
				status: 401,
				_data: { detail: "Not authenticated" },
			};
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string, opts: { method?: string } = {}) =>
					// The follow-state GET is auth-scoped: an expired token 401s.
					url.includes("/tag-follows") && opts.method !== "PUT"
						? Promise.reject(staleCause)
						: Promise.resolve({}),
				),
			);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			await flushPromises();

			// The dead token is dropped → the signed-in gate (localStorage
			// presence) flips to signed-out, so the broken follow button no
			// longer renders instead of failing forever...
			expect(window.localStorage.getItem("reader_token")).toBeNull();
			expect(wrapper.text()).not.toContain("关注标签");
			// ...and the sign-in prompt offers the way back in.
			expect(wrapper.text()).toContain("登录已过期，请重新登录后继续。");
			expect(wrapper.find('a[href="/login"]').exists()).toBe(true);
		});
	});

	describe("Tag posts failure", () => {
		it("surfaces a load-failed message with retry instead of an empty state", async () => {
			const wrapper = await mountTagsPage({
				postsError: { message: "boom" },
				routeQuery: { tag_id: "1" },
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
						...mockTagPosts.items[0],
						excerpt: "",
						category: null,
					},
				],
				pagination: mockTagPosts.pagination,
			};
			const wrapper = await mountTagsPage({
				posts: bare as unknown as typeof mockTagPosts,
				routeQuery: { tag_id: "1" },
			});
			expect(wrapper.text()).toContain("Tagged Post One");
			expect(wrapper.find("p.line-clamp-2").exists()).toBe(false);
		});

		it("renders an empty date for a post with an unparseable timestamp", async () => {
			const badDate = {
				items: [
					{
						...mockTagPosts.items[0],
						created_at: "not-a-date",
					},
				],
				pagination: mockTagPosts.pagination,
			};
			const wrapper = await mountTagsPage({
				posts: badDate as unknown as typeof mockTagPosts,
				routeQuery: { tag_id: "1" },
			});
			expect(wrapper.text()).toContain("Tagged Post One");
			expect(wrapper.text()).toContain("100 次阅读");
		});
	});

	describe("Windowed pagination ellipsis + clamp", () => {
		it("renders ellipsis tokens and disables the active page on a 20-page result set", async () => {
			const manyPages = {
				items: [mockTagPosts.items[0]],
				pagination: {
					total: 200,
					page: 1,
					limit: 10,
					total_pages: 20,
				},
			};
			const wrapper = await mountTagsPage({
				posts: manyPages as unknown as typeof mockTagPosts,
				routeQuery: { tag_id: "1" },
			});
			const pageBtns = wrapper.findAll("button").filter((b) => /\d|…/.test(b.text()));
			expect(pageBtns.length).toBe(9);
			const current = pageBtns.find((b) => b.text() === "1");
			expect(current?.attributes("disabled")).toBeDefined();
			expect(current?.attributes("aria-current")).toBe("page");
			const ellipsis = pageBtns.find((b) => b.text() === "…");
			expect(ellipsis?.attributes("disabled")).toBeDefined();
		});

		it("clamps a stale page=999 deep link back to the last real page ", async () => {
			const navMock = vi.fn();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useRoute", () => reactive({ query: { tag_id: "1", page: "999" } }));
			vi.stubGlobal("navigateTo", navMock);
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("computed", computed);
			const postsData = ref<{ items: unknown[]; pagination: Record<string, number> } | null>(null);
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string | (() => string) | { value: string }) => {
					const urlStr =
						typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
					if (urlStr.includes("/api/tags") && !urlStr.includes("/posts")) {
						return {
							data: ref(mockTags),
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
			const { default: TagsPage } = await import("../../app/pages/tags.vue");
			const SuspenseWrapper: any = {
				components: { TagsPage },
				template:
					"<Suspense>" +
					"<template #default><TagsPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: { template: '<svg class="iconstub" :data-icon="icon"></svg>', props: ["icon"] },
					},
				},
			});
			await flushPromises();
			expect(navMock).not.toHaveBeenCalled();

			postsData.value = {
				items: [],
				pagination: { total: 0, page: 1, limit: 10, total_pages: 1 },
			};
			await flushPromises();
			expect(navMock).toHaveBeenCalledWith(
				{ query: { tag_id: "1", page: "1" } },
				{ replace: true },
			);
		});
	});

	describe("Tag notify toggle and tap failures", () => {
		function fetchMockFor(handlers: {
			put?: () => Promise<unknown>;
			patch?: () => Promise<unknown>;
		}) {
			return vi.fn((url: string, opts: { method?: string } = {}) => {
				const u = String(url);
				const m = opts.method ?? "GET";
				if (u.includes("/tag-follows") && m !== "PUT" && m !== "PATCH") {
					return Promise.resolve({ items: [], total: 0 });
				}
				if (u.includes("/tags/") && m === "PUT") {
					return handlers.put?.() ?? Promise.resolve({});
				}
				if (u.includes("/tags/") && m === "PATCH") {
					return handlers.patch?.() ?? Promise.resolve({});
				}
				return Promise.resolve({});
			});
		}

		it("follows then toggles the notify bell off ", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			vi.stubGlobal(
				"$fetch",
				fetchMockFor({
					put: () =>
						Promise.resolve({ tag_id: 1, tag_name: "React", following: true, notify: true }),
					patch: () =>
						Promise.resolve({ tag_id: 1, tag_name: "React", following: true, notify: false }),
				}),
			);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注");
			expect(wrapper.text()).toContain("通知已开");

			const notifyBtn = wrapper.findAll("button").find((b) => b.text() === "通知已开");
			expect(notifyBtn).toBeDefined();
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("通知已关");

			window.localStorage.removeItem("reader_token");
		});

		it("surfaces a follow failure and re-clear before the next toast (not a silent no-op)", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			vi.stubGlobal("$fetch", fetchMockFor({ put: () => Promise.reject(new Error("offline")) }));

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			expect(followBtn).toBeTruthy();
			// Two failed taps inside the 4s error window: the second must clear
			// the pending hide timer (the re-clear branch of noteFollowError).
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("操作失败，请重试");
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("操作失败，请重试");

			window.localStorage.removeItem("reader_token");
		});

		it("surfaces a notify-toggle failure (not a silent no-op)", async () => {
			window.localStorage.setItem("reader_token", "reader-jwt");
			vi.stubGlobal(
				"$fetch",
				fetchMockFor({
					put: () =>
						Promise.resolve({ tag_id: 1, tag_name: "React", following: true, notify: true }),
					patch: () => Promise.reject(new Error("offline")),
				}),
			);

			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			const followBtn = wrapper.findAll("button").find((b) => b.text().includes("关注标签"));
			await followBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("已关注");

			const notifyBtn = wrapper.findAll("button").find((b) => b.text() === "通知已开");
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("操作失败，请重试");

			window.localStorage.removeItem("reader_token");
		});
	});

	describe("Content language filter", () => {
		it("passes ?lang to the posts API and marks the option active", async () => {
			const wrapper = await mountTagsPage({
				routeQuery: { tag_id: "1", lang: "en" },
			});
			expect(lastPostsUrl).toContain("language=en");
			expect(lastTagsUrl).toContain("language=en");
			const english = wrapper.findAll("button").find((b) => b.text() === "English");
			expect(english?.attributes("aria-pressed")).toBe("true");
		});

		it("renders a localized filtered empty state", async () => {
			const wrapper = await mountTagsPage({
				posts: mockEmptyPosts,
				routeQuery: { tag_id: "1", lang: "zh" },
			});
			expect(wrapper.text()).toContain("暂无中文文章");
		});
	});

	describe("Tag SEO metadata", () => {
		function seoTitle(): string {
			const useHeadMock = (
				globalThis as unknown as { useHead: { mock: { calls: Array<[unknown]> } } }
			).useHead;
			const first = useHeadMock.mock.calls[0]?.[0] as { value?: { title?: string } };
			return first?.value?.title ?? "";
		}

		it("uses the tag-name title when a tag is selected", async () => {
			const wrapper = await mountTagsPage({ routeQuery: { tag_id: "1" } });
			expect(wrapper.exists()).toBe(true);
			expect(seoTitle()).toContain("React");
			window.localStorage.removeItem("reader_token");
		});

		it("uses the plain title on the all-tags view", async () => {
			const wrapper = await mountTagsPage();
			expect(wrapper.exists()).toBe(true);
			expect(seoTitle()).toBe("所有标签");
		});
	});
});
