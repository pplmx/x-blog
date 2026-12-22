/**
 * /lists/[id] anonymous share page tests.
 *
 * Covers the public SSR read-only view, 404/not-found state, load failure
 * retry, copy-link feedback, empty state, pagination and the SEO noindex
 * split between public and missing lists.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import PublicReadingListPageComponent from "~/pages/lists/[id].vue";

const SuspenseWrapper = (PageComponent: typeof PublicReadingListPageComponent) => ({
	components: { PageComponent },
	template:
		"<Suspense>" +
		"<template #default><PageComponent /></template>" +
		"<template #fallback>Loading...</template>" +
		"</Suspense>",
});

let mockListId = "9";
let mockQuery: Record<string, string> = {};
let mockPayload: unknown = null;
let mockReject: unknown = null;
const mockGetPublicReadingList = vi.fn();
const mockNavigateTo = vi.fn();
const mockSetResponseStatus = vi.fn();
const mockUseSeo = vi.fn();

vi.mock("~~/api/public/readingLists", () => ({
	getPublicReadingList: (...args: unknown[]) => mockGetPublicReadingList(...args),
}));

vi.mock("~~/composables/useSeo", () => ({
	useSeo: (...args: unknown[]) => mockUseSeo(...args),
}));

vi.mock("~~/composables/useLang", () => ({
	useLang: () => ({ t: (k: string) => k, locale: ref("zh") }),
}));

const stubs = {
	Icon: { template: "<svg class='icon-stub' />" },
	NuxtLink: { template: "<a class='nuxt-link-stub' :href='to'><slot/></a>", props: ["to"] },
	PostCard: {
		props: ["post"],
		template:
			'<article data-testid="post-card"><a :href="`/posts/${post.slug}`">{{ post.title }}</a></article>',
	},
	ReaderAvatar: { template: '<span class="avatar-stub" />' },
};

const samplePost = {
	id: 7,
	title: "Systems post",
	slug: "systems-post",
	excerpt: "An excerpt",
	category: { id: 1, name: "Tech" },
	tags: [],
	views: 3,
	published: true,
	created_at: "2026-12-20T08:00:00Z",
};

const sampleList = {
	owner: { id: 5, display_name: "Riki", avatar_url: null },
	list: { id: 9, name: "Systems" },
	items: [samplePost],
	pagination: { total: 1, page: 1, limit: 20, total_pages: 1 },
};

beforeEach(() => {
	mockListId = "9";
	mockQuery = {};
	mockPayload = sampleList;
	mockReject = null;
	mockGetPublicReadingList.mockReset();
	mockGetPublicReadingList.mockImplementation(async () => {
		if (mockReject) throw mockReject;
		return mockPayload;
	});
	mockNavigateTo.mockReset();
	mockSetResponseStatus.mockReset();
	mockUseSeo.mockReset();
	vi.stubGlobal("useRoute", () => ({
		params: { id: mockListId },
		query: mockQuery,
	}));
	vi.stubGlobal("navigateTo", mockNavigateTo);
	vi.stubGlobal("setResponseStatus", mockSetResponseStatus);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

async function mountPage() {
	const wrapper = mount(SuspenseWrapper(PublicReadingListPageComponent), {
		global: { stubs },
	});
	await flushPromises();
	return wrapper;
}

describe("Public reading list share page", () => {
	it("renders the list, owner, posts, count and indexable SEO", async () => {
		const writeText = vi.fn().mockResolvedValue(undefined);
		vi.stubGlobal("navigator", { clipboard: { writeText } });
		const wrapper = await mountPage();

		expect(mockGetPublicReadingList).toHaveBeenCalledWith(9, 1, 20);
		const root = wrapper.find('[data-testid="public-reading-list"]');
		expect(root.exists()).toBe(true);
		expect(root.text()).toContain("Systems");
		expect(root.text()).toContain("readingLists.byOwner");
		expect(root.find(".nuxt-link-stub").attributes("href")).toBe("/readers/5");
		expect(root.find('[data-testid="post-card"]').text()).toContain("Systems post");
		expect(root.text()).toContain("readingLists.countLabel");
		expect(root.find('[data-testid="public-reading-list-rss"]').attributes("href")).toBe(
			"/rss/lists/9/feed.xml",
		);
		expect(root.find('[data-testid="public-reading-list-json"]').attributes("href")).toBe(
			"/rss/lists/9/feed.json",
		);

		const seoGetter = mockUseSeo.mock.calls.at(-1)?.[0] as () => Record<string, unknown>;
		const seo = seoGetter();
		expect(seo.path).toBe("/lists/9");
		expect(seo.noindex).toBeUndefined();

		await wrapper.find('[data-testid="public-reading-list-copy"]').trigger("click");
		await flushPromises();
		expect(writeText).toHaveBeenCalledWith(new URL("/lists/9", window.location.origin).toString());
		expect(wrapper.find('[data-testid="public-reading-list-copy"]').text()).toContain(
			"readingLists.linkCopied",
		);
	});

	it("renders the not-found state with noindex SEO for missing or private lists", async () => {
		mockReject = { response: { status: 404 } };
		const wrapper = await mountPage();

		expect(wrapper.find('[data-testid="public-reading-list-not-found"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="public-reading-list"]').exists()).toBe(false);
		const seoGetter = mockUseSeo.mock.calls.at(-1)?.[0] as () => Record<string, unknown>;
		const seo = seoGetter();
		expect(seo.path).toBe("/lists/9");
		expect(seo.noindex).toBe(true);
	});

	it("treats an invalid id as not found without fetching", async () => {
		mockListId = "abc";
		const wrapper = await mountPage();
		expect(mockGetPublicReadingList).not.toHaveBeenCalled();
		expect(wrapper.find('[data-testid="public-reading-list-not-found"]').exists()).toBe(true);
	});

	it("surfaces a load failure and retries", async () => {
		mockReject = new Error("network");
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("readingLists.loadFailed");
		expect(wrapper.find('[data-testid="public-reading-list"]').exists()).toBe(false);

		mockReject = null;
		mockPayload = sampleList;
		await wrapper.find('[data-testid="public-reading-list-retry"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="post-card"]').text()).toContain("Systems post");
	});

	it("shows the empty state for a published list with no public posts", async () => {
		mockPayload = {
			...sampleList,
			items: [],
			pagination: { total: 0, page: 1, limit: 20, total_pages: 0 },
		};
		const wrapper = await mountPage();
		expect(wrapper.find('[data-testid="public-reading-list-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("readingLists.empty");
	});

	it("passes the route page to the API and navigates between pages", async () => {
		mockQuery = { page: "2" };
		mockPayload = {
			...sampleList,
			pagination: { total: 3, page: 2, limit: 2, total_pages: 2 },
		};
		const wrapper = await mountPage();
		expect(mockGetPublicReadingList).toHaveBeenCalledWith(9, 2, 20);
		const seoGetter = mockUseSeo.mock.calls.at(-1)?.[0] as () => Record<string, unknown>;
		expect(seoGetter().path).toBe("/lists/9?page=2");
		const firstPage = wrapper.findAll("button").find((b) => b.text() === "1");
		await firstPage?.trigger("click");
		expect(mockNavigateTo).toHaveBeenCalledWith({ query: {} });
	});
});
