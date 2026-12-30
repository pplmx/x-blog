/**
 * Public static page (/pages/{slug}) tests.
 *
 * Covers rendering states: loading, a published page (title + markdown body +
 * updated date), a genuine 404 (unpublished/unknown — the public surface is
 * no-oracle), and a load failure with retry.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig) and stubs NuxtLink,
 * Icon and MarkdownContent. The page uses `await usePage()` in <script setup>,
 * so it is wrapped in a <Suspense> boundary.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

interface HeadInput {
	title?: string;
	meta?: Array<{ name?: string; property?: string; content?: string }>;
	link?: Array<{ rel?: string; href?: string; hreflang?: string; type?: string }>;
	script?: Array<{ type?: string; textContent?: string }>;
}

function unwrapHeadArg(arg: unknown): HeadInput {
	if (typeof arg === "function") return (arg as () => HeadInput)();
	if (arg && typeof arg === "object" && "value" in arg) {
		const value = arg.value;
		return value && typeof value === "object" ? (value as HeadInput) : {};
	}
	return arg && typeof arg === "object" ? (arg as HeadInput) : {};
}

const mockPage = {
	slug: "privacy",
	title: "Privacy Policy",
	language: "zh",
	translations: [] as Array<{ language: string; slug: string; title: string }>,
	content: "## Data we collect\n\nNothing.",
	updated_at: "2026-09-15T06:00:00",
};

async function mountPage({
	page = mockPage,
	pending = false,
	error = null,
	slug = "privacy",
	siteInfo = { default_post_language: "zh" },
	useHeadImpl = vi.fn(),
}: {
	page?: typeof mockPage | null;
	pending?: boolean;
	error?: { statusCode?: number; message?: string } | null;
	slug?: string;
	siteInfo?: { default_post_language: string } | null;
	useHeadImpl?: (input: unknown) => void;
} = {}) {
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "http://localhost:18888" },
	}));
	vi.stubGlobal("useHead", useHeadImpl);
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string | (() => string | null) | { value: string }) => {
			const urlStr =
				typeof url === "function" ? url() : typeof url === "string" ? url : (url.value ?? "");
			if (typeof urlStr === "string" && urlStr === `/api/pages/${slug}`) {
				return {
					data: ref(page),
					pending: ref(pending),
					error: ref(error),
					refresh: vi.fn(),
				};
			}
			if (typeof urlStr === "string" && urlStr === "/api/site") {
				return {
					data: ref(siteInfo),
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

	// `await usePage()` in <script setup> => Suspense boundary.
	const { default: PageView } = await import("@/pages/pages/[slug].vue");
	const route = { params: { slug } };
	vi.stubGlobal("useRoute", () => route);

	const SuspenseWrapper = {
		components: { PageView },
		template:
			"<Suspense>" +
			"<template #default><PageView /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	const wrapper = mount(SuspenseWrapper, {
		global: {
			stubs: {
				NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
				Icon: { template: '<svg class="iconstub" :data-icon="icon"></svg>', props: ["icon"] },
				MarkdownContent: {
					template: '<div class="markdown-stub">{{ content }}</div>',
					props: ["content"],
				},
			},
		},
	});

	await flushPromises();
	return wrapper;
}

describe("Public static page (/pages/{slug})", () => {
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("renders a published page's title, markdown body and updated date", async () => {
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("Privacy Policy");
		expect(wrapper.text()).toContain("## Data we collect");
		expect(wrapper.text()).toContain("最后更新于");
	});

	it("renders the not-found state for an unknown/unpublished page (no-oracle)", async () => {
		const wrapper = await mountPage({
			page: null,
			error: { statusCode: 404, message: "Page not found" },
			slug: "never-existed",
		});
		expect(wrapper.find("h1").text()).toBe("这个页面不存在");
		expect(wrapper.text()).toContain("这个页面不存在");
	});

	it("surfaces a load failure with retry instead of an empty page", async () => {
		const wrapper = await mountPage({
			page: null,
			error: { message: "boom" },
		});
		expect(wrapper.text()).toContain("加载失败");
	});

	it("marks page content with its language and renders a published language switcher", async () => {
		const wrapper = await mountPage({
			page: {
				...mockPage,
				language: "zh",
				translations: [{ language: "en", slug: "privacy-en", title: "Privacy Policy" }],
			},
		});
		expect(wrapper.find("h1").attributes("lang")).toBe("zh");
		expect(wrapper.text()).toContain("中文");
		const translationLink = wrapper
			.findAll("a")
			.find((a) => a.attributes("href") === "/pages/privacy-en");
		expect(translationLink).toBeDefined();
		expect(translationLink?.text()).toContain("English");
		expect(translationLink?.attributes("hreflang")).toBe("en");
	});

	it("hides the language switcher when the page has no published translations", async () => {
		const wrapper = await mountPage();
		expect(wrapper.text()).not.toContain("English");
		expect(wrapper.findAll("a").some((a) => a.attributes("href") === "/pages/privacy-en")).toBe(
			false,
		);
	});

	it("emits canonical, hreflang alternates, x-default and OG locales for a paired page", async () => {
		const useHeadSpy = vi.fn();
		await mountPage({
			page: {
				...mockPage,
				slug: "privacy-en",
				language: "en",
				translations: [{ language: "zh", slug: "privacy-zh", title: "隐私政策" }],
			},
			siteInfo: { default_post_language: "zh" },
			useHeadImpl: useHeadSpy,
		});

		const heads = useHeadSpy.mock.calls.map(([arg]) => unwrapHeadArg(arg));
		const seoHead = heads.find(
			(head) =>
				Array.isArray(head?.meta) &&
				head.meta.some((meta: { property?: string }) => meta.property === "og:title"),
		);
		expect(seoHead).toBeDefined();
		const canonical = seoHead.link.find((l: { rel?: string }) => l.rel === "canonical");
		expect(canonical?.href).toBe("http://localhost:3000/pages/privacy-en");
		const alternates = seoHead.link
			.filter((l: { rel?: string }) => l.rel === "alternate")
			.map((l: { hreflang: string; href: string }) => ({
				hreflang: l.hreflang,
				href: l.href,
			}));
		expect(alternates).toEqual([
			{ hreflang: "en", href: "http://localhost:3000/pages/privacy-en" },
			{ hreflang: "zh", href: "http://localhost:3000/pages/privacy-zh" },
			{ hreflang: "x-default", href: "http://localhost:3000/pages/privacy-zh" },
		]);
		const ogLocale = seoHead.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("en_US");
		const ogAlternate = seoHead.meta.find(
			(m: { property?: string }) => m.property === "og:locale:alternate",
		);
		expect(ogAlternate?.content).toBe("zh_CN");
	});

	it("emits no alternate links for an unpaired page", async () => {
		const useHeadSpy = vi.fn();
		await mountPage({ useHeadImpl: useHeadSpy });
		const heads = useHeadSpy.mock.calls.map(([arg]) => unwrapHeadArg(arg));
		const seoHead = heads.find(
			(head) =>
				Array.isArray(head?.meta) &&
				head.meta.some((meta: { property?: string }) => meta.property === "og:title"),
		);
		expect(seoHead).toBeDefined();
		expect(seoHead.link.some((l: { rel?: string }) => l.rel === "alternate")).toBe(false);
	});
});
