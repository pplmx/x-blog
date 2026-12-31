/**
 * Discussion feed page tests
 *
 * A public page listing the newest approved comments across the site, each
 * card deep-linking ONTO the exact comment (#comment-{id}). Tests
 * the rendering states: loading, error, empty, feed cards (content +
 * commenter + post brief + deep link), and pagination.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute, navigateTo)
 * and stubs NuxtLink and Icon components (same pattern as archive.spec.ts).
 * The page uses `await useDiscussionFeed(...)` in <script setup>, so it is
 * wrapped in a <Suspense> boundary.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { reactive, ref } from "vue";

// Blocked-reader suppression: stub the composable so the
// feed-filter test can inject a blocked reader id and observe the card vanish.
const mockBlockedSet = ref(new Set<number>());
vi.mock("~~/composables/useBlockedReaderIds", () => ({
	useBlockedReaderIds: () => ({
		blockedReaderIds: mockBlockedSet,
		loadBlockedReaderIds: vi.fn(),
	}),
}));

const mockFeed = {
	items: [
		{
			id: 11,
			nickname: "Commenter One",
			content: "this is the deepest take yet",
			likes: 3,
			created_at: "2024-03-01T09:00:00Z",
			reader: null,
			post: { id: 9, title: "Searchable Post", slug: "searchable-post" },
		},
		{
			id: 12,
			nickname: "x",
			content: "reader-attributed thought",
			likes: 1,
			created_at: "2024-02-25T14:30:00Z",
			reader: { id: 5, display_name: "Reader Five", avatar_url: null },
			post: { id: 9, title: "Searchable Post", slug: "searchable-post" },
		},
	],
	pagination: {
		total: 22,
		page: 1,
		limit: 20,
		total_pages: 2,
	},
};

const mockEmptyFeed = {
	items: [],
	pagination: { total: 0, page: 1, limit: 20, total_pages: 0 },
};

async function mountDiscussionPage({
	feed = mockFeed,
	pending = false,
	error = null,
	feedRef = undefined,
	routeQuery = {},
}: {
	feed?: typeof mockFeed | null;
	pending?: boolean;
	error?: unknown;
	feedRef?: { value: typeof mockFeed | null };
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

	// The page uses `computed`/`watch` without importing them (Nuxt auto-imports)
	vi.stubGlobal("computed", (await import("vue")).computed);
	vi.stubGlobal("watch", (await import("vue")).watch);

	vi.stubGlobal(
		"useFetch",
		vi.fn((_url: unknown) => {
			return {
				data: (feedRef ?? ref(feed)) as unknown,
				pending: ref(pending),
				error: ref(error),
				refresh: vi.fn(),
			};
		}),
	);

	const { default: DiscussionPage } = await import("../../app/pages/discussion.vue");

	const SuspenseWrapper: any = {
		components: { DiscussionPage },
		template:
			"<Suspense>" +
			"<template #default><DiscussionPage /></template>" +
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

describe("Discussion feed page ", () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("renders the feed header", async () => {
		const wrapper = await mountDiscussionPage();
		expect(wrapper.text()).toContain("最新讨论");
	});

	it("offers a subscribe link to the discussion RSS feed ", async () => {
		const wrapper = await mountDiscussionPage();
		expect(wrapper.text()).toContain("订阅讨论 RSS");
		const rss = wrapper.find('a[href="/rss/comments.xml"]');
		expect(rss.exists()).toBe(true);
		expect(rss.attributes("type")).toBe("application/rss+xml");
	});

	it("offers a subscribe link to the discussion JSON Feed", async () => {
		const wrapper = await mountDiscussionPage();
		expect(wrapper.text()).toContain("订阅讨论 JSON Feed");
		const jsonFeed = wrapper.find('a[href="/rss/comments.json"]');
		expect(jsonFeed.exists()).toBe(true);
		expect(jsonFeed.attributes("type")).toBe("application/feed+json");
	});

	it("renders comment cards with commenter, post brief, and a deep link onto the comment", async () => {
		const wrapper = await mountDiscussionPage();
		// First card: guest commenter (nickname), its content, and the post brief.
		expect(wrapper.text()).toContain("this is the deepest take yet");
		expect(wrapper.text()).toContain("Commenter One");
		expect(wrapper.text()).toContain("Searchable Post");
		// Second card: reader-attributed commenter uses the display name.
		expect(wrapper.text()).toContain("Reader Five");
		// The card deep-links ONTO the comment, not the post headline.
		const link = wrapper.find('a[href="/posts/searchable-post#comment-11"]');
		expect(link.exists()).toBe(true);
	});

	it("renders the empty state when there is no discussion yet", async () => {
		const wrapper = await mountDiscussionPage({ feed: mockEmptyFeed });
		expect(wrapper.text()).toContain("还没有公开的讨论");
	});

	it("renders a friendly error and a retry when the feed fails to load", async () => {
		const wrapper = await mountDiscussionPage({ feed: null, error: { message: "boom" } });
		expect(wrapper.text()).toContain("讨论加载失败");
		expect(wrapper.text()).not.toContain("boom");
	});

	it("renders pagination buttons when the feed has multiple pages", async () => {
		const wrapper = await mountDiscussionPage(); // total_pages 2
		const buttons = wrapper.findAll("button");
		expect(buttons.some((b) => b.text().trim() === "2")).toBe(true);
	});

	it("navigates with the page param when a page is clicked", async () => {
		const wrapper = await mountDiscussionPage(); // total_pages 2, page 1
		const navigateSpy = vi.fn();
		vi.stubGlobal("navigateTo", navigateSpy);
		const page2 = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		expect(page2).toBeDefined();
		await page2?.trigger("click");
		await flushPromises();
		// Page 1 drops the param; page 2 sends it.
		expect(navigateSpy).toHaveBeenCalledWith({ query: { page: "2" } });
	});

	it("never renders a verified reader's email as the commenter ", async () => {
		// A verified reader WITHOUT a display_name has their account email
		// stamped as the comment nickname (crud), so the feed must render the
		// generic identity instead of the PII — same rule the thread follows.
		const nameless = {
			items: [
				{
					id: 21,
					nickname: "reader@example.com",
					content: "nameless but verified",
					likes: 0,
					created_at: "2024-03-01T09:00:00Z",
					reader: { id: 42, display_name: null, avatar_url: null },
					post: { id: 9, title: "Searchable Post", slug: "searchable-post" },
				},
			],
			pagination: { total: 1, page: 1, limit: 20, total_pages: 1 },
		};
		const wrapper = await mountDiscussionPage({ feed: nameless });
		expect(wrapper.text()).toContain("读者"); // generic identity (commentList.readerNoName, zh)
		expect(wrapper.text()).not.toContain("reader@example.com");
	});

	it("shows a filtered-page notice and keeps pagination when every card is blocked", async () => {
		mockBlockedSet.value = new Set([5]);
		const blockedPage = {
			items: [mockFeed.items[1]],
			pagination: { total: 22, page: 1, limit: 20, total_pages: 2 },
		};
		const wrapper = await mountDiscussionPage({ feed: blockedPage as unknown as typeof mockFeed });
		expect(wrapper.text()).toContain("这一页的评论都被你的屏蔽列表隐藏了");
		expect(wrapper.text()).not.toContain("还没有公开的讨论");
		const page2 = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		expect(page2).toBeDefined();
		mockBlockedSet.value = new Set();
	});

	it("hides blocked readers' cards and keeps the rest ", async () => {
		mockBlockedSet.value = new Set([5]); // Reader Five (feed item id 12)
		const wrapper = await mountDiscussionPage();
		// The blocked reader's card is gone; the anonymous guest card remains.
		expect(wrapper.text()).not.toContain("Reader Five");
		expect(wrapper.text()).toContain("this is the deepest take yet");
	});

	it("shows every card when nothing is blocked", async () => {
		mockBlockedSet.value = new Set();
		const wrapper = await mountDiscussionPage();
		expect(wrapper.text()).toContain("Reader Five");
		expect(wrapper.text()).toContain("this is the deepest take yet");
	});

	// a non-numeric or <1 ?page= deep link must resolve to
	// page 1. The un-clamped computed forwarded NaN/0 to the API (guaranteed
	// 422) while the page-clamp watcher short-circuits NaN/<2, leaving a
	// load-failed state whose Retry can never succeed. Clamping at the computed
	// (follows.vue/liked.vue pattern) makes page 1 render instead.
	it.each([
		["non-numeric", { page: "abc" }],
		["zero", { page: "0" }],
		["negative", { page: "-3" }],
	])("clamps an invalid %s ?page= to page 1", async (_label, query) => {
		const wrapper = await mountDiscussionPage({ routeQuery: query });
		// The feed request carries page=1 — never NaN/0 — so no 422 can fire.
		const useFetch = (globalThis as unknown as { useFetch: ReturnType<typeof vi.fn> }).useFetch;
		const feedUrl = useFetch.mock.calls
			.map(([url]) => (typeof url === "function" ? (url as () => string)() : String(url)))
			.find((u) => String(u).includes("/api/comments/feed"));
		expect(String(feedUrl)).toContain("page=1");
		// Page 1 content renders instead of the error/retry state.
		expect(wrapper.text()).toContain("this is the deepest take yet");
		expect(wrapper.text()).not.toContain("讨论加载失败");
	});
});
