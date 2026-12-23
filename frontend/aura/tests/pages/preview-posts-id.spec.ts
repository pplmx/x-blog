/**
 * Author post-preview page tests.
 *
 * Renders a not-yet-published post's full reader view from the admin detail
 * when an admin token is present.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vite-plus/test";

vi.stubGlobal("definePageMeta", vi.fn());

const { mockFetchPost, mockFetchCategories, mockFetchTags } = vi.hoisted(() => ({
	mockFetchPost: vi.fn(),
	mockFetchCategories: vi.fn(),
	mockFetchTags: vi.fn(),
}));

vi.mock("~~/api/admin/posts", () => ({
	getAdminPost: mockFetchPost,
}));
vi.mock("~~/api/admin/taxonomy", () => ({
	getAdminCategories: mockFetchCategories,
	getAdminTags: mockFetchTags,
}));
vi.mock("~~/composables/useSeo", () => ({ useSeo: vi.fn() }));
vi.mock("~~/composables/useLang", () => ({
	useLang: () => mockUseLang(),
}));

import PreviewPage from "~/pages/preview/posts/[id].vue";
import { mockUseLang } from "../helpers/useLangMock";
import { useSeo } from "~~/composables/useSeo";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: { template: '<a class="nuxt-link-stub"><slot/></a>' },
	MarkdownContent: {
		props: ["content"],
		template: '<div class="markdown-stub">{{ content }}</div>',
	},
};

async function mountPreview() {
	const wrapper = mount(PreviewPage as never, {
		global: { stubs },
	});
	await flushPromises();
	return wrapper;
}

const detail = {
	id: 5,
	title: "Draft Post",
	slug: "draft-post",
	content: "# Heading\n\nbody text",
	excerpt: "preview excerpt",
	published: false,
	pinned: false,
	publish_at: null,
	cover_image: null,
	category_id: 1,
	series_id: null,
	series_order: 0,
	series_title: null,
	series_slug: null,
	tag_ids: [2],
	created_at: "2026-01-01T00:00:00Z",
	updated_at: "2026-01-01T00:00:00Z",
};

function stubRoute(id = "5") {
	vi.stubGlobal("useRoute", () => ({ params: { id } }));
}

describe("Author preview page ", () => {
	it("marks the preview noindex without a canonical URL", async () => {
		vi.mocked(useSeo).mockClear();
		stubRoute("5");
		await mountPreview();
		const first = vi.mocked(useSeo).mock.calls[0]?.[0];
		if (typeof first !== "function") throw new Error("expected reactive SEO options");
		const options = first();
		expect(options.noindex).toBe(true);
		expect(options.canonical).toBe(false);
	});

	it("renders a draft post's title, excerpt and content for an admin", async () => {
		window.localStorage.setItem("admin_token", "admin");
		stubRoute("5");
		mockFetchPost.mockResolvedValue(detail);
		// getAdminCategories/getAdminTags are the imperative $fetch seam — they
		// resolve to the raw arrays, not the useFetch AsyncData shape.
		mockFetchCategories.mockResolvedValue([{ id: 1, name: "AI" }]);
		mockFetchTags.mockResolvedValue([{ id: 2, name: "rust" }]);

		const wrapper = await mountPreview();
		expect(wrapper.text()).toContain("Draft Post");
		expect(wrapper.text()).toContain("preview excerpt");
		expect(wrapper.text()).toContain("Heading");
		expect(wrapper.text()).toContain("AI");
		expect(wrapper.text()).toContain("rust");
		window.localStorage.removeItem("admin_token");
	});

	it("does not fetch or render content without an admin token", async () => {
		window.localStorage.removeItem("admin_token");
		stubRoute("5");
		mockFetchPost.mockClear();

		const wrapper = await mountPreview();
		expect(mockFetchPost).not.toHaveBeenCalled();
		expect(wrapper.text()).not.toContain("Draft Post");
		window.localStorage.removeItem("admin_token");
	});
});
