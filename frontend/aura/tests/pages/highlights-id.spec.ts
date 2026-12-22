/**
 * /highlights/[id] anonymous share page tests.
 *
 * Covers the public SSR read-only view, 404/not-found state, load failure
 * retry, copy-link feedback, and the SEO noindex split between public and
 * missing highlights.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import PublicHighlightPage from "~/pages/highlights/[id].vue";

const SuspenseWrapper = (PageComponent: typeof PublicHighlightPage) => ({
	components: { PageComponent },
	template:
		"<Suspense>" +
		"<template #default><PageComponent /></template>" +
		"<template #fallback>Loading...</template>" +
		"</Suspense>",
});

let mockHighlightId = "12";
let mockPayload: unknown = null;
let mockReject: unknown = null;
const mockUseSeo = vi.fn();
const mockSetResponseStatus = vi.fn();

vi.mock("~~/api/public/highlights", () => ({
	getPublicHighlight: async () => {
		if (mockReject) throw mockReject;
		return mockPayload;
	},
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
};

const sampleHighlight = {
	id: 12,
	text: "A publicly shared passage.",
	created_at: "2026-12-20T08:00:00Z",
	post: { id: 7, slug: "the-post", title: "The Post" },
	reader: { id: 5, display_name: "Riki", avatar_url: null },
};

beforeEach(() => {
	mockHighlightId = "12";
	mockPayload = sampleHighlight;
	mockReject = null;
	mockUseSeo.mockClear();
	mockSetResponseStatus.mockClear();
	vi.stubGlobal("useRoute", () => ({ params: { id: mockHighlightId } }));
	vi.stubGlobal("setResponseStatus", mockSetResponseStatus);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

async function mountPage() {
	const wrapper = mount(SuspenseWrapper(PublicHighlightPage), { global: { stubs } });
	await flushPromises();
	return wrapper;
}

describe("Public highlight share page", () => {
	it("renders the shared quote, source post, reader, and indexable SEO", async () => {
		const writeText = vi.fn().mockResolvedValue(undefined);
		vi.stubGlobal("navigator", { clipboard: { writeText } });
		const wrapper = await mountPage();

		const quote = wrapper.find('[data-testid="public-highlight-quote"]');
		expect(quote.exists()).toBe(true);
		expect(quote.text()).toContain("A publicly shared passage.");
		expect(wrapper.find('[data-testid="public-highlight-post"]').attributes("href")).toBe(
			"/posts/the-post",
		);
		expect(wrapper.text()).toContain("Riki");

		const seoGetter = mockUseSeo.mock.calls[0]?.[0] as () => Record<string, unknown>;
		const seo = seoGetter();
		expect(seo.path).toBe("/highlights/12");
		expect(seo.noindex).toBeUndefined();

		await wrapper.find('[data-testid="public-highlight-copy"]').trigger("click");
		await flushPromises();
		expect(writeText).toHaveBeenCalledWith(
			new URL("/highlights/12", window.location.origin).toString(),
		);
		expect(wrapper.find('[data-testid="public-highlight-copy"]').text()).toContain(
			"highlights.linkCopied",
		);
	});

	it("renders the not-found state with noindex SEO for private or missing highlights", async () => {
		mockReject = { response: { status: 404 } };
		const wrapper = await mountPage();

		expect(wrapper.find('[data-testid="public-highlight-not-found"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="public-highlight"]').exists()).toBe(false);
		const seoGetter = mockUseSeo.mock.calls[0]?.[0] as () => Record<string, unknown>;
		const seo = seoGetter();
		expect(seo.path).toBe("/highlights/12");
		expect(seo.noindex).toBe(true);
	});

	it("treats an invalid id as not found without fetching", async () => {
		mockHighlightId = "abc";
		const wrapper = await mountPage();
		expect(wrapper.find('[data-testid="public-highlight-not-found"]').exists()).toBe(true);
	});

	it("surfaces a load failure and retries", async () => {
		mockReject = new Error("network");
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("highlights.sharedLoadFailed");
		expect(wrapper.find('[data-testid="public-highlight"]').exists()).toBe(false);

		mockReject = null;
		mockPayload = sampleHighlight;
		const retry = wrapper
			.findAll("button")
			.find((b) => b.text().includes("highlights.sharedRetry"));
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="public-highlight-quote"]').text()).toContain(
			"A publicly shared passage.",
		);
	});
});
