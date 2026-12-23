/** Public weekly newsletter archive page tests. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { reactive } from "vue";

const mockState = vi.hoisted(() => ({
	archive: null as null | {
		issues: Array<Record<string, unknown>>;
		pagination: { total: number; page: number; limit: number; total_pages: number };
	},
	pending: false,
	error: null as null | { message: string },
	refresh: vi.fn(),
	language: undefined as string | undefined,
}));

vi.mock("~~/api/public/newsletter", async () => {
	const { ref: vueRef } = await import("vue");
	return {
		useNewsletterArchive: () => ({
			data: vueRef(mockState.archive),
			pending: vueRef(mockState.pending),
			error: vueRef(mockState.error),
			refresh: mockState.refresh,
		}),
	};
});
vi.mock("~~/composables/useContentLanguageFilter", async () => {
	const { ref: vueRef } = await import("vue");
	return {
		useContentLanguageFilter: () => ({ language: vueRef(mockState.language) }),
	};
});
vi.mock("~~/composables/useSeo", () => ({ useSeo: vi.fn() }));
const mockScrollToPageTop = vi.fn();
vi.mock("~~/composables/scrollToTop", () => ({
	scrollToPageTop: (...args: unknown[]) => mockScrollToPageTop(...args),
}));

const sampleArchive = {
	issues: [
		{
			week_number: 46,
			week_start: "2026-11-09",
			week_end: "2026-11-15",
			posts: [
				{
					id: 2,
					title: "Newer Post",
					slug: "newer-post",
					excerpt: "Summary of newer post",
					language: "en",
					published_at: "2026-11-11T10:00:00",
				},
				{
					id: 1,
					title: "Older Post",
					slug: "older-post",
					excerpt: null,
					language: "zh",
					published_at: "2026-11-10T10:00:00",
				},
			],
		},
	],
	pagination: { total: 3, page: 1, limit: 10, total_pages: 3 },
};

let routeQuery: Record<string, string> = {};
let navigateSpy: ReturnType<typeof vi.fn>;

async function mountArchivePage({
	archive = sampleArchive,
	pending = false,
	error = null,
	query = {},
}: {
	archive?: typeof sampleArchive | null;
	pending?: boolean;
	error?: { message: string } | null;
	query?: Record<string, string>;
} = {}) {
	mockState.archive = archive;
	mockState.pending = pending;
	mockState.error = error;
	routeQuery = query;
	navigateSpy = vi.fn();
	vi.stubGlobal("useRoute", () => reactive({ query: routeQuery }));
	vi.stubGlobal("navigateTo", navigateSpy);

	const { default: NewsletterArchivePage } = await import("~/pages/newsletter/archive.vue");
	const Wrapper = {
		components: { NewsletterArchivePage },
		template:
			"<Suspense>" +
			"<template #default><NewsletterArchivePage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};
	const wrapper = mount(Wrapper, {
		global: {
			stubs: {
				NuxtLink: {
					props: ["to"],
					template: '<a :href="to"><slot/></a>',
				},
				Icon: {
					props: ["icon"],
					template: '<svg class="iconstub" :data-icon="icon"></svg>',
				},
				LanguageFilter: { template: '<div data-testid="language-filter" />' },
			},
		},
	});
	await flushPromises();
	return wrapper;
}

describe("Newsletter archive page", () => {
	beforeEach(() => {
		mockState.language = undefined;
		mockState.refresh.mockReset();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders weekly issues with posts, metadata, and links", async () => {
		const wrapper = await mountArchivePage();
		expect(wrapper.text()).toContain("周刊归档");
		expect(wrapper.findAll('[data-testid="newsletter-issue"]')).toHaveLength(1);
		expect(wrapper.text()).toContain("第 46 周");
		expect(wrapper.text()).toContain("2 篇文章");
		const posts = wrapper.findAll('[data-testid="newsletter-archive-post"]');
		expect(posts).toHaveLength(2);
		expect(posts[0].text()).toContain("Newer Post");
		expect(posts[0].text()).toContain("Summary of newer post");
		expect(posts[0].text()).toContain("English");
		expect(posts[0].find('a[href="/posts/newer-post"]').exists()).toBe(true);
		expect(posts[1].text()).toContain("中文");
		expect(wrapper.find('[data-testid="newsletter-archive-page-info"]').text()).toContain(
			"第 1 / 3 页",
		);
	});

	it("navigates pages while preserving the language filter", async () => {
		mockState.language = "en";
		const wrapper = await mountArchivePage();
		await wrapper.find('[data-testid="newsletter-archive-next"]').trigger("click");
		expect(navigateSpy).toHaveBeenCalledWith({ query: { page: "2", lang: "en" } });
		expect(mockScrollToPageTop).toHaveBeenCalled();
	});

	it("keeps the language filter in SEO canonical and pagination paths", async () => {
		mockState.language = "en";
		await mountArchivePage({
			archive: {
				...sampleArchive,
				pagination: { total: 30, page: 2, limit: 10, total_pages: 3 },
			},
			query: { lang: "en", page: "2" },
		});
		const { useSeo } = await import("~~/composables/useSeo");
		const useSeoMock = useSeo as unknown as {
			mock: {
				calls: Array<[() => { path: string; pagination: { pagePath: (pg: number) => string } }]>;
			};
		};
		const options = useSeoMock.mock.calls.at(-1)?.[0]();
		expect(options?.path).toBe("/newsletter/archive?lang=en&page=2");
		expect(options?.pagination.pagePath(1)).toBe("/newsletter/archive?lang=en");
		expect(options?.pagination.pagePath(3)).toBe("/newsletter/archive?lang=en&page=3");
	});

	it("shows a language-specific empty message when filtered", async () => {
		mockState.language = "en";
		const wrapper = await mountArchivePage({
			archive: { issues: [], pagination: { total: 0, page: 1, limit: 10, total_pages: 0 } },
			query: { lang: "en" },
		});
		expect(wrapper.find('[data-testid="newsletter-archive-empty"]').text()).toContain(
			"暂无英文文章",
		);
	});

	it("renders empty and loading states", async () => {
		const empty = await mountArchivePage({
			archive: { issues: [], pagination: { total: 0, page: 1, limit: 10, total_pages: 0 } },
		});
		expect(empty.find('[data-testid="newsletter-archive-empty"]').exists()).toBe(true);
		expect(empty.text()).toContain("还没有已发布的周刊归档");

		const loading = await mountArchivePage({ pending: true });
		expect(loading.find('[role="status"]').exists()).toBe(true);
	});

	it("shows a load error and retries", async () => {
		const wrapper = await mountArchivePage({ archive: null, error: { message: "boom" } });
		expect(wrapper.text()).toContain("周刊归档加载失败");
		await wrapper.find('[data-testid="newsletter-archive-retry"]').trigger("click");
		expect(mockState.refresh).toHaveBeenCalledTimes(1);
	});
});
