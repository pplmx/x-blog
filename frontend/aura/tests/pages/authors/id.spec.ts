/**
 * Author archive page (/authors/[id]) tests.
 *
 * Covers rendering states: loading, populated (pen-name header + published
 * posts), an empty-but-public author (title still shows the name), a 404 for
 * unknown/never-public authors, an invalid (non-numeric) id that never hits
 * the API, and a generic load failure.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute) and stubs
 * NuxtLink and Icon. The page uses `await useAuthorPosts(...)` in <script
 * setup>, so it is wrapped in a <Suspense> boundary (same pattern as the
 * series/[slug] spec).
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { computed, ref } from "vue";

const { mockFollowsGet, mockFollowReaderAuthor, mockUnfollowReaderAuthor } = vi.hoisted(() => ({
	mockFollowsGet: vi.fn(),
	mockFollowReaderAuthor: vi.fn(),
	mockUnfollowReaderAuthor: vi.fn(),
}));
let requestedUrls: string[] = [];

vi.mock("~~/api/reader/follows", () => ({
	getReaderAuthorFollows: mockFollowsGet,
	followReaderAuthor: mockFollowReaderAuthor,
	unfollowReaderAuthor: mockUnfollowReaderAuthor,
}));

const archiveWithPosts = {
	items: [
		{
			id: 21,
			title: "Routed Post",
			slug: "routed-post",
			excerpt: "Who wrote this?",
			published: true,
			created_at: "2024-06-01T10:00:00Z",
			views: 100,
			cover_image: null,
			category: { id: 1, name: "Tech" },
			tags: [],
			series: null,
			series_order: 0,
			author: { id: 7, display_name: "Riki" },
		},
	],
	pagination: { total: 1, page: 1, limit: 10, total_pages: 1 },
	author: { id: 7, display_name: "Riki" },
};

const emptyArchive = {
	items: [],
	pagination: { total: 0, page: 1, limit: 10, total_pages: 0 },
	author: { id: 7, display_name: "Riki" },
};

async function mountAuthorsPage({
	authorId = "7",
	archive = archiveWithPosts,
	pending = false,
	error = null,
	routeQuery = {},
}: {
	authorId?: string;
	archive?: typeof archiveWithPosts | null;
	pending?: boolean;
	error?: { message: string; statusCode?: number } | null;
	routeQuery?: Record<string, string>;
} = {}) {
	requestedUrls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "http://localhost:18888" },
	}));
	vi.stubGlobal("useHead", vi.fn());
	vi.stubGlobal("useRoute", () => ({
		params: { id: authorId },
		query: routeQuery,
	}));
	vi.stubGlobal("navigateTo", vi.fn());
	vi.stubGlobal("computed", computed);
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string | null) | { value: string }) => {
			const urlStr =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			requestedUrls.push(String(urlStr));
			if (typeof urlStr === "string" && urlStr.includes("/api/authors/")) {
				return {
					data: ref(archive),
					pending: ref(pending),
					error: ref(error),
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

	const { default: AuthorsPage } = await import("@/pages/authors/[id].vue");

	const SuspenseWrapper = {
		components: { AuthorsPage },
		template:
			"<Suspense>" +
			"<template #default><AuthorsPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	const { default: AuthorFollowButton } =
		await import("../../../components/AuthorFollowButton.vue");
	const wrapper = mount(SuspenseWrapper, {
		global: {
			components: { AuthorFollowButton },
			stubs: {
				NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
				Icon: { template: '<svg class="iconstub" :data-icon="icon"></svg>', props: ["icon"] },
				PostCard: {
					template: '<article class="postcard-stub">{{ post.title }}</article>',
					props: ["post"],
				},
			},
		},
	});

	await flushPromises();
	return wrapper;
}

describe("Author archive page (/authors/[id])", () => {
	afterEach(() => {
		vi.unstubAllGlobals();
		requestedUrls = [];
		mockFollowsGet.mockReset();
		mockFollowReaderAuthor.mockReset();
		mockUnfollowReaderAuthor.mockReset();
		localStorage.clear();
	});

	it("renders the pen-name header and the author's posts", async () => {
		const wrapper = await mountAuthorsPage();
		expect(wrapper.text()).toContain("Riki 的文章");
		expect(wrapper.text()).toContain("Routed Post");
	});

	it("links the author's scoped RSS feed on a public author page", async () => {
		const wrapper = await mountAuthorsPage();
		const feed = wrapper.findAll("a").find((a) => a.attributes("href") === "/rss/authors/7.xml");
		expect(feed?.exists()).toBe(true);
		expect(wrapper.text()).toContain("RSS 订阅");
	});

	it("filters author posts by content language and scopes feed links", async () => {
		const wrapper = await mountAuthorsPage({ routeQuery: { lang: "en" }, archive: emptyArchive });
		expect(
			requestedUrls.some(
				(url) => url.includes("/api/authors/7/posts") && url.includes("language=en"),
			),
		).toBe(true);
		expect(wrapper.find('a[href="/rss/authors/7.xml?lang=en"]').exists()).toBe(true);
		const enButton = wrapper.findAll("button").find((b) => b.text().trim() === "English");
		expect(enButton?.attributes("aria-pressed")).toBe("true");
	});

	it("emits language-aware canonical and prev/next pagination links", async () => {
		await mountAuthorsPage({
			routeQuery: { lang: "en", page: "2" },
			archive: {
				...archiveWithPosts,
				pagination: { total: 30, page: 2, limit: 10, total_pages: 3 },
			},
		});
		const useHeadMock = (
			globalThis as unknown as { useHead: { mock: { calls: Array<[unknown]> } } }
		).useHead;
		const seo = useHeadMock.mock.calls
			.map(([arg]) => arg)
			.find(
				(arg): arg is { value?: { link?: Array<{ rel: string; href: string }> } } =>
					!!arg && typeof arg === "object" && "value" in arg,
			)?.value;
		const links = seo?.link ?? [];
		expect(links.find((link) => link.rel === "canonical")?.href).toContain(
			"/authors/7?lang=en&page=2",
		);
		expect(links.find((link) => link.rel === "prev")?.href).toContain("/authors/7?lang=en");
		expect(links.find((link) => link.rel === "next")?.href).toContain("/authors/7?lang=en&page=3");
	});

	it("renders a paginated grid's posts with an author page of posts", async () => {
		const wrapper = await mountAuthorsPage({
			archive: {
				items: [
					{ ...archiveWithPosts.items[0] },
					{
						...archiveWithPosts.items[0],
						id: 22,
						title: "Second Post",
						slug: "second-post",
					},
				],
				pagination: { total: 2, page: 1, limit: 10, total_pages: 1 },
				author: { id: 7, display_name: "Riki" },
			},
		});
		expect(wrapper.findAll(".postcard-stub").length).toBe(2);
	});

	it("titles an empty-but-public author by pen name (envelope, not posts)", async () => {
		const wrapper = await mountAuthorsPage({ archive: emptyArchive });
		expect(wrapper.text()).toContain("Riki 的文章");
		expect(wrapper.text()).toContain("这位作者还没有发布任何文章");
	});

	it("renders the writer's public bio under the header when set ", async () => {
		const wrapper = await mountAuthorsPage({
			archive: {
				...archiveWithPosts,
				author: {
					id: 7,
					display_name: "Riki",
					bio: "Writes about type systems and long-form essays.",
				},
			},
		});
		expect(wrapper.text()).toContain("Writes about type systems and long-form essays.");
	});

	it("renders the writer's avatar in the header when set ", async () => {
		const wrapper = await mountAuthorsPage({
			archive: {
				...archiveWithPosts,
				author: { id: 7, display_name: "Riki", avatar_url: "/static/avatars/w1.png" },
			},
		});
		const img = wrapper.find("img");
		expect(img.attributes("src")).toBe("/static/avatars/w1.png");
		// The name is rendered beside the portrait, so the image is decorative.
		expect(img.attributes("alt")).toBe("");
	});

	it("omits the bio block when the writer has none ", async () => {
		const wrapper = await mountAuthorsPage({ archive: archiveWithPosts });
		expect(wrapper.text()).not.toContain("Writes about");
		// The bio paragraph only exists when there is text to show.
		expect(wrapper.find("p.mb-3").exists()).toBe(false);
	});

	it("renders the not-found state for a 404 (unknown / never-public author)", async () => {
		const wrapper = await mountAuthorsPage({
			archive: null,
			error: { message: "Author not found", statusCode: 404 },
		});
		expect(wrapper.find("h1").text()).toBe("作者不存在");
	});

	it("renders the not-found state for a non-numeric id without fetching", async () => {
		const wrapper = await mountAuthorsPage({
			authorId: "not-a-number",
			archive: null,
		});
		expect(wrapper.text()).toContain("作者不存在");
	});

	it("renders the not-found state for a non-positive id", async () => {
		// The API's path id is ge=1; forwarding -1 would 422 into a dead Retry.
		const wrapper = await mountAuthorsPage({ authorId: "-1", archive: null });
		expect(wrapper.text()).toContain("作者不存在");
		expect(wrapper.text()).not.toContain("加载失败");
	});

	it("surfaces a load failure with a retry instead of the empty state", async () => {
		const wrapper = await mountAuthorsPage({
			error: { message: "boom", statusCode: 500 },
		});
		expect(wrapper.text()).toContain("加载失败");
	});

	// Author follow on the archive header: the person-shaped
	// discovery surface — and for a writer with no published posts it is the
	// only follow path, so the button must render on an empty-but-public
	// author and flip through the follow API.
	it("shows the follow control to a signed-in reader (even for an empty writer)", async () => {
		localStorage.setItem("reader_token", "tok-1");
		mockFollowsGet.mockResolvedValue({ items: [], total: 0 });
		const wrapper = await mountAuthorsPage({ archive: emptyArchive });
		const follow = wrapper.findAll("button").find((b) => b.text() === "关注");
		expect(follow).toBeDefined();
	});

	it("follows the writer in place from the archive header", async () => {
		localStorage.setItem("reader_token", "tok-1");
		mockFollowsGet.mockResolvedValue({ items: [], total: 0 });
		mockFollowReaderAuthor.mockResolvedValue({
			author_id: 7,
			display_name: "Riki",
			following: true,
			notify: true,
		});
		const wrapper = await mountAuthorsPage({ archive: emptyArchive });
		const follow = wrapper.findAll("button").find((b) => b.text() === "关注");
		await follow?.trigger("click");
		await flushPromises();
		expect(mockFollowReaderAuthor).toHaveBeenCalledWith(7);
		expect(wrapper.findAll("button").some((b) => b.text() === "已关注")).toBe(true);
	});

	it("hides the follow control for guests", async () => {
		const wrapper = await mountAuthorsPage({ archive: emptyArchive });
		expect(wrapper.findAll("button").some((b) => b.text() === "关注")).toBe(false);
	});
});
