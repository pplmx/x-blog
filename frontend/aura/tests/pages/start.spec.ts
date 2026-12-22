/**
 * Start Here page tests (/start).
 *
 * Covers reader onboarding composition: featured/pinned posts, latest fallback,
 * ordered series paths, topic links, partial failure, empty and load-failure
 * states, and the reader language query.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { reactive } from "vue";

const mockState = vi.hoisted(() => ({
	posts: null as null | {
		items: Array<Record<string, unknown>>;
		pagination: { total: number; page: number; limit: number; total_pages: number };
	},
	postsPending: false,
	postsError: null as null | { message: string },
	series: [] as Array<Record<string, unknown>>,
	seriesError: null as null | { message: string },
	categories: [] as Array<Record<string, unknown>>,
	categoriesError: null as null | { message: string },
	tags: [] as Array<Record<string, unknown>>,
	tagsError: null as null | { message: string },
	refreshPosts: vi.fn(),
	refreshSeries: vi.fn(),
	refreshCategories: vi.fn(),
	refreshTags: vi.fn(),
}));

vi.mock("../../api/public/posts", async () => {
	const { ref } = await import("vue");
	return {
		usePosts: () => ({
			data: ref(mockState.posts),
			pending: ref(mockState.postsPending),
			error: ref(mockState.postsError),
			refresh: mockState.refreshPosts,
		}),
	};
});
vi.mock("../../api/public/series", async () => {
	const { ref } = await import("vue");
	return {
		useSeries: () => ({
			data: ref(mockState.series),
			pending: ref(false),
			error: ref(mockState.seriesError),
			refresh: mockState.refreshSeries,
		}),
	};
});
vi.mock("../../api/public/taxonomy", async () => {
	const { ref } = await import("vue");
	return {
		useCategories: () => ({
			data: ref(mockState.categories),
			error: ref(mockState.categoriesError),
			refresh: mockState.refreshCategories,
		}),
		useTags: () => ({
			data: ref(mockState.tags),
			error: ref(mockState.tagsError),
			refresh: mockState.refreshTags,
		}),
	};
});
vi.mock("../../composables/useSeo", () => ({ useSeo: vi.fn() }));

let routeQuery: Record<string, string> = {};

async function mountStartPage(query: Record<string, string> = {}) {
	routeQuery = query;
	vi.stubGlobal("useRoute", () => reactive({ query: routeQuery }));
	vi.stubGlobal("navigateTo", vi.fn());

	const { default: StartPage } = await import("@/pages/start.vue");
	const SuspenseWrapper = {
		components: { StartPage },
		template:
			"<Suspense>" +
			"<template #default><StartPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};
	const wrapper = mount(SuspenseWrapper, {
		global: {
			components: {
				PostCard: {
					props: ["post"],
					template:
						'<article data-testid="post-card"><a :href="`/posts/${post.slug}`">{{ post.title }}</a></article>',
				},
				LanguageFilter: { template: '<div data-testid="language-filter" />' },
				Icon: { template: '<svg data-testid="icon" :data-icon="icon"></svg>', props: ["icon"] },
				NuxtLink: {
					props: ["to"],
					template: '<a :href="typeof to === `string` ? to : to.path"><slot /></a>',
				},
			},
		},
	});
	await flushPromises();
	return wrapper;
}

function resetState() {
	vi.clearAllMocks();
	mockState.posts = {
		items: [],
		pagination: { total: 0, page: 1, limit: 30, total_pages: 1 },
	};
	mockState.postsPending = false;
	mockState.postsError = null;
	mockState.series = [];
	mockState.seriesError = null;
	mockState.categories = [];
	mockState.categoriesError = null;
	mockState.tags = [];
	mockState.tagsError = null;
}

const basePost = {
	id: 1,
	title: "Pinned Starter",
	slug: "pinned-starter",
	excerpt: "Start here.",
	pinned: true,
	published: true,
	created_at: "2025-01-10T10:00:00Z",
	views: 10,
	likes: 0,
	reading_time: 3,
	cover_image: null,
	category: { id: 1, name: "Tech" },
	tags: [],
	series: null,
	series_order: 0,
	author: null,
};

describe("Start Here page", () => {
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders pinned posts first, series paths and topic links", async () => {
		resetState();
		mockState.posts = {
			items: [
				basePost,
				{ ...basePost, id: 2, title: "Latest Pick", slug: "latest-pick", pinned: false },
			],
			pagination: { total: 2, page: 1, limit: 30, total_pages: 1 },
		};
		mockState.series = [
			{ id: 1, title: "Series A", slug: "series-a", description: "Ordered path", post_count: 3 },
		];
		mockState.categories = [
			{ id: 1, name: "Tech", post_count: 4 },
			{ id: 2, name: "Empty", post_count: 0 },
		];
		mockState.tags = [{ id: 7, name: "fastapi", post_count: 5 }];

		const wrapper = await mountStartPage();
		const text = wrapper.text();

		expect(text).toContain("从这里开始");
		expect(text).toContain("Pinned Starter");
		expect(text).toContain("Latest Pick");
		expect(text).toContain("Series A");
		expect(text).toContain("Ordered path");
		expect(text).toContain("Tech");
		expect(text).not.toContain("Empty");
		expect(text).toContain("#fastapi");
		expect(wrapper.find('a[href="/series/series-a"]').exists()).toBe(true);
		// Pinned post is featured and must not be duplicated in latest results.
		expect(wrapper.findAll('[data-testid="post-card"]')).toHaveLength(2);
	});

	it("falls back to latest posts when nothing is pinned", async () => {
		resetState();
		mockState.posts = {
			items: [
				{ ...basePost, id: 3, title: "Fallback One", slug: "fallback-one", pinned: false },
				{ ...basePost, id: 4, title: "Fallback Two", slug: "fallback-two", pinned: false },
			],
			pagination: { total: 2, page: 1, limit: 30, total_pages: 1 },
		};

		const wrapper = await mountStartPage();
		const text = wrapper.text();
		expect(text).toContain("Fallback One");
		expect(text).toContain("Fallback Two");
		expect(text).toContain("先从最新发布的几篇开始");
	});

	it("shows an empty state when there is no content to recommend", async () => {
		resetState();
		const wrapper = await mountStartPage();
		expect(wrapper.text()).toContain("还没有可推荐的内容");
	});

	it("surfaces primary load failure and retries all resources", async () => {
		resetState();
		mockState.posts = null;
		mockState.postsError = { message: "network" };
		const wrapper = await mountStartPage();

		expect(wrapper.text()).toContain("加载失败");
		const retry = wrapper.findAll("button").find((btn) => btn.text() === "重试");
		await retry?.trigger("click");
		expect(mockState.refreshPosts).toHaveBeenCalled();
		expect(mockState.refreshSeries).toHaveBeenCalled();
		expect(mockState.refreshCategories).toHaveBeenCalled();
		expect(mockState.refreshTags).toHaveBeenCalled();
	});

	it("warns on partial resource failure without hiding loaded posts", async () => {
		resetState();
		mockState.posts = {
			items: [basePost],
			pagination: { total: 1, page: 1, limit: 30, total_pages: 1 },
		};
		mockState.tagsError = { message: "tags down" };
		const wrapper = await mountStartPage();

		expect(wrapper.text()).toContain("部分内容加载失败");
		expect(wrapper.text()).toContain("Pinned Starter");
	});

	it("keeps the active language in series links", async () => {
		resetState();
		mockState.series = [
			{ id: 1, title: "English Series", slug: "english-series", description: null, post_count: 1 },
		];
		const wrapper = await mountStartPage({ lang: "en" });
		expect(wrapper.find('a[href="/series/english-series?lang=en"]').exists()).toBe(true);
	});
});
