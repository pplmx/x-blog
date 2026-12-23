/**
 * SEO composable tests
 *
 * Tests the pure builder functions (buildCanonicalUrl, buildAbsoluteImageUrl,
 * buildCanonicalLink, buildArticleJsonLd, buildSiteJsonLd) and the
 * Nuxt-dependent composables (useSiteUrl, useSeo).
 *
 * The pure functions are tested without any stubs.
 * The composables use vi.stubGlobal to mock useRuntimeConfig and useHead.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { buildSiteJsonLd } from "~~/composables/seo-jsonld.ts";
import { useLang } from "~~/composables/useLang.ts";
import {
	buildAbsoluteImageUrl,
	buildArticleJsonLd,
	buildBreadcrumbJsonLd,
	buildCanonicalLink,
	buildCanonicalUrl,
	buildOgImageUrl,
	DEFAULT_SITE_URL,
	siteConfig,
	usePageSeo,
	usePostSeo,
	useSeo,
	useSiteUrl,
} from "~~/composables/useSeo.ts";

// ─── Mock post data (matches SeoPostData interface) ──────────────────

const mockPost = {
	id: 1,
	title: "Test Article Post",
	slug: "test-article-post",
	excerpt: "This is a test excerpt for the article.",
	created_at: "2024-01-15T10:30:00Z",
	updated_at: "2024-01-15T10:30:00Z",
	cover_image: "https://example.com/cover.jpg",
	category: { id: 1, name: "Tech" },
	tags: [
		{ id: 1, name: "React" },
		{ id: 2, name: "TypeScript" },
	],
};

const mockPostNoCover = {
	id: 2,
	title: "Post Without Cover",
	slug: "post-without-cover",
	excerpt: null,
	created_at: "2024-02-20T14:00:00Z",
	updated_at: "2024-02-21T09:00:00Z",
	cover_image: null,
	category: null,
	tags: [],
};

// ─── Pure builders ───────────────────────────────────────────────────

describe("buildCanonicalUrl", () => {
	it("builds a canonical URL with the site URL and path", () => {
		expect(buildCanonicalUrl("/posts/my-post", "https://example.com")).toBe(
			"https://example.com/posts/my-post",
		);
	});

	it("adds a leading slash if the path lacks one", () => {
		expect(buildCanonicalUrl("posts/my-post", "https://example.com")).toBe(
			"https://example.com/posts/my-post",
		);
	});

	it("strips trailing slash (except for root path)", () => {
		expect(buildCanonicalUrl("/posts/my-post/", "https://example.com")).toBe(
			"https://example.com/posts/my-post",
		);
		expect(buildCanonicalUrl("/", "https://example.com")).toBe("https://example.com/");
	});

	it("strips trailing slashes from the configured site URL", () => {
		expect(buildCanonicalUrl("/posts/my-post", "https://example.com/")).toBe(
			"https://example.com/posts/my-post",
		);
		expect(buildCanonicalUrl("/posts/my-post", "https://example.com///")).toBe(
			"https://example.com/posts/my-post",
		);
		expect(buildCanonicalUrl("/", "https://example.com/")).toBe("https://example.com/");
		expect(buildCanonicalUrl("/posts/my-post", "https://example.com/blog/")).toBe(
			"https://example.com/blog/posts/my-post",
		);
	});

	it("uses DEFAULT_SITE_URL when siteUrl is not provided", () => {
		expect(buildCanonicalUrl("/about")).toBe(`${DEFAULT_SITE_URL}/about`);
	});

	it("uses DEFAULT_SITE_URL when siteUrl is empty", () => {
		expect(buildCanonicalUrl("/about", "")).toBe(`${DEFAULT_SITE_URL}/about`);
	});
});

describe("buildAbsoluteImageUrl", () => {
	it("returns absolute URLs unchanged", () => {
		expect(buildAbsoluteImageUrl("https://example.com/cover.jpg", "https://site.com")).toBe(
			"https://example.com/cover.jpg",
		);
	});

	it("resolves relative URLs against the site URL", () => {
		expect(buildAbsoluteImageUrl("/logo.png", "https://site.com")).toBe(
			"https://site.com/logo.png",
		);
	});

	it("adds a leading slash to bare relative paths", () => {
		expect(buildAbsoluteImageUrl("logo.png", "https://site.com")).toBe("https://site.com/logo.png");
	});

	it("returns empty string for empty input", () => {
		expect(buildAbsoluteImageUrl("", "https://site.com")).toBe("");
	});

	it("uses DEFAULT_SITE_URL when siteUrl is not provided", () => {
		expect(buildAbsoluteImageUrl("/logo.png")).toBe(`${DEFAULT_SITE_URL}/logo.png`);
	});
});

describe("buildCanonicalLink", () => {
	it("returns a link object with rel and href", () => {
		expect(buildCanonicalLink("https://example.com/posts/my-post")).toEqual({
			rel: "canonical",
			href: "https://example.com/posts/my-post",
		});
	});
});

describe("buildOgImageUrl", () => {
	it("builds an OG image URL with the title encoded", () => {
		expect(buildOgImageUrl("Test Post", "https://example.com")).toBe(
			"https://example.com/api/og?title=Test%20Post",
		);
	});

	it("encodes Chinese characters properly", () => {
		expect(buildOgImageUrl("测试文章", "https://example.com")).toBe(
			"https://example.com/api/og?title=%E6%B5%8B%E8%AF%95%E6%96%87%E7%AB%A0",
		);
	});

	it("uses DEFAULT_SITE_URL when siteUrl is not provided", () => {
		expect(buildOgImageUrl("Test Post")).toBe(`${DEFAULT_SITE_URL}/api/og?title=Test%20Post`);
	});
});

describe("buildArticleJsonLd", () => {
	const options = {
		url: "https://example.com/posts/test-article-post",
		siteName: "X-Blog",
		locale: "zh_CN",
		siteUrl: "https://example.com",
	};

	it("produces BlogPosting JSON-LD with all required fields", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);

		expect(jsonLd["@context"]).toBe("https://schema.org");
		expect(jsonLd["@type"]).toBe("BlogPosting");
		expect(jsonLd.headline).toBe("Test Article Post");
		expect(jsonLd.description).toBe("This is a test excerpt for the article.");
		expect(jsonLd.image).toBe("https://example.com/cover.jpg");
		expect(jsonLd.datePublished).toBe("2024-01-15T10:30:00Z");
		expect(jsonLd.dateModified).toBe("2024-01-15T10:30:00Z");
	});

	it("includes author and publisher with Person/Organization type", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);

		expect(jsonLd.author).toEqual({
			"@type": "Person",
			name: "X-Blog",
		});
		expect(jsonLd.publisher).toEqual({
			"@type": "Organization",
			name: "X-Blog",
			logo: {
				"@type": "ImageObject",
				url: buildAbsoluteImageUrl(siteConfig.image, options.siteUrl),
			},
		});
	});

	it("absolutizes relative cover images against the production site URL", () => {
		const relativePost = { ...mockPost, cover_image: "/static/uploads/2024/07/cover.jpg" };
		const jsonLd = buildArticleJsonLd(relativePost, options);

		expect(jsonLd.image).toBe("https://example.com/static/uploads/2024/07/cover.jpg");
	});

	it("includes mainEntityOfPage with the provided URL", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);

		expect(jsonLd.mainEntityOfPage).toEqual({
			"@type": "WebPage",
			"@id": "https://example.com/posts/test-article-post",
		});
	});

	it("includes articleSection from the post category", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);
		expect(jsonLd.articleSection).toBe("Tech");
	});

	it("uses 'Blog' as articleSection when category is null", () => {
		const jsonLd = buildArticleJsonLd(mockPostNoCover, options);
		expect(jsonLd.articleSection).toBe("Blog");
	});

	it("joins tag names as keywords", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);
		expect(jsonLd.keywords).toBe("React, TypeScript");
	});

	it("handles null excerpt gracefully", () => {
		const jsonLd = buildArticleJsonLd(mockPostNoCover, options);
		expect(jsonLd.description).toBe("");
	});

	it("prefers publish_at over created_at when computing datePublished", () => {
		const scheduled = { ...mockPost, publish_at: "2024-03-01T10:00:00Z" };
		const jsonLd = buildArticleJsonLd(scheduled, options);
		expect(jsonLd.datePublished).toBe("2024-03-01T10:00:00Z");
	});

	it("defaults datePublished to created_at when publish_at is absent", () => {
		const jsonLd = buildArticleJsonLd(mockPost, options);
		expect(jsonLd.datePublished).toBe(mockPost.created_at);
	});

	it("appends Z to naive-UTC dates (schema.org needs an explicit instant)", () => {
		// The backend serializes naive UTC bare; without the suffix a
		// crawler in UTC+8 would render a late-UTC-day post a full day early.
		const naive = {
			...mockPost,
			created_at: "2024-01-15T23:30:00",
			updated_at: "2024-01-16T00:10:00",
		};
		const jsonLd = buildArticleJsonLd(naive, options);
		expect(jsonLd.datePublished).toBe("2024-01-15T23:30:00Z");
		expect(jsonLd.dateModified).toBe("2024-01-16T00:10:00Z");
	});

	it("handles null cover_image (image is undefined)", () => {
		const jsonLd = buildArticleJsonLd(mockPostNoCover, options);
		expect(jsonLd.image).toBeUndefined();
	});

	it("handles empty tags array", () => {
		const jsonLd = buildArticleJsonLd(mockPostNoCover, options);
		expect(jsonLd.keywords).toBe("");
	});
});

describe("buildBreadcrumbJsonLd", () => {
	it("numbers crumbs from 1 and keeps their order", () => {
		const jsonLd = buildBreadcrumbJsonLd([
			{ name: "Home", url: "https://example.com/" },
			{ name: "Tech", url: "https://example.com/categories?category_id=1" },
			{ name: "Post", url: "https://example.com/posts/post" },
		]);
		expect(jsonLd["@context"]).toBe("https://schema.org");
		expect(jsonLd["@type"]).toBe("BreadcrumbList");
		expect(jsonLd.itemListElement).toEqual([
			{ "@type": "ListItem", position: 1, name: "Home", item: "https://example.com/" },
			{
				"@type": "ListItem",
				position: 2,
				name: "Tech",
				item: "https://example.com/categories?category_id=1",
			},
			{ "@type": "ListItem", position: 3, name: "Post", item: "https://example.com/posts/post" },
		]);
	});
});

describe("buildSiteJsonLd", () => {
	it("produces WebSite JSON-LD with name, description, and url", () => {
		const jsonLd = buildSiteJsonLd({
			url: "https://example.com",
			siteName: "X-Blog",
			description: "A modern blog system.",
		});

		expect(jsonLd["@context"]).toBe("https://schema.org");
		expect(jsonLd["@type"]).toBe("WebSite");
		expect(jsonLd.name).toBe("X-Blog");
		expect(jsonLd.description).toBe("A modern blog system.");
		expect(jsonLd.url).toBe("https://example.com");
	});

	it("includes publisher Organization", () => {
		const jsonLd = buildSiteJsonLd({
			url: "https://example.com",
			siteName: "X-Blog",
			description: "A blog.",
		});

		expect(jsonLd.publisher).toEqual({
			"@type": "Organization",
			name: "X-Blog",
		});
	});
});

describe("siteConfig", () => {
	it("exposes the site name", () => {
		expect(siteConfig.name).toBe("X-Blog");
	});

	it("exposes the site title", () => {
		expect(siteConfig.title).toBe("X-Blog — 一个现代化的技术博客系统");
	});

	it("exposes the locale as zh_CN", () => {
		expect(siteConfig.locale).toBe("zh_CN");
	});

	it("exposes the twitter handle", () => {
		expect(siteConfig.twitterHandle).toBe("@x_blog");
	});

	it("exposes a default OG image endpoint", () => {
		expect(siteConfig.image).toBe("/api/og?title=X-Blog");
	});
});

// ─── Composables (use Nuxt) ──────────────────────────────────────────

describe("useSiteUrl composable", () => {
	beforeEach(() => {
		vi.stubGlobal("useRuntimeConfig", () => ({
			public: {
				siteUrl: "https://my-blog.com",
			},
		}));
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("returns the siteUrl from runtime config", () => {
		expect(useSiteUrl()).toBe("https://my-blog.com");
	});

	it("falls back to DEFAULT_SITE_URL when siteUrl is missing", () => {
		vi.stubGlobal("useRuntimeConfig", () => ({
			public: {},
		}));
		expect(useSiteUrl()).toBe(DEFAULT_SITE_URL);
	});

	it("falls back to DEFAULT_SITE_URL when siteUrl is empty", () => {
		vi.stubGlobal("useRuntimeConfig", () => ({
			public: { siteUrl: "" },
		}));
		expect(useSiteUrl()).toBe(DEFAULT_SITE_URL);
	});
});

describe("useSeo composable", () => {
	let useHeadSpy: ReturnType<typeof vi.fn>;

	beforeEach(() => {
		useHeadSpy = vi.fn();
		vi.stubGlobal("useHead", useHeadSpy);

		vi.stubGlobal("useRuntimeConfig", () => ({
			public: {
				siteUrl: "https://my-blog.com",
			},
		}));
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("calls useHead with title and meta array", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		expect(useHeadSpy).toHaveBeenCalledTimes(1);
		const callArg = useHeadSpy.mock.calls[0][0];
		expect(callArg.title).toBe("My Page");
		expect(Array.isArray(callArg.meta)).toBe(true);
	});

	it("includes a description meta tag", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const desc = callArg.meta.find((m: { name?: string }) => m.name === "description");
		expect(desc?.content).toBe("A description.");
	});

	it("falls back to siteConfig description when not provided", () => {
		useSeo({
			title: "My Page",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const desc = callArg.meta.find((m: { name?: string }) => m.name === "description");
		expect(desc?.content).toBe(siteConfig.description);
	});

	it("includes OpenGraph tags with property attribute", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogTitle = callArg.meta.find((m: { property?: string }) => m.property === "og:title");
		expect(ogTitle?.content).toBe("My Page");

		const ogType = callArg.meta.find((m: { property?: string }) => m.property === "og:type");
		expect(ogType?.content).toBe("website");

		const ogSiteName = callArg.meta.find(
			(m: { property?: string }) => m.property === "og:site_name",
		);
		expect(ogSiteName?.content).toBe("X-Blog");

		const ogImage = callArg.meta.find((m: { property?: string }) => m.property === "og:image");
		expect(ogImage?.content).toBe("https://my-blog.com/api/og?title=X-Blog");

		const ogImageAlt = callArg.meta.find(
			(m: { property?: string }) => m.property === "og:image:alt",
		);
		expect(ogImageAlt?.content).toBe("My Page");

		const ogUrl = callArg.meta.find((m: { property?: string }) => m.property === "og:url");
		expect(ogUrl?.content).toBe("https://my-blog.com/my-page");

		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("zh_CN");
	});

	it("honors the page's active UI locale for og:locale ", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
			locale: "en",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("en_US");
		const keywords = callArg.meta.find((m: { name?: string }) => m.name === "keywords");
		// The default keywords follow the locale too — no Chinese meta on an
		// English share.
		expect(keywords?.content).not.toContain("技术博客");
	});

	it("includes Twitter Card tags", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const twitterCard = callArg.meta.find((m: { name?: string }) => m.name === "twitter:card");
		expect(twitterCard?.content).toBe("summary_large_image");

		const twitterTitle = callArg.meta.find((m: { name?: string }) => m.name === "twitter:title");
		expect(twitterTitle?.content).toBe("My Page");

		const twitterImage = callArg.meta.find((m: { name?: string }) => m.name === "twitter:image");
		expect(twitterImage?.content).toBe("https://my-blog.com/api/og?title=X-Blog");

		const twitterAlt = callArg.meta.find((m: { name?: string }) => m.name === "twitter:image:alt");
		expect(twitterAlt?.content).toBe("My Page");

		const twitterSite = callArg.meta.find((m: { name?: string }) => m.name === "twitter:site");
		expect(twitterSite?.content).toBe(siteConfig.twitterHandle);
	});

	it("includes a canonical link tag", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const canonical = callArg.link.find((l: { rel?: string }) => l.rel === "canonical");
		expect(canonical?.href).toBe("https://my-blog.com/my-page");
	});

	it("includes keywords meta tag with provided tags", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
			tags: ["React", "Vue"],
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const keywords = callArg.meta.find((m: { name?: string }) => m.name === "keywords");
		expect(keywords?.content).toBe("React, Vue");
	});

	it("includes default keywords when no tags provided", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const keywords = callArg.meta.find((m: { name?: string }) => m.name === "keywords");
		expect(keywords?.content).toBe("X-Blog, 技术博客, FastAPI, Nuxt");
	});

	it("omits canonical and og:url when canonical is disabled", () => {
		useSeo({
			title: "Preview",
			description: "Draft preview.",
			noindex: true,
			canonical: false,
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		expect(callArg.link.some((l: { rel?: string }) => l.rel === "canonical")).toBe(false);
		expect(callArg.meta.some((m: { property?: string }) => m.property === "og:url")).toBe(false);
	});

	it("defaults og:locale from the active UI locale when omitted", () => {
		// Nuxt's useState/cookie make useLang a shared singleton; provide the
		// same shape here so useSeo observes the locale set by the caller.
		const locale = ref<"zh" | "en">("zh");
		vi.stubGlobal("useState", () => locale);
		vi.stubGlobal("useCookie", () => ({ value: null }));
		const { setLocale } = useLang();
		setLocale("en");
		try {
			useSeo({ title: "About", path: "/about" });

			const callArg = useHeadSpy.mock.calls[0][0];
			const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
			expect(ogLocale?.content).toBe("en_US");
		} finally {
			setLocale("zh");
			vi.unstubAllGlobals();
			vi.stubGlobal("useHead", useHeadSpy);
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { siteUrl: "https://my-blog.com" },
			}));
		}
	});

	it("includes noindex robots meta when noindex is true", () => {
		useSeo({
			title: "Search",
			description: "Search results.",
			path: "/search",
			noindex: true,
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const robots = callArg.meta.find((m: { name?: string }) => m.name === "robots");
		expect(robots?.content).toBe("noindex, follow");
	});

	it("does NOT include robots meta when noindex is false", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const robots = callArg.meta.find((m: { name?: string }) => m.name === "robots");
		expect(robots).toBeUndefined();
	});

	it("accepts a getter and re-evaluates the title reactively ", () => {
		const title = ref("Tag One");
		useSeo(() => ({
			title: title.value ? `Tag ${title.value}` : "All Tags",
			description: "Tags page",
			path: "/tags",
		}));

		// Getter path passes a compat/computed to useHead; its .value resolves
		// the current reactive state.
		const headRef = useHeadSpy.mock.calls[0][0] as { value: { title: string } };
		expect(headRef.value.title).toBe("Tag Tag One");

		// Mutate the reactive source → the resolved title reflects it.
		title.value = "Tag Two";
		expect(headRef.value.title).toBe("Tag Tag Two");
	});

	it("uses og:type 'article' when article metadata is provided", () => {
		useSeo({
			title: "My Post",
			description: "A post description.",
			path: "/posts/my-post",
			article: {
				datePublished: "2024-01-01T00:00:00Z",
				dateModified: "2024-01-02T00:00:00Z",
				author: "X-Blog",
				section: "Tech",
				tags: ["React"],
			},
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogType = callArg.meta.find((m: { property?: string }) => m.property === "og:type");
		expect(ogType?.content).toBe("article");
	});

	it("emits BlogPosting JSON-LD script when article metadata is provided", () => {
		useSeo({
			title: "My Post",
			description: "A post description.",
			path: "/posts/my-post",
			article: {
				datePublished: "2024-01-01T00:00:00Z",
				dateModified: "2024-01-02T00:00:00Z",
				author: "X-Blog",
				section: "Tech",
				tags: ["React", "TypeScript"],
			},
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		expect(ldScripts.length).toBe(1);

		const jsonLd = JSON.parse(ldScripts[0].textContent);
		expect(jsonLd["@context"]).toBe("https://schema.org");
		expect(jsonLd["@type"]).toBe("BlogPosting");
		expect(jsonLd.headline).toBe("My Post");
		expect(jsonLd.datePublished).toBe("2024-01-01T00:00:00Z");
		expect(jsonLd.dateModified).toBe("2024-01-02T00:00:00Z");
		expect(jsonLd.author.name).toBe("X-Blog");
		expect(jsonLd.articleSection).toBe("Tech");
		expect(jsonLd.keywords).toBe("React, TypeScript");
		expect(jsonLd.mainEntityOfPage["@id"]).toBe("https://my-blog.com/posts/my-post");
	});

	it("does NOT emit JSON-LD when no article metadata is provided", () => {
		useSeo({
			title: "My Page",
			description: "A description.",
			path: "/my-page",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		expect(callArg.script).toBeUndefined();
	});

	it("resolves custom image URL to absolute", () => {
		useSeo({
			title: "My Post",
			description: "A description.",
			path: "/posts/my-post",
			image: "https://cdn.example.com/cover.jpg",
		});

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogImage = callArg.meta.find((m: { property?: string }) => m.property === "og:image");
		expect(ogImage?.content).toBe("https://cdn.example.com/cover.jpg");
	});
});

describe("usePageSeo composable", () => {
	let useHeadSpy: ReturnType<typeof vi.fn>;

	beforeEach(() => {
		useHeadSpy = vi.fn();
		vi.stubGlobal("useHead", useHeadSpy);

		vi.stubGlobal("useRuntimeConfig", () => ({
			public: {
				siteUrl: "https://my-blog.com",
			},
		}));
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	const page = {
		slug: "privacy-en",
		title: "Privacy Policy",
		language: "en",
		translations: [{ language: "zh", slug: "privacy-zh", title: "隐私政策" }],
		updated_at: "2026-09-15T06:00:00Z",
	};

	it("emits self canonical, published hreflang alternates, x-default and OG locale metadata", () => {
		usePageSeo(page, { description: "Privacy", defaultLanguage: "zh" });

		const callArg = useHeadSpy.mock.calls[0][0];
		expect(callArg.title).toBe("Privacy Policy");
		const canonical = callArg.link.find((l: { rel?: string }) => l.rel === "canonical");
		expect(canonical?.href).toBe("https://my-blog.com/pages/privacy-en");
		const alternates = callArg.link
			.filter((l: { rel?: string }) => l.rel === "alternate")
			.map((l: { hreflang: string; href: string }) => ({
				hreflang: l.hreflang,
				href: l.href,
			}));
		expect(alternates).toEqual([
			{ hreflang: "en", href: "https://my-blog.com/pages/privacy-en" },
			{ hreflang: "zh", href: "https://my-blog.com/pages/privacy-zh" },
			{ hreflang: "x-default", href: "https://my-blog.com/pages/privacy-zh" },
		]);
		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("en_US");
		const ogAlternates = callArg.meta
			.filter((m: { property?: string }) => m.property === "og:locale:alternate")
			.map((m: { content: string }) => m.content);
		expect(ogAlternates).toEqual(["zh_CN"]);
	});

	it("uses the configured default language for x-default", () => {
		usePageSeo(page, { defaultLanguage: "en" });

		const callArg = useHeadSpy.mock.calls[0][0];
		const xDefault = callArg.link.find(
			(l: { rel?: string; hreflang?: string }) =>
				l.rel === "alternate" && l.hreflang === "x-default",
		);
		expect(xDefault?.href).toBe("https://my-blog.com/pages/privacy-en");
	});

	it("uses the content language for og:locale and omits alternates for an unpaired page", () => {
		usePageSeo({ ...page, language: "zh", translations: [] });

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("zh_CN");
		expect(
			callArg.meta.some((m: { property?: string }) => m.property === "og:locale:alternate"),
		).toBe(false);
		expect(callArg.link.some((l: { rel?: string }) => l.rel === "alternate")).toBe(false);
	});
});

describe("usePostSeo composable", () => {
	let useHeadSpy: ReturnType<typeof vi.fn>;

	beforeEach(() => {
		useHeadSpy = vi.fn();
		vi.stubGlobal("useHead", useHeadSpy);

		vi.stubGlobal("useRuntimeConfig", () => ({
			public: {
				siteUrl: "https://my-blog.com",
			},
		}));
	});

	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("sets title and description from the post", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		expect(callArg.title).toBe("Test Article Post");

		const desc = callArg.meta.find((m: { name?: string }) => m.name === "description");
		expect(desc?.content).toBe("This is a test excerpt for the article.");
	});

	it("sets canonical URL from post slug", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		const canonical = callArg.link.find((l: { rel?: string }) => l.rel === "canonical");
		expect(canonical?.href).toBe("https://my-blog.com/posts/test-article-post");
	});

	it("emits self canonical, hreflang alternates, x-default and OG locale alternates for a translation pair", () => {
		usePostSeo(
			{
				...mockPost,
				language: "en",
				translations: [{ language: "zh", slug: "test-article-post-zh", title: "中文版" }],
			},
			{ defaultLanguage: "zh" },
		);

		const callArg = useHeadSpy.mock.calls[0][0];
		const canonical = callArg.link.find((l: { rel?: string }) => l.rel === "canonical");
		expect(canonical?.href).toBe("https://my-blog.com/posts/test-article-post");
		const alternates = callArg.link
			.filter((l: { rel?: string }) => l.rel === "alternate")
			.map((l: { hreflang: string; href: string }) => ({
				hreflang: l.hreflang,
				href: l.href,
			}));
		expect(alternates).toEqual([
			{ hreflang: "en", href: "https://my-blog.com/posts/test-article-post" },
			{ hreflang: "zh", href: "https://my-blog.com/posts/test-article-post-zh" },
			{ hreflang: "x-default", href: "https://my-blog.com/posts/test-article-post-zh" },
		]);
		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("en_US");
		const ogAlternates = callArg.meta
			.filter((m: { property?: string }) => m.property === "og:locale:alternate")
			.map((m: { content: string }) => m.content);
		expect(ogAlternates).toEqual(["zh_CN"]);
	});

	it("uses the article language for og:locale and omits alternates for an unpaired post", () => {
		usePostSeo({ ...mockPost, language: "zh" });

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogLocale = callArg.meta.find((m: { property?: string }) => m.property === "og:locale");
		expect(ogLocale?.content).toBe("zh_CN");
		expect(
			callArg.meta.some((m: { property?: string }) => m.property === "og:locale:alternate"),
		).toBe(false);
		expect(callArg.link.some((l: { rel?: string }) => l.rel === "alternate")).toBe(false);
	});

	it("uses x-default default language when configured for the other language", () => {
		usePostSeo(
			{
				...mockPost,
				language: "en",
				translations: [{ language: "zh", slug: "test-article-post-zh", title: "中文版" }],
			},
			{ defaultLanguage: "en" },
		);

		const callArg = useHeadSpy.mock.calls[0][0];
		const xDefault = callArg.link.find(
			(l: { rel?: string; hreflang?: string }) =>
				l.rel === "alternate" && l.hreflang === "x-default",
		);
		expect(xDefault?.href).toBe("https://my-blog.com/posts/test-article-post");
	});

	it("sets og:image to the post cover_image (absolute URL)", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogImage = callArg.meta.find((m: { property?: string }) => m.property === "og:image");
		expect(ogImage?.content).toBe("https://example.com/cover.jpg");
	});

	it("falls back to siteConfig image when cover_image is null", () => {
		usePostSeo(mockPostNoCover);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogImage = callArg.meta.find((m: { property?: string }) => m.property === "og:image");
		expect(ogImage?.content).toBe("https://my-blog.com/api/cover?title=Post%20Without%20Cover");
	});

	it("falls back to siteConfig description when excerpt is null", () => {
		usePostSeo(mockPostNoCover);

		const callArg = useHeadSpy.mock.calls[0][0];
		const desc = callArg.meta.find((m: { name?: string }) => m.name === "description");
		expect(desc?.content).toBe(siteConfig.description);
	});

	it("emits BlogPosting JSON-LD with post data", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		// BlogPosting plus the BreadcrumbList trail (mockPost has a category).
		expect(ldScripts.length).toBe(2);

		const jsonLd = JSON.parse(ldScripts[0].textContent);
		expect(jsonLd["@type"]).toBe("BlogPosting");
		expect(jsonLd.headline).toBe("Test Article Post");
		expect(jsonLd.datePublished).toBe("2024-01-15T10:30:00Z");
		expect(jsonLd.dateModified).toBe("2024-01-15T10:30:00Z");
		expect(jsonLd.author.name).toBe("X-Blog");
		expect(jsonLd.articleSection).toBe("Tech");
		expect(jsonLd.keywords).toBe("React, TypeScript");
		expect(jsonLd.image).toBe("https://example.com/cover.jpg");
		expect(jsonLd.mainEntityOfPage["@id"]).toBe("https://my-blog.com/posts/test-article-post");
	});

	it("emits a BreadcrumbList trail Home › Category › Article", () => {
		usePostSeo(mockPost, { homeLabel: "首页" });

		const callArg = useHeadSpy.mock.calls[0][0];
		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		const breadcrumb = JSON.parse(ldScripts[1].textContent);
		expect(breadcrumb["@type"]).toBe("BreadcrumbList");
		expect(breadcrumb.itemListElement).toEqual([
			{ "@type": "ListItem", position: 1, name: "首页", item: "https://my-blog.com/" },
			{
				"@type": "ListItem",
				position: 2,
				name: "Tech",
				item: "https://my-blog.com/categories?category_id=1",
			},
			{
				"@type": "ListItem",
				position: 3,
				name: "Test Article Post",
				item: "https://my-blog.com/posts/test-article-post",
			},
		]);
	});

	it("omits the breadcrumb script when there is no trail and no category", () => {
		usePostSeo(mockPostNoCover);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		expect(ldScripts.length).toBe(1);
	});

	it("sets og:type to 'article'", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ogType = callArg.meta.find((m: { property?: string }) => m.property === "og:type");
		expect(ogType?.content).toBe("article");
	});

	it("includes tag names as keywords", () => {
		usePostSeo(mockPost);

		const callArg = useHeadSpy.mock.calls[0][0];
		const keywords = callArg.meta.find((m: { name?: string }) => m.name === "keywords");
		expect(keywords?.content).toBe("React, TypeScript");
	});

	it("handles post with null category and empty tags", () => {
		usePostSeo(mockPostNoCover);

		const callArg = useHeadSpy.mock.calls[0][0];
		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		const jsonLd = JSON.parse(ldScripts[0].textContent);
		expect(jsonLd.articleSection).toBe("Blog");
		expect(jsonLd.keywords).toBe("");
	});

	it("uses publish_at as datePublished for a scheduled post ", () => {
		// A post scheduled for later publication (publish_at > created_at) must
		// report its TRUE publish time to Google/social — the draft's created_at
		// would mis-date the article and hurt freshness signals.
		usePostSeo({ ...mockPost, publish_at: "2024-03-01T10:00:00Z" });

		const callArg = useHeadSpy.mock.calls[0][0];
		const publishedTime = callArg.meta.find(
			(m: { property?: string }) => m.property === "article:published_time",
		);
		expect(publishedTime?.content).toBe("2024-03-01T10:00:00Z");

		const ldScripts = callArg.script.filter(
			(s: { type: string }) => s.type === "application/ld+json",
		);
		const jsonLd = JSON.parse(ldScripts[0].textContent);
		expect(jsonLd.datePublished).toBe("2024-03-01T10:00:00Z");
	});

	it("falls back to created_at when publish_at is null (unscheduled posts)", () => {
		usePostSeo({ ...mockPost, publish_at: null });

		const callArg = useHeadSpy.mock.calls[0][0];
		const publishedTime = callArg.meta.find(
			(m: { property?: string }) => m.property === "article:published_time",
		);
		expect(publishedTime?.content).toBe(mockPost.created_at);
	});

	describe("pagination rel-links + paginated canonical ", () => {
		const paginationOptions = {
			title: "Archive",
			description: "desc",
			path: "/archive",
			pagination: {
				page: 2,
				totalPages: 5,
				pagePath: (p: number) => (p === 1 ? "/archive" : `/archive?page=${p}`),
			},
		};

		it("emits rel=prev and rel=next alongside the canonical on an interior page", () => {
			useSeo(paginationOptions);

			const callArg = useHeadSpy.mock.calls[0][0];
			const links: Array<{ rel: string; href: string }> = callArg.link;
			// Page 2's canonical points at PAGE 2 — never merged onto page 1.
			expect(links.find((l) => l.rel === "canonical")?.href).toBe(
				"https://my-blog.com/archive?page=2",
			);
			// prev from page 2 uses pagePath(1), which drops the param (the
			// clean query-free index URL).
			expect(links.find((l) => l.rel === "prev")?.href).toBe("https://my-blog.com/archive");
			expect(links.find((l) => l.rel === "next")?.href).toBe("https://my-blog.com/archive?page=3");
		});

		it("page 1 keeps the query-free canonical and has no prev link", () => {
			useSeo({ ...paginationOptions, pagination: { ...paginationOptions.pagination, page: 1 } });

			const callArg = useHeadSpy.mock.calls[0][0];
			const links: Array<{ rel: string; href: string }> = callArg.link;
			expect(links.find((l) => l.rel === "canonical")?.href).toBe("https://my-blog.com/archive");
			expect(links.some((l) => l.rel === "prev")).toBe(false);
			expect(links.find((l) => l.rel === "next")?.href).toBe("https://my-blog.com/archive?page=2");
		});

		it("the last page has no next link", () => {
			useSeo({
				...paginationOptions,
				pagination: { ...paginationOptions.pagination, page: 5 },
			});

			const callArg = useHeadSpy.mock.calls[0][0];
			const links: Array<{ rel: string; href: string }> = callArg.link;
			expect(links.find((l) => l.rel === "next")).toBeUndefined();
			expect(links.find((l) => l.rel === "prev")?.href).toBe("https://my-blog.com/archive?page=4");
		});

		it("emits no rel prev/next for a single-page set", () => {
			useSeo({
				...paginationOptions,
				pagination: { ...paginationOptions.pagination, page: 1, totalPages: 1 },
			});

			const callArg = useHeadSpy.mock.calls[0][0];
			const links: Array<{ rel: string; href: string }> = callArg.link;
			expect(links.some((l) => l.rel === "prev" || l.rel === "next")).toBe(false);
		});
	});
});
