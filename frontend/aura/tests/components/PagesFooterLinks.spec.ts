/**
 * PagesFooterLinks component tests.
 *
 * The footer's published-page link list: renders a link per published page,
 * and renders nothing (not an error state) when the site has none / the fetch
 * failed — the pages stay reachable by URL either way.
 *
 * The component uses `await usePages()` in <script setup>, so it is mounted
 * inside a <Suspense> boundary.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

async function mountLinks({ pages = null }: { pages?: unknown } = {}) {
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "http://localhost:18888" },
	}));
	vi.stubGlobal("useHead", vi.fn());
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string | null) | { value: string }) => {
			const urlStr =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			if (typeof urlStr === "string" && urlStr.startsWith("/api/pages")) {
				return { data: ref(pages), pending: ref(false), error: ref(null), refresh: vi.fn() };
			}
			return {
				data: ref(null),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			};
		}),
	);

	const { default: FooterLinks } = await import("../../components/PagesFooterLinks.vue");
	const SuspenseWrapper = {
		components: { FooterLinks },
		template:
			"<Suspense>" +
			"<template #default><FooterLinks /></template>" +
			"<template #fallback></template>" +
			"</Suspense>",
	};

	const wrapper = mount(SuspenseWrapper, {
		global: {
			stubs: {
				NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
				Icon: { template: '<svg class="iconstub" :data-icon="icon"></svg>', props: ["icon"] },
			},
		},
	});
	await flushPromises();
	return wrapper;
}

describe("PagesFooterLinks", () => {
	afterEach(() => {
		Object.defineProperty(window.navigator, "language", { value: "zh-CN", configurable: true });
		vi.unstubAllGlobals();
	});

	it("renders a link per published page", async () => {
		const wrapper = await mountLinks({
			pages: [{ slug: "privacy", title: "Privacy Policy" }],
		});
		expect(wrapper.text()).toContain("Privacy Policy");
		const link = wrapper.find('a[href="/pages/privacy"]');
		expect(link.exists()).toBe(true);
	});

	it("renders only the active language variant without drafts", async () => {
		Object.defineProperty(window.navigator, "language", { value: "en-US", configurable: true });
		const wrapper = await mountLinks({
			pages: [
				{ slug: "privacy-zh", title: "隐私政策", language: "zh", published: true },
				{ slug: "privacy-en", title: "Privacy Policy", language: "en", published: true },
				{ slug: "draft-en", title: "Draft", language: "en", published: false },
			],
		});
		expect(wrapper.find('a[href="/pages/privacy-en"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/pages/privacy-zh"]').exists()).toBe(false);
		expect(wrapper.find('a[href="/pages/draft-en"]').exists()).toBe(false);
		expect(wrapper.find('a[href="/pages/privacy-en"]').attributes("hreflang")).toBe("en");
	});

	it("renders the Chinese variant and label when the UI locale is Chinese", async () => {
		Object.defineProperty(window.navigator, "language", { value: "zh-CN", configurable: true });
		const wrapper = await mountLinks({
			pages: [
				{ slug: "privacy-zh", title: "隐私政策", language: "zh", published: true },
				{ slug: "privacy-en", title: "Privacy Policy", language: "en", published: true },
			],
		});
		expect(wrapper.find('a[href="/pages/privacy-zh"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/pages/privacy-en"]').exists()).toBe(false);
	});

	it("renders nothing when there are no published pages", async () => {
		const wrapper = await mountLinks({ pages: [] });
		expect(wrapper.text()).toBe("");
	});
});
