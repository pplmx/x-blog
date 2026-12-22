/**
 * Podcast landing page tests
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute, navigateTo)
 * and stubs NuxtLink/Icon components (same pattern as discussion.spec.ts).
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { reactive, ref } from "vue";

const mockFeed = {
	items: [
		{
			id: 1,
			title: "Audio Article One",
			slug: "audio-article-one",
			language: "zh",
			excerpt: "Listen to the first episode.",
			publish_at: "2026-12-01T10:00:00Z",
			created_at: "2026-11-30T10:00:00Z",
			audio_url: "/static/audio/2026/12/episode-one.mp3",
			audio_duration_seconds: 65,
			cover_image: null,
			has_transcript: true,
			category: { id: 3, name: "Tech" },
		},
		{
			id: 2,
			title: "Audio Article Two",
			slug: "audio-article-two",
			language: "en",
			excerpt: "Second episode without transcript.",
			publish_at: null,
			created_at: "2026-11-20T10:00:00Z",
			audio_url: "/static/audio/2026/11/episode-two.mp3",
			audio_duration_seconds: null,
			cover_image: null,
			has_transcript: false,
			category: null,
		},
	],
	pagination: { total: 13, page: 1, limit: 12, total_pages: 2 },
};

const mockEmptyFeed = {
	items: [],
	pagination: { total: 0, page: 1, limit: 12, total_pages: 0 },
};

async function mountPodcastPage({
	feed = mockFeed,
	pending = false,
	error = null,
	routeQuery = {},
}: {
	feed?: typeof mockFeed | null;
	pending?: boolean;
	error?: unknown;
	routeQuery?: Record<string, string>;
} = {}) {
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "http://localhost:18888" },
	}));
	vi.stubGlobal("useRoute", () => reactive({ query: routeQuery }));
	vi.stubGlobal("navigateTo", vi.fn());
	vi.stubGlobal("useHead", vi.fn());
	vi.stubGlobal("computed", (await import("vue")).computed);
	vi.stubGlobal("watch", (await import("vue")).watch);
	vi.stubGlobal(
		"useFetch",
		vi.fn(() => ({
			data: ref(feed),
			pending: ref(pending),
			error: ref(error),
			refresh: vi.fn(),
		})),
	);

	const { default: PodcastPage } = await import("../../app/pages/podcast.vue");
	const SuspenseWrapper: any = {
		components: { PodcastPage },
		template:
			"<Suspense>" +
			"<template #default><PodcastPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};
	const wrapper = mount(SuspenseWrapper, {
		global: {
			stubs: {
				NuxtLink: {
					template: '<a :href="to"><slot /></a>',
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

describe("Podcast page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("renders the header and podcast RSS subscribe link", async () => {
		const wrapper = await mountPodcastPage();
		expect(wrapper.text()).toContain("播客");
		const subscribe = wrapper.find('[data-testid="podcast-subscribe"]');
		expect(subscribe.exists()).toBe(true);
		expect(subscribe.attributes("href")).toBe("/rss/podcast.xml");
		expect(subscribe.attributes("type")).toBe("application/rss+xml");
		const jsonSubscribe = wrapper.find('[data-testid="podcast-subscribe-json"]');
		expect(jsonSubscribe.exists()).toBe(true);
		expect(jsonSubscribe.attributes("href")).toBe("/rss/podcast.json");
		expect(jsonSubscribe.attributes("type")).toBe("application/feed+json");
	});

	it("renders episodes with playable audio, duration, date and transcript link", async () => {
		const wrapper = await mountPodcastPage();
		const cards = wrapper.findAll('[data-testid="podcast-episode"]');
		expect(cards).toHaveLength(2);
		const first = cards[0];
		expect(first.text()).toContain("Audio Article One");
		expect(first.text()).toContain("Listen to the first episode.");
		expect(first.text()).toContain("1:05");
		expect(first.text()).toContain("查看文字稿");
		const audio = first.find("audio");
		expect(audio.exists()).toBe(true);
		expect(audio.attributes("src")).toBe("/static/audio/2026/12/episode-one.mp3");
		expect(audio.attributes("aria-label")).toContain("Audio Article One");
		expect(first.find('a[href="/posts/audio-article-one"]').exists()).toBe(true);
		expect(first.find('a[href="/categories?category_id=3"]').exists()).toBe(true);
		const second = cards[1];
		expect(second.text()).toContain("阅读文章");
		expect(second.text()).not.toContain("查看文字稿");
	});

	it("renders an empty state when there are no episodes", async () => {
		const wrapper = await mountPodcastPage({ feed: mockEmptyFeed });
		expect(wrapper.find('[data-testid="podcast-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("还没有音频节目");
	});

	it("renders a friendly error with retry when loading fails", async () => {
		const wrapper = await mountPodcastPage({ feed: null, error: { message: "boom" } });
		expect(wrapper.text()).toContain("播客加载失败");
		expect(wrapper.text()).not.toContain("boom");
		expect(wrapper.find("button").exists()).toBe(true);
	});

	it("renders pagination and navigates to the selected page", async () => {
		const wrapper = await mountPodcastPage();
		const navigateSpy = vi.fn();
		vi.stubGlobal("navigateTo", navigateSpy);
		const page2 = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		expect(page2).toBeDefined();
		await page2?.trigger("click");
		await flushPromises();
		expect(navigateSpy).toHaveBeenCalledWith({ query: { page: "2" } });
	});

	it("clamps an invalid ?page= deep link to page 1 in the request", async () => {
		await mountPodcastPage({ routeQuery: { page: "abc" } });
		const useFetch = (globalThis as unknown as { useFetch: ReturnType<typeof vi.fn> }).useFetch;
		const url = useFetch.mock.calls
			.map(([arg]) => (typeof arg === "function" ? (arg as () => string)() : String(arg)))
			.find((u) => String(u).includes("/api/podcast"));
		expect(String(url)).toContain("page=1");
	});

	it("reads the language filter from the URL and scopes requests and feed links", async () => {
		const wrapper = await mountPodcastPage({ routeQuery: { lang: "en" } });
		const useFetch = (globalThis as unknown as { useFetch: ReturnType<typeof vi.fn> }).useFetch;
		const url = useFetch.mock.calls
			.map(([arg]) => (typeof arg === "function" ? (arg as () => string)() : String(arg)))
			.find((u) => String(u).includes("/api/podcast"));
		expect(String(url)).toContain("language=en");
		expect(wrapper.find('[data-testid="podcast-subscribe"]').attributes("href")).toBe(
			"/rss/podcast.xml?lang=en",
		);
		expect(wrapper.find('[data-testid="podcast-subscribe-json"]').attributes("href")).toBe(
			"/rss/podcast.json?lang=en",
		);
		const enButton = wrapper.findAll("button").find((b) => b.text().trim() === "English");
		expect(enButton?.attributes("aria-pressed")).toBe("true");
	});
});
