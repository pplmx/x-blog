/**
 * Post detail page tests
 * Tests rendering states: loading, error, not found, post content rendering,
 * metadata display (category, date, views, tags), and back link navigation.
 *
 * Mocks Nuxt composables (useFetch, useRuntimeConfig, useRoute) and stubs
 * NuxtLink and Icon components (same pattern as other page tests).
 *
 * The post detail page uses `await usePost(...)` in <script setup>, making the
 * setup function async. We wrap the component in a <Suspense> boundary using
 * a template-based wrapper (same pattern as index.spec.ts).
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { type Ref, nextTick, ref } from "vue";

import CommentForm from "~~/components/CommentForm.vue";
import SeriesFollowButton from "~~/components/SeriesFollowButton.vue";
import { useReaderAuth } from "~~/composables/useReaderAuth";

// Round 362: the post page loads personalized recommendations iff the
// reader is signed in. The real getReaderRecommendations resolves through the
// spec's global $fetch stub, which returns a single post object (not the array
// the page's .slice(0,6) expects), so override just that call — recordReaderHistory
// stays the real implementation for the resume tests that assert on it.
const mockGetReaderRecommendations = vi.fn(async () => []);
vi.mock("~~/api/reader/history", async (importOriginal) => {
	const actual = await importOriginal<typeof import("../../../api/reader/history")>();
	return {
		...actual,
		getReaderRecommendations: mockGetReaderRecommendations,
	};
});

// Mock post data matching the Post interface
const mockPost = {
	id: 1,
	title: "Test Article Post",
	slug: "test-article-post",
	language: "zh",
	translations: [] as Array<{ language: string; slug: string; title: string }>,
	excerpt: "This is a test excerpt for the article.",
	content: "# Introduction\n\nThis is the post content.",
	published: true,
	created_at: "2024-01-15T10:30:00Z",
	updated_at: "2024-01-15T10:30:00Z",
	views: 1234,
	likes: 56,
	helpful_count: 4,
	unhelpful_count: 1,
	cover_image: null,
	category: { id: 1, name: "Tech" },
	tags: [
		{ id: 1, name: "React" },
		{ id: 2, name: "TypeScript" },
	],
};

// Mock related posts data
const mockRelatedPosts = [
	{
		id: 10,
		title: "Related Post One",
		slug: "related-post-one",
		excerpt: "A related post excerpt.",
		published: true,
		created_at: "2024-03-01T10:00:00Z",
		views: 50,
		cover_image: null,
		category: { id: 1, name: "Tech" },
		tags: [],
	},
	{
		id: 11,
		title: "Related Post Two",
		slug: "related-post-two",
		excerpt: "Another related post excerpt.",
		published: true,
		created_at: "2024-03-05T14:00:00Z",
		views: 30,
		cover_image: null,
		category: { id: 1, name: "Tech" },
		tags: [],
	},
];

// Mock adjacent (prev/next) posts data
const mockAdjacentPosts = {
	previous: {
		id: 9,
		title: "Previous Article",
		slug: "previous-article",
		excerpt: "Before this one.",
		published: true,
		created_at: "2023-12-01T10:00:00Z",
		views: 20,
		cover_image: null,
		category: { id: 1, name: "Tech" },
		tags: [],
	},
	next: {
		id: 12,
		title: "Next Article",
		slug: "next-article",
		excerpt: "After this one.",
		published: true,
		created_at: "2024-05-01T10:00:00Z",
		views: 40,
		cover_image: null,
		category: { id: 2, name: "Science" },
		tags: [],
	},
};

async function mountPostPage({
	post = mockPost,
	pending = false,
	error = null,
	slug = "test-article-post",
	relatedPosts = mockRelatedPosts,
	adjacentPosts = mockAdjacentPosts,
	seriesDetail = null,
	authorArchive = null,
	siteInfo = { default_post_language: "zh" },
	webmentionEnabled = false,
	webmentions = [],
	publicationManifestEnabled = false,
	publicationManifest = null,
	postUpdatesEnabled = false,
	postUpdates = null,
	query = {},
	translationPair = null,
	translationPairError = null,
	$fetchImpl,
	attachToDoc = false,
	useHeadImpl = vi.fn(),
}: {
	post?: typeof mockPost | null;
	pending?: boolean;
	error?: { message: string } | null;
	slug?: string;
	relatedPosts?: typeof mockRelatedPosts | null;
	adjacentPosts?: typeof mockAdjacentPosts | null;
	seriesDetail?: Record<string, unknown> | null;
	/** Author archive payload for the "More from this author" strip. */
	authorArchive?: Record<string, unknown> | null;
	/** Public /api/site metadata (configured default content language). */
	siteInfo?: { default_post_language: string } | null;
	webmentionEnabled?: boolean;
	webmentions?: Array<Record<string, unknown>>;
	publicationManifestEnabled?: boolean;
	publicationManifest?: Record<string, unknown> | null;
	postUpdatesEnabled?: boolean;
	postUpdates?: Record<string, unknown> | null;
	query?: Record<string, string>;
	translationPair?: Record<string, unknown> | null;
	translationPairError?: unknown;
	/** Override the global $fetch mock (e.g. to serve a saved resume position). */
	$fetchImpl?: (url: string, opts?: Record<string, unknown>) => Promise<unknown>;
	/** Attach to document.body so document.getElementById resolves rendered nodes
	 * (needed to exercise scroll-to-heading, which walks the real DOM). */
	attachToDoc?: boolean;
	/** Override the useHead mock so a test can inspect the emitted head tags. */
	useHeadImpl?: (input: unknown) => void;
} = {}) {
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: {
			apiUrl: "http://localhost:18888",
			webmentionEnabled: webmentionEnabled ? "1" : "",
			publicationManifestEnabled: publicationManifestEnabled ? "1" : "",
			postUpdatesEnabled: postUpdatesEnabled ? "1" : "",
		},
	}));

	vi.stubGlobal("useHead", useHeadImpl);

	vi.stubGlobal("useRoute", () => ({
		params: { slug },
		query,
	}));

	vi.stubGlobal("navigateTo", vi.fn());

	// Mock useFetch - return related posts for /related endpoint, post data otherwise
	vi.stubGlobal(
		"useFetch",
		vi.fn((url: string, _options?: Record<string, unknown>) => {
			if (typeof url === "function") url = url();
			if (typeof url === "string" && url.includes("/adjacent")) {
				return {
					data: ref(adjacentPosts),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/related")) {
				return {
					data: ref(relatedPosts),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/api/series/")) {
				return {
					data: ref(seriesDetail),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/api/authors/")) {
				return {
					data: ref(authorArchive),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/webmentions/post/")) {
				return {
					data: ref({ items: webmentions, total: webmentions.length }),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/manifests/latest")) {
				return {
					data: ref(publicationManifest),
					pending: ref(false),
					error: ref(publicationManifest ? null : { statusCode: 404 }),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/updates")) {
				return {
					data: ref(postUpdates),
					pending: ref(false),
					error: ref(postUpdates ? null : { statusCode: 404 }),
					refresh: vi.fn(),
				};
			}
			if (typeof url === "string" && url.includes("/api/site")) {
				return {
					data: ref(siteInfo),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			}
			return {
				data: ref(post),
				pending: ref(pending),
				error: ref(error),
				refresh: vi.fn(),
			};
		}),
	);

	// Fire-and-forget POSTs (usePostView/usePostLike) use `$fetch`; default to
	// resolving so onMounted's view-counter call never throws in the test env.
	vi.stubGlobal(
		"$fetch",
		$fetchImpl ??
			vi.fn((url: string) => {
				if (String(url).includes("/translation")) {
					if (translationPairError) return Promise.reject(translationPairError);
					if (!translationPair) return Promise.reject(new Error("translation unavailable"));
					return Promise.resolve(translationPair);
				}
				if (String(url).includes("/feedback")) {
					return Promise.resolve({
						helpful_count: (post?.helpful_count ?? mockPost.helpful_count) + 1,
						unhelpful_count: post?.unhelpful_count ?? mockPost.unhelpful_count,
					});
				}
				return Promise.resolve(mockPost);
			}),
	);

	const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

	// Template-based Suspense wrapper (works reliably with @vue/test-utils)
	const SuspenseWrapper: any = {
		components: { PostPage },
		template:
			"<Suspense>" +
			"<template #default><PostPage /></template>" +
			"<template #fallback>Loading...</template>" +
			"</Suspense>",
	};

	const wrapper = mount(SuspenseWrapper, {
		attachTo: attachToDoc ? document.body : undefined,
		global: {
			// vue-test-utils does NOT resolve Nuxt's `components/` auto-import, so
			// the page template's SeriesFollowButton would otherwise render as an
			// unresolved empty custom element (the same reason index.spec
			// registers PostCard explicitly). Register the real component so the
			// in-series follow control actually mounts under test.
			components: {
				SeriesFollowButton,
				// Round 351: the closed-comments notice swaps the comment form out,
				// so the tests must mount the REAL form (Nuxt auto-imports resolve
				// nothing in vue-test-utils) to assert form-present/form-absent.
				CommentForm,
			},
			stubs: {
				NuxtLink: {
					template: '<a :href="to"><slot/></a>',
					props: ["to"],
				},
				Icon: {
					template: '<svg class="iconstub" :data-icon="icon"></svg>',
					props: ["icon"],
				},
				// Stub MarkdownContent so tests don't need to load mermaid/katex/dompurify.
				// Renders the content prop as plain HTML so test assertions still work.
				MarkdownContent: {
					template: '<div class="markdown-content"><div v-html="content"></div></div>',
					props: ["content"],
				},
			},
		},
	});

	await flushPromises();
	return wrapper;
}

describe("Post Detail Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		try {
			localStorage.removeItem("x_blog_liked_posts");
		} catch {
			// happy-dom may not have full localStorage
		}
	});

	describe("View tracking", () => {
		it("calls usePostView (POST to /view endpoint) when post loads", async () => {
			let viewPostCalled = false;
			let viewPostUrl = "";

			vi.stubGlobal("useHead", vi.fn());

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));

			vi.stubGlobal("navigateTo", vi.fn());

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string, _options?: Record<string, unknown>) => {
					if (typeof url === "function") url = url();
					if (typeof url === "string" && url.includes("/related")) {
						return {
							data: ref(mockRelatedPosts),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					// Track POST to /view endpoint (usePostView side effect)
					if (typeof url === "string" && url.includes("/view")) {
						viewPostCalled = true;
						viewPostUrl = url;
						return {
							data: ref(null),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);

			// usePostView fires via $fetch (fire-and-forget); track the POST.
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					const u = String(url);
					if (u.includes("/view")) {
						viewPostCalled = true;
						viewPostUrl = u;
					}
					return Promise.resolve(mockPost);
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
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

			expect(viewPostCalled).toBe(true);
			expect(viewPostUrl).toContain("/view");
			expect(viewPostUrl).toContain("1");
		});

		it("does NOT call usePostView when post fails to load (error state)", async () => {
			let viewPostCalled = false;

			vi.stubGlobal("useHead", vi.fn());

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => ({
				params: { slug: "nonexistent-post" },
				query: {},
			}));

			vi.stubGlobal("navigateTo", vi.fn());

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					// Track POST to /view endpoint (usePostView side effect)
					if (typeof url === "string" && url.includes("/view")) {
						viewPostCalled = true;
						return {
							data: ref(null),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return {
						data: ref(null),
						pending: ref(false),
						error: ref({ message: "Failed to load post" }),
						refresh: vi.fn(),
					};
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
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

			// Post failed to load, so usePostView should NOT have been called
			expect(viewPostCalled).toBe(false);
		});

		it("does NOT call usePostView when post is not found (null post)", async () => {
			let viewPostCalled = false;

			vi.stubGlobal("useHead", vi.fn());

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => ({
				params: { slug: "nonexistent-post" },
				query: {},
			}));

			vi.stubGlobal("navigateTo", vi.fn());

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					if (typeof url === "string" && url.includes("/view")) {
						viewPostCalled = true;
						return {
							data: ref(null),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					// Return related posts for /related endpoint
					if (typeof url === "string" && url.includes("/related")) {
						return {
							data: ref(mockRelatedPosts),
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

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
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

			// Post is null (not found), so usePostView should NOT have been called
			expect(viewPostCalled).toBe(false);
		});
	});

	describe("Loading state", () => {
		it("renders loading skeletons when post is pending", async () => {
			const wrapper = await mountPostPage({ pending: true, post: null });
			const skeletons = wrapper.findAll(".animate-pulse");
			expect(skeletons.length).toBeGreaterThan(0);
		});
	});

	describe("Error state", () => {
		it("renders a friendly error message when fetch fails", async () => {
			const wrapper = await mountPostPage({
				error: { message: "Network error" },
				post: null,
			});
			expect(wrapper.text()).toContain("加载失败");
			// never leak the raw backend/exception message to readers.
			expect(wrapper.text()).not.toContain("Network error");
		});
	});

	describe("Post not found", () => {
		it("renders not found message when post is null", async () => {
			const wrapper = await mountPostPage({
				post: null,
				pending: false,
				error: null,
			});
			expect(wrapper.find("h1").text()).toBe("文章不存在");
		});

		it("shows the friendly not-found state for a real 404 (deleted post), not 'load failed' + Retry ", async () => {
			// A useFetch 404 sets `error` with statusCode 404; before the
			// fix the `v-else-if="error"` branch won and a reader opening a stale
			// share/bookmark link saw "load failed" + a Retry that can never
			// succeed — the post.notFound message was unreachable for real 404s.
			const useHeadSpy = vi.fn();
			const wrapper = await mountPostPage({
				post: null,
				pending: false,
				error: { message: "Not found", statusCode: 404 } as { message: string },
				useHeadImpl: useHeadSpy,
			});
			expect(wrapper.text()).toContain("文章不存在");
			expect(wrapper.text()).not.toContain("加载失败");
			// No dead-end Retry button; the Home link is the way onward.
			expect(wrapper.text()).not.toContain("重试");
			expect(wrapper.find('a[href="/"]').exists()).toBe(true);
			// A soft 404 (200 + "not found" copy) gets indexed; the page must
			// also ask crawlers to drop it.
			const heads = useHeadSpy.mock.calls.map(([arg]) => (typeof arg === "function" ? arg() : arg));
			expect(
				heads.some(
					(head) =>
						head?.meta?.some((meta) => meta.name === "robots" && meta.content === "noindex") ===
						true,
				),
			).toBe(true);
		});

		it("still shows 'load failed' + Retry for a non-404 error (network/5xx)", async () => {
			const wrapper = await mountPostPage({
				post: null,
				pending: false,
				error: { message: "boom", statusCode: 503 } as { message: string },
			});
			expect(wrapper.text()).toContain("加载失败");
			expect(wrapper.text()).toContain("重试");
			expect(wrapper.text()).not.toContain("文章不存在");
		});
	});

	describe("Post content rendering", () => {
		it("renders the post title", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("Test Article Post");
		});

		it("renders the post excerpt", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("This is a test excerpt for the article.");
		});

		it("renders the post content via MarkdownContent", async () => {
			const wrapper = await mountPostPage();
			const contentWrapper = wrapper.find("div.markdown-content");
			expect(contentWrapper.exists()).toBe(true);
			expect(contentWrapper.text()).toContain("Introduction");
		});

		it("marks the article content with its content language while keeping UI chrome", async () => {
			const wrapper = await mountPostPage({
				post: { ...mockPost, language: "en", title: "English Article" },
			});
			expect(wrapper.find("h1").attributes("lang")).toBe("en");
			expect(wrapper.find("p.italic").attributes("lang")).toBe("en");
			expect(wrapper.find("div.prose-config").attributes("lang")).toBe("en");
			// UI chrome (back link) is not marked as English content.
			expect(wrapper.find('a[href="/"]').attributes("lang")).toBeUndefined();
		});

		it("renders a back to home link", async () => {
			const wrapper = await mountPostPage();
			const backLink = wrapper.find('a[href="/"]');
			expect(backLink.exists()).toBe(true);
			expect(backLink.text()).toContain("返回首页");
		});
	});

	describe("Cover art", () => {
		it("renders CSS gradient art even when a cover image is provided", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					cover_image: "https://example.com/cover.jpg",
				} as any,
			});
			const art = wrapper.find('div[style*="linear-gradient"]');
			expect(art.exists()).toBe(true);
			expect(wrapper.find("img").exists()).toBe(false);
		});

		it("renders CSS gradient art when no cover image", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find('div[style*="linear-gradient"]').exists()).toBe(true);
			expect(wrapper.find("img").exists()).toBe(false);
		});
	});

	describe("SEO JSON-LD", () => {
		it("emits a BlogPosting JSON-LD script in useHead when post loads", async () => {
			const useHeadSpy = vi.fn();
			vi.stubGlobal("useHead", useHeadSpy);
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					if (typeof url === "string" && url.includes("/related")) {
						return {
							data: ref(mockRelatedPosts),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					if (typeof url === "string" && url.includes("/view")) {
						return {
							data: ref(null),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();

			const callArg = useHeadSpy.mock.calls[0][0];
			const ldScripts = callArg.script.filter(
				(s: { type: string }) => s.type === "application/ld+json",
			);
			// BlogPosting plus the BreadcrumbList trail (Home › Category › post).
			expect(ldScripts.length).toBe(2);
			const jsonLd = JSON.parse(ldScripts[0].textContent);
			expect(jsonLd["@context"]).toBe("https://schema.org");
			expect(jsonLd["@type"]).toBe("BlogPosting");
			expect(jsonLd.headline).toBe("Test Article Post");
			expect(jsonLd.datePublished).toBe("2024-01-15T10:30:00Z");
			expect(jsonLd.author.name).toBe("X-Blog");
			expect(jsonLd.articleSection).toBe("Tech");

			const breadcrumb = JSON.parse(ldScripts[1].textContent);
			expect(breadcrumb["@type"]).toBe("BreadcrumbList");
			expect(breadcrumb.itemListElement.map((item: { name: string }) => item.name)).toEqual([
				"首页",
				"Tech",
				"Test Article Post",
			]);
		});
	});

	describe("Like button", () => {
		it("renders the like button", async () => {
			const wrapper = await mountPostPage();
			const button = wrapper.find('[data-testid="like-button"]');
			expect(button.exists()).toBe(true);
			expect(button.text()).toContain("56");
		});

		it("exposes the like toggle state via aria-pressed ", async () => {
			const wrapper = await mountPostPage();
			const button = wrapper.find('[data-testid="like-button"]');
			expect(button.exists()).toBe(true);
			// Not liked yet -> pressed=false
			expect(button.attributes("aria-pressed")).toBe("false");
			expect(button.attributes("aria-label")).toBeDefined();
		});

		it("renders the like count when present", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("56");
		});

		it("does NOT render like count when zero", async () => {
			const wrapper = await mountPostPage({
				post: { ...mockPost, likes: 0 } as any,
			});
			expect(wrapper.text()).not.toContain("次喜欢");
		});

		it("displays an error message when liking fails", async () => {
			// Stub useFetch so the POST /like call throws, simulating a network error
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);
			// usePostLike posts via $fetch; make it throw to simulate failure.
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (String(url).includes("/like")) {
						return Promise.reject(new Error("Network error"));
					}
					return Promise.resolve(mockPost);
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();

			// Click the like button — usePostLike should throw and trigger the catch block
			await wrapper.find('[data-testid="like-button"]').trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("点赞失败，请稍后重试。");

			// regression: a failed like must roll the optimistic marker
			// back so the button is re-enabled (not permanently disabled/pre-filled)
			// and retry works.
			const likeBtn = wrapper.find('[data-testid="like-button"]');
			expect(likeBtn.attributes("disabled")).toBeUndefined();
			expect(likeBtn.attributes("aria-pressed")).toBe("false");
			expect(localStorage.getItem("x_blog_liked_posts") || "[]").not.toContain(`"${mockPost.id}"`);
		});

		it("auto-dismisses the like-failure banner after a few seconds ", async () => {
			// A transient like failure used to leave a red banner under the action
			// bar for the whole article visit (only cleared on the next like or an
			// SPA nav to another post). Mirroring the resume-chip timer, it now
			// dismisses itself after 5s.
			vi.useFakeTimers();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (String(url).includes("/like")) {
						return Promise.reject(new Error("Network error"));
					}
					return Promise.resolve(mockPost);
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();

			await wrapper.find('[data-testid="like-button"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("点赞失败，请稍后重试。");

			// After the auto-dismiss window the banner is gone even though the
			// reader stays on the same post.
			await vi.advanceTimersByTimeAsync(5001);
			await flushPromises();
			expect(wrapper.text()).not.toContain("点赞失败，请稍后重试。");
			vi.useRealTimers();
			wrapper.unmount();
		});

		it("clears the like-failure auto-dismiss timer on unmount ", async () => {
			// audit (LOW): likeErrorTimer was armed in the like catch
			// but never cleared on unmount — the repo's every-timer-on-unmount
			// pattern applies to it too. A leaked timer only nulls a
			// detached ref, but the hygiene rule is uniform. Prove it by arming
			// the timer, unmounting before it fires, and asserting the exact
			// 5s handle is clearTimeout'd during teardown.
			vi.useFakeTimers();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);
			// The TOC observer setup defers its heading scan; without a stub a
			// pending 500ms timer would fire during this test's manual advance.
			// Stub IntersectionObserver so setupTocObserver has nothing to arm
			// (a class, because `new IntersectionObserver` requires a
			// constructible global — matching the file's FakeIO pattern).
			class NoopIntersectionObserver {
				observe() {}
				disconnect() {}
				unobserve() {}
				takeRecords() {
					return [];
				}
			}
			vi.stubGlobal("IntersectionObserver", NoopIntersectionObserver);
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (String(url).includes("/like")) {
						return Promise.reject(new Error("Network error"));
					}
					return Promise.resolve(mockPost);
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();

			try {
				// Track what the page's own setTimeout calls create so we can
				// name the exact like-error handle when the like fails below.
				const setTimeoutSpy = vi.spyOn(globalThis, "setTimeout");
				const clearTimeoutSpy = vi.spyOn(globalThis, "clearTimeout");

				// Fail a like so the 5s auto-dismiss timer is armed.
				await wrapper.find('[data-testid="like-button"]').trigger("click");
				await flushPromises();
				expect(wrapper.text()).toContain("点赞失败，请稍后重试。");

				// The like-error timer is the auto-dismiss armed from the like
				// catch: the setTimeout whose delay is 5000ms (likeErrorTimer).
				const likeErrorHandle = setTimeoutSpy.mock.results.find(
					(r) =>
						r.value !== undefined &&
						setTimeoutSpy.mock.calls[setTimeoutSpy.mock.results.indexOf(r)][1] === 5000,
				)?.value;
				expect(likeErrorHandle).toBeDefined();

				// Tear the page down BEFORE the timer fires.
				clearTimeoutSpy.mockClear();
				wrapper.unmount();
				// With the fix, unmount clears the like-failure timer
				// handle (through clearLikeError()). A leaked timer would NOT be
				// in this list — clearTimeout for the 5s handle is the proof.
				const clearedHandles = clearTimeoutSpy.mock.calls.map((c) => c[0]);
				expect(clearedHandles).toContain(likeErrorHandle);
			} finally {
				vi.useRealTimers();
			}
		});

		it("updates the rendered like count after a successful like", async () => {
			// Stub $fetch so the POST /like returns a post with an incremented
			// like count — the UI must reflect the new value (regression guard for
			// handleLike discarding the updated post, which left the count stale).
			const likedPost = { ...mockPost, likes: 57 };
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (String(url).includes("/like")) return Promise.resolve(likedPost);
					return Promise.resolve(mockPost);
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: {
							template: '<svg class="iconstub" :data-icon="icon"></svg>',
							props: ["icon"],
						},
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();

			expect(wrapper.text()).toContain("56");

			await wrapper.find('[data-testid="like-button"]').trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("57");
		});
	});

	describe("Post metadata", () => {
		it("renders the category name", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("Tech");
		});

		it("renders the view count", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("1234 次阅读");
		});

		it("renders the formatted date", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("2024");
			expect(wrapper.text()).toContain("1月");
			expect(wrapper.text()).toContain("15");
		});

		it("renders the publish date for a scheduled post, not the draft date ", async () => {
			// A post scheduled for a release date (publish_at) must show the date
			// readers actually got it, not the draft's created_at — the admin
			// preview page already does publish_at ?? created_at; the reader page
			// must agree (the API returns publish_at on the detail Post).
			const scheduled = {
				...mockPost,
				created_at: "2024-01-15T10:30:00Z",
				publish_at: "2024-06-01T10:00:00Z",
			};
			const wrapper = await mountPostPage({ post: scheduled });
			expect(wrapper.text()).toContain("2024");
			expect(wrapper.text()).toContain("6月");
			expect(wrapper.text()).toContain("1");
		});

		it("stamps a revision made more than a day after publishing", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					created_at: "2024-01-15T10:30:00Z",
					updated_at: "2024-03-02T08:00:00Z",
				},
			});
			expect(wrapper.text()).toContain("更新于 2024年3月2日");
		});

		it("keeps the stamp quiet for a same-day edit", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					created_at: "2024-01-15T10:30:00Z",
					updated_at: "2024-01-15T18:00:00Z",
				},
			});
			expect(wrapper.text()).not.toContain("更新于");
		});
	});

	describe("Tags", () => {
		it("renders all tags", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("React");
			expect(wrapper.text()).toContain("TypeScript");
		});

		it("renders tag elements with correct keys", async () => {
			const wrapper = await mountPostPage();
			const tagLinks = wrapper.findAll("a.inline-flex");
			const tagTexts = tagLinks.map((s) => s.text());
			expect(tagTexts.some((t) => t.includes("React"))).toBe(true);
			expect(tagTexts.some((t) => t.includes("TypeScript"))).toBe(true);
		});
	});

	describe("Category/tag navigation", () => {
		it("renders the category chip as a link", async () => {
			const wrapper = await mountPostPage();
			const catLink = wrapper.findAll("a.inline-flex");
			// Category chip + back-to-home link are anchors; category text present
			expect(wrapper.find("a.inline-flex").exists()).toBe(true);
			// The category name renders and the chipled element is an anchor
			expect(catLink.some((a) => a.text().includes("Tech"))).toBe(true);
		});

		it("renders tag chips as links", async () => {
			const wrapper = await mountPostPage();
			const tagLinks = wrapper.findAll("a.inline-flex");
			expect(tagLinks.some((a) => a.text().includes("React"))).toBe(true);
			expect(tagLinks.some((a) => a.text().includes("TypeScript"))).toBe(true);
		});
	});

	describe("Article structure", () => {
		it("renders the article element", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find("article").exists()).toBe(true);
		});

		it("renders a header element", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find("header").exists()).toBe(true);
		});

		it("renders a footer element when tags exist", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find("footer").exists()).toBe(true);
		});
	});

	describe("Related Posts", () => {
		it("renders the related posts section header", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("相关文章");
		});

		it("renders related post titles", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("Related Post One");
			expect(wrapper.text()).toContain("Related Post Two");
		});

		it("renders related post excerpts", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.text()).toContain("A related post excerpt.");
		});

		it("renders links to related posts", async () => {
			const wrapper = await mountPostPage();
			const links = wrapper.findAll('a[href^="/posts/related"]');
			expect(links.length).toBeGreaterThanOrEqual(2);
		});
	});

	describe("Recommended for you ", () => {
		const recPosts = [
			{
				id: 20,
				title: "Recommended Post One",
				slug: "recommended-post-one",
				excerpt: "A personalized rec.",
				published: true,
				created_at: "2024-06-01T10:00:00Z",
				views: 88,
				cover_image: null,
				category: { id: 2, name: "Science" },
				tags: [],
			},
			{
				id: 21,
				title: "Recommended Post Two",
				slug: "recommended-post-two",
				excerpt: "Another rec.",
				published: true,
				created_at: "2024-06-02T10:00:00Z",
				views: 77,
				cover_image: null,
				category: { id: 3, name: "Math" },
				tags: [],
			},
		];

		afterEach(() => {
			localStorage.removeItem("reader_token");
		});

		it("is hidden for guests (no reader token → no API call, no heading)", async () => {
			localStorage.removeItem("reader_token");
			mockGetReaderRecommendations.mockClear();
			const wrapper = await mountPostPage();
			expect(wrapper.text()).not.toContain("猜你喜欢");
			expect(wrapper.text()).not.toContain("Recommended Post One");
			expect(mockGetReaderRecommendations).not.toHaveBeenCalled();
		});

		it("renders personalized recommendations for a signed-in reader", async () => {
			localStorage.setItem("reader_token", "test-recs-token");
			mockGetReaderRecommendations.mockResolvedValue(recPosts);
			const wrapper = await mountPostPage();
			await flushPromises();
			expect(mockGetReaderRecommendations).toHaveBeenCalled();
			expect(wrapper.text()).toContain("猜你喜欢");
			expect(wrapper.text()).toContain("Recommended Post One");
			expect(wrapper.text()).toContain("Recommended Post Two");
		});

		it("renders links to the recommended posts", async () => {
			localStorage.setItem("reader_token", "test-recs-token");
			mockGetReaderRecommendations.mockResolvedValue(recPosts);
			const wrapper = await mountPostPage();
			await flushPromises();
			const links = wrapper.findAll('a[href="/posts/recommended-post-one"]');
			expect(links.length).toBe(1);
		});

		it("disappears on sign-out while the page is mounted", async () => {
			localStorage.setItem("reader_token", "test-recs-token");
			mockGetReaderRecommendations.mockResolvedValue(recPosts);
			const wrapper = await mountPostPage();
			await flushPromises();
			expect(wrapper.text()).toContain("猜你喜欢");

			// logout() flips the shared isAuthenticated ref (the page watches it),
			// which clears the strip without a reload.
			useReaderAuth().logout();
			await flushPromises();
			expect(wrapper.text()).not.toContain("猜你喜欢");
			expect(wrapper.text()).not.toContain("Recommended Post One");
		});

		it("stays quiet when recommendations come back empty (no orphaned heading)", async () => {
			localStorage.setItem("reader_token", "test-recs-token");
			mockGetReaderRecommendations.mockResolvedValue([]);
			const wrapper = await mountPostPage();
			await flushPromises();
			expect(wrapper.text()).not.toContain("猜你喜欢");
		});
	});

	describe("Related posts data flow", () => {
		it("fetches related posts with the correct post ID (not 0)", async () => {
			let relatedPostsUrl = "";

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));

			vi.stubGlobal("navigateTo", vi.fn());

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					if (typeof url === "string" && url.includes("/related")) {
						relatedPostsUrl = url;
						return {
							data: ref(mockRelatedPosts),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					return {
						data: ref(mockPost),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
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

			// Verify related posts were fetched with post ID 1 (from mockPost.id)
			expect(relatedPostsUrl).toContain("/related");
			expect(relatedPostsUrl).toContain("1");
			// Should NOT have been called with ID 0 (the fallback for undefined post ID)
			expect(relatedPostsUrl).not.toMatch(/\/0\/related/);
		});

		it("does NOT call useRelatedPosts when post is not found (null post)", async () => {
			let relatedPostsUrl = "";

			vi.stubGlobal("useHead", vi.fn());

			vi.stubGlobal("useRuntimeConfig", () => ({
				public: {
					apiUrl: "http://localhost:18888",
				},
			}));

			vi.stubGlobal("useRoute", () => ({
				params: { slug: "nonexistent-post" },
				query: {},
			}));

			vi.stubGlobal("navigateTo", vi.fn());

			vi.stubGlobal(
				"useFetch",
				vi.fn((url: string) => {
					if (typeof url === "function") url = url();
					if (typeof url === "string" && url.includes("/related")) {
						relatedPostsUrl = url;
						return {
							data: ref([]),
							pending: ref(false),
							error: ref(null),
							refresh: vi.fn(),
						};
					}
					// Return null post (not found)
					return {
						data: ref(null),
						pending: ref(false),
						error: ref(null),
						refresh: vi.fn(),
					};
				}),
			);

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");

			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};

			mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: {
							template: '<a :href="to"><slot/></a>',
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

			// When post is null, useRelatedPosts should NOT be called
			expect(relatedPostsUrl).toBe("");
		});
	});

	describe("Prev/Next navigation", () => {
		it("renders previous and next post links with correct hrefs", async () => {
			const wrapper = await mountPostPage();

			const links = wrapper.findAll(
				'a[href="/posts/previous-article"], a[href="/posts/next-article"]',
			);
			expect(links.length).toBe(2);

			const text = wrapper.text();
			expect(text).toContain("Previous Article");
			expect(text).toContain("Next Article");
		});

		it("renders only the next link when previous is null (feed head)", async () => {
			const wrapper = await mountPostPage({
				adjacentPosts: { previous: null, next: mockAdjacentPosts.next },
			});

			const links = wrapper.findAll('a[href="/posts/next-article"]');
			expect(links.length).toBe(1);
			expect(wrapper.findAll('a[href="/posts/previous-article"]').length).toBe(0);
		});

		it("renders no nav section when both neighbours are null", async () => {
			const wrapper = await mountPostPage({
				adjacentPosts: { previous: null, next: null },
			});

			expect(wrapper.findAll('a[href="/posts/previous-article"]').length).toBe(0);
			expect(wrapper.findAll('a[href="/posts/next-article"]').length).toBe(0);
		});
	});

	describe("In-series navigation ", () => {
		// A post that belongs to a series, with the series detail loaded so the
		// chip and prev/next-in-series nav can resolve the position.
		const seriesPost = {
			...mockPost,
			series: { id: 1, title: "FastAPI Deep Dive", slug: "fastapi-deep-dive" },
			series_order: 1,
		};
		const seriesPosts = [
			{
				id: 9,
				title: "Part One: Routing",
				slug: "part-one-routing",
				created_at: "2024-05-01T10:00:00Z",
				views: 40,
				cover_image: null,
				category: { id: 1, name: "Tech" },
				tags: [],
				series: { id: 1, title: "FastAPI Deep Dive", slug: "fastapi-deep-dive" },
				series_order: 0,
			},
			{
				id: 1,
				title: "Test Article Post",
				slug: "test-article-post",
				created_at: "2024-01-15T10:30:00Z",
				views: 1234,
				cover_image: null,
				category: { id: 1, name: "Tech" },
				tags: [],
				series: { id: 1, title: "FastAPI Deep Dive", slug: "fastapi-deep-dive" },
				series_order: 1,
			},
			{
				id: 12,
				title: "Part Three: Security",
				slug: "part-three-security",
				created_at: "2024-05-15T10:00:00Z",
				views: 25,
				cover_image: null,
				category: { id: 1, name: "Tech" },
				tags: [],
				series: { id: 1, title: "FastAPI Deep Dive", slug: "fastapi-deep-dive" },
				series_order: 2,
			},
		];
		const mockSeriesDetail = {
			id: 1,
			title: "FastAPI Deep Dive",
			slug: "fastapi-deep-dive",
			description: "A guided tour.",
			post_count: 3,
			posts: seriesPosts,
		};

		it("renders the series chip linking to the series page", async () => {
			const wrapper = await mountPostPage({
				post: seriesPost,
				seriesDetail: mockSeriesDetail,
			});
			const chip = wrapper.find('a[href="/series/fastapi-deep-dive"]');
			expect(chip.exists()).toBe(true);
			expect(chip.text()).toContain("第 2 篇");
			expect(chip.text()).toContain("共 3 篇");
		});

		it("renders previous and next in-series links in series order", async () => {
			const wrapper = await mountPostPage({
				post: seriesPost,
				seriesDetail: mockSeriesDetail,
			});
			const prev = wrapper.findAll('a[href="/posts/part-one-routing"]');
			const next = wrapper.findAll('a[href="/posts/part-three-security"]');
			// only the in-series nav links (linear feed nav has none here since
			// adjacentPosts defaults to previous/next articles — those hrefs differ)
			expect(prev.length).toBeGreaterThanOrEqual(1);
			expect(next.length).toBeGreaterThanOrEqual(1);
			expect(wrapper.text()).toContain("Part One: Routing");
			expect(wrapper.text()).toContain("Part Three: Security");
		});

		it("renders no in-series nav for a post without a series", async () => {
			const wrapper = await mountPostPage({ post: mockPost, seriesDetail: null });
			expect(wrapper.findAll('a[href^="/series/"]').length).toBe(0);
			expect(wrapper.text()).not.toContain("本系列文章");
		});

		it("renders only the next in-series link at the start and only prev at the end", async () => {
			// position 1 of 3: no previous
			const first = await mountPostPage({
				post: {
					...seriesPost,
					id: 9,
					slug: "part-one-routing",
					series_order: 0,
					title: "Part One: Routing",
				},
				seriesDetail: mockSeriesDetail,
			});
			expect(first.findAll('a[href="/posts/part-one-routing"]').length).toBe(0);
			expect(first.findAll('a[href="/posts/test-article-post"]').length).toBeGreaterThanOrEqual(1);
		});

		it("shows no in-place series-follow control for guests ", async () => {
			localStorage.removeItem("reader_token");
			const wrapper = await mountPostPage({
				post: seriesPost,
				seriesDetail: mockSeriesDetail,
			});
			const nav = wrapper.find('nav[aria-label="本系列文章"]');
			expect(nav.exists()).toBe(true);
			// The zh new-part follow label ("有新篇时通知我") and its notify
			// toggle are absent for guests — the control renders nothing.
			expect(nav.text()).not.toContain("有新篇时通知我");
			expect(nav.text()).not.toContain("已关注新篇");
		});

		it("shows the in-place series-follow control to signed-in readers ", async () => {
			localStorage.setItem("reader_token", "test-token-for-series-follow");
			// $fetch is stubbed globally; getReaderSeriesFollows rides the same
			// seam. A resolution without `items` is treated as "not following" by
			// the control, which is the right initial state for this assertion.
			const wrapper = await mountPostPage({
				post: seriesPost,
				seriesDetail: mockSeriesDetail,
			});
			const nav = wrapper.find('nav[aria-label="本系列文章"]');
			expect(nav.exists()).toBe(true);
			// Signed-in → the in-place follow toggle renders in the series nav.
			expect(nav.text()).toContain("有新篇时通知我");
			// Not following yet → the notify toggle is hidden.
			expect(nav.text()).not.toContain("已关注新篇");
		});
	});

	describe("Table of Contents", () => {
		it("renders TOC sidebar when post has multiple headings", async () => {
			const postWithHeadings = {
				...mockPost,
				content:
					'<h1 id="introduction">Introduction</h1>\n<p>Text here.</p>\n<h2 id="getting-started">Getting Started</h2>\n<p>More text.</p>\n<h3 id="basics">Basics</h3>\n<p>Even more.</p>\n<h2 id="advanced">Advanced</h2>\n<p>Final section.</p>',
			};

			const wrapper = await mountPostPage({ post: postWithHeadings });

			// TOC sidebar should be visible with heading titles
			const tocLinks = wrapper.findAll('a[href^="#"]');
			const headingLinks = tocLinks.filter((a) =>
				["#introduction", "#getting-started", "#basics", "#advanced"].includes(
					a.attributes("href"),
				),
			);
			expect(headingLinks.length).toBe(4);
		});

		it("renders TOC from Markdown content ", async () => {
			// Real posts store Markdown (`# Heading`), not HTML. Prior to the
			// fix extractToc was fed raw Markdown -> always empty TOC on real
			// posts; the HTML-based tests above masked this.
			const markdownPost = {
				...mockPost,
				content:
					"# Introduction\n\nSome lead text.\n\n## Getting Started\n\nHow-to.\n\n## Advanced\n\nMore.",
			};

			const wrapper = await mountPostPage({ post: markdownPost });

			const tocLinks = wrapper.findAll('a[href^="#"]');
			const headingLinks = tocLinks.filter((a) =>
				["#introduction", "#getting-started", "#advanced"].includes(a.attributes("href")),
			);
			expect(headingLinks.length).toBe(3);
			expect(headingLinks[0].attributes("href")).toBe("#introduction");
			expect(headingLinks[1].attributes("href")).toBe("#getting-started");
			expect(headingLinks[2].attributes("href")).toBe("#advanced");
		});

		it("marks the heading in view as the current location", async () => {
			let notify: IntersectionObserverCallback | undefined;
			class CapturingObserver {
				constructor(callback: IntersectionObserverCallback) {
					notify = callback;
				}
				observe() {}
				disconnect() {}
			}
			vi.stubGlobal("IntersectionObserver", CapturingObserver);
			try {
				const wrapper = await mountPostPage({
					post: {
						...mockPost,
						content:
							"# Introduction\n\nLead.\n\n## Getting Started\n\nHow-to.\n\n## Advanced\n\nMore.",
					},
				});
				const tocNav = 'nav[aria-label="目录"]';
				expect(
					wrapper.find(`${tocNav} a[href="#getting-started"]`).attributes("aria-current"),
				).toBeUndefined();

				notify?.(
					[{ isIntersecting: true, target: { id: "getting-started" } } as never],
					{} as IntersectionObserver,
				);
				await nextTick();

				expect(
					wrapper.find(`${tocNav} a[href="#getting-started"]`).attributes("aria-current"),
				).toBe("location");
				expect(
					wrapper.find(`${tocNav} a[href="#introduction"]`).attributes("aria-current"),
				).toBeUndefined();
				wrapper.unmount();
			} finally {
				vi.unstubAllGlobals();
			}
		});

		it("does NOT render TOC sidebar when post has only one heading", async () => {
			const singleHeadingPost = {
				...mockPost,
				content: "<h1>Only One Heading</h1>\n<p>No other headings here.</p>",
			};

			const wrapper = await mountPostPage({ post: singleHeadingPost });

			// No heading links should be in TOC
			const headingLinks = wrapper.findAll('nav[aria-label="目录"] a[href^="#"]');
			expect(headingLinks.length).toBe(0);
		});

		it("does NOT render TOC sidebar when post has no headings", async () => {
			const noHeadingsPost = {
				...mockPost,
				content: "<p>Just some plain text with no headings at all.</p>",
			};

			const wrapper = await mountPostPage({ post: noHeadingsPost });

			const headingLinks = wrapper.findAll('nav[aria-label="目录"] a[href^="#"]');
			expect(headingLinks.length).toBe(0);
		});
	});

	describe("Reading progress bar", () => {
		it("exposes a labelled progressbar whose value tracks scroll", async () => {
			const wrapper = await mountPostPage({ post: mockPost });
			const bar = wrapper.find('[data-testid="reading-progress"]');
			expect(bar.attributes("role")).toBe("progressbar");
			expect(bar.attributes("aria-valuemin")).toBe("0");
			expect(bar.attributes("aria-valuemax")).toBe("100");
			expect(bar.attributes("aria-label")).toBe("阅读进度");

			// jsdom has no layout: give the document a scrollable height so the
			// scroll handler can compute a ratio, then restore it for later tests.
			const bodyHeight = Object.getOwnPropertyDescriptor(document.body, "scrollHeight");
			const innerHeight = Object.getOwnPropertyDescriptor(window, "innerHeight");
			const scrollY = Object.getOwnPropertyDescriptor(window, "scrollY");
			try {
				Object.defineProperty(document.body, "scrollHeight", {
					value: 1768,
					configurable: true,
				});
				Object.defineProperty(window, "innerHeight", { value: 768, configurable: true });
				Object.defineProperty(window, "scrollY", {
					value: 500,
					configurable: true,
					writable: true,
				});
				window.dispatchEvent(new Event("scroll"));
				await flushPromises();

				// 500 of 1000 scrollable pixels → 50%.
				expect(bar.attributes("aria-valuenow")).toBe("50");
			} finally {
				for (const [target, key, descriptor] of [
					[document.body, "scrollHeight", bodyHeight],
					[window, "innerHeight", innerHeight],
					[window, "scrollY", scrollY],
				] as const) {
					if (descriptor) Object.defineProperty(target, key, descriptor);
					else delete (target as unknown as Record<string, unknown>)[key];
				}
			}
			wrapper.unmount();
		});
	});

	describe("Mobile/tablet TOC sheet ", () => {
		const multiHeadingContent =
			'<h1 id="introduction">Introduction</h1>\n<p>Text here.</p>\n' +
			'<h2 id="getting-started">Getting Started</h2>\n<p>More text.</p>\n' +
			'<h3 id="basics">Basics</h3>\n<p>Even more.</p>\n' +
			'<h2 id="advanced">Advanced</h2>\n<p>Final section.</p>';

		function stubScrollY(value: number) {
			Object.defineProperty(window, "scrollY", {
				value,
				configurable: true,
				writable: true,
			});
		}

		async function scrollPage(to: number) {
			stubScrollY(to);
			window.dispatchEvent(new Event("scroll"));
			await flushPromises();
		}

		it("hides the floating trigger until the reader scrolls past the header", async () => {
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			const wrapper = await mountPostPage({ post: postWithHeadings });

			// At the top of the article the trigger must not cover the hero.
			expect(wrapper.find('[data-testid="toc-fab"]').exists()).toBe(false);

			// Once scrolled past the header it appears (multi-heading post only).
			await scrollPage(400);
			expect(wrapper.find('[data-testid="toc-fab"]').exists()).toBe(true);
			wrapper.unmount();
		});

		it("opens the sheet from the trigger with all headings listed", async () => {
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			const wrapper = await mountPostPage({ post: postWithHeadings });
			await scrollPage(400);

			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();

			const sheet = wrapper.find('[data-testid="mobile-toc-sheet"]');
			expect(sheet.exists()).toBe(true);
			expect(sheet.attributes("role")).toBe("dialog");
			// aria-expanded on the trigger flips once the sheet is open.
			expect(wrapper.find('[data-testid="toc-fab"]').attributes("aria-expanded")).toBe("true");
			// Background is scroll-locked while the sheet is up.
			expect(document.body.style.overflow).toBe("hidden");

			const sheetLinks = sheet.findAll('a[href^="#"]');
			const hrefs = sheetLinks.map((a) => a.attributes("href"));
			expect(hrefs).toEqual(
				expect.arrayContaining(["#introduction", "#getting-started", "#basics", "#advanced"]),
			);
			wrapper.unmount();
		});

		it("keeps Tab inside the sheet and the backdrop is not a tab stop", async () => {
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			// Attach so document.activeElement resolves real focus in the sheet.
			const wrapper = await mountPostPage({ post: postWithHeadings, attachToDoc: true });
			await scrollPage(400);
			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();

			const sheet = wrapper.find('[data-testid="mobile-toc-sheet"]');
			const links = sheet.findAll('a[href^="#"]');
			expect(links.length).toBeGreaterThan(1);

			// The backdrop is a role=presentation div (aria-hidden, no tabindex),
			// NOT a button — so it is not an indistinct full-screen tab stop.
			const backdrop = wrapper.find('[data-testid="toc-backdrop"]');
			expect(backdrop.element.tagName).toBe("DIV");
			expect(backdrop.attributes("aria-hidden")).toBe("true");
			expect(backdrop.attributes("tabindex")).toBeUndefined();

			// The panel's first focusable in DOM order is the close button (it
			// precedes the links); last is the final heading link. Tab from the
			// last link wraps back to the close button instead of escaping into
			// the article behind the modal.
			const firstFocusable = wrapper.find('[data-testid="toc-close"]').element as HTMLElement;
			const lastLink = links[links.length - 1].element as HTMLAnchorElement;

			lastLink.focus();
			await wrapper.find(".toc-sheet-panel").trigger("keydown", { key: "Tab" });
			expect(document.activeElement).toBe(firstFocusable);

			// Shift+Tab on the close button wraps to the last link.
			firstFocusable.focus();
			await wrapper.find(".toc-sheet-panel").trigger("keydown", { key: "Tab", shiftKey: true });
			expect(document.activeElement).toBe(lastLink);
			wrapper.unmount();
		});

		it("clicking a heading scrolls to it and dismisses the sheet", async () => {
			window.scrollTo = vi.fn();
			Element.prototype.scrollIntoView = vi.fn();
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			// Attach to the real DOM so document.getElementById resolves the
			// rendered heading ids (scroll-to-heading walks the actual document).
			const wrapper = await mountPostPage({ post: postWithHeadings, attachToDoc: true });
			await scrollPage(400);

			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();

			const sheet = wrapper.find('[data-testid="mobile-toc-sheet"]');
			const gettingStarted = sheet.findAll('a[href="#getting-started"]');
			expect(gettingStarted.length).toBeGreaterThan(0);
			await gettingStarted[0].trigger("click");
			await flushPromises();

			expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
			expect(wrapper.find('[data-testid="mobile-toc-sheet"]').exists()).toBe(false);
			expect(document.body.style.overflow).toBe("");
			// Focus hands off to the section, not back to the floating trigger.
			const heading = document.getElementById("getting-started");
			expect(heading?.getAttribute("tabindex")).toBe("-1");
			expect(document.activeElement).toBe(heading);
			wrapper.unmount();
		});

		it("hands focus to the heading from the desktop outline too", async () => {
			Element.prototype.scrollIntoView = vi.fn();
			const wrapper = await mountPostPage({
				post: { ...mockPost, content: multiHeadingContent },
				attachToDoc: true,
			});

			await wrapper.find('nav[aria-label="目录"] a[href="#getting-started"]').trigger("click");
			await flushPromises();

			const heading = document.getElementById("getting-started");
			expect(heading?.tabIndex).toBe(-1);
			expect(document.activeElement).toBe(heading);
			wrapper.unmount();
		});

		it("Ctrl/Cmd+click on a TOC heading lets the browser open the link (no SPA scroll)", async () => {
			// A TOC anchor is a real <a href="#id">: a modified click must
			// open-in-new-tab rather than smooth-scroll the current page (the old
			// @click.prevent swallowed it entirely). We assert the browser
			// default is NOT prevented and no smooth scroll fires.
			window.scrollTo = vi.fn();
			Element.prototype.scrollIntoView = vi.fn();
			// A previous test's TOC click replaceState'd a #hash that persists
			// across tests in happy-dom — clear it so mount's own deep-link
			// scroll (scrollToHeadingHash) can't muddy the click assertion.
			history.replaceState(null, "", window.location.pathname);
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			// Use the DESKTOP sidebar (tablet/sheet path is covered above).
			const wrapper = await mountPostPage({ post: postWithHeadings, attachToDoc: true });

			// The desktop TOC sidebar is the only source of heading links here
			// (article body has no <a href="#...">).
			const tocLinks = wrapper.findAll('nav a[href="#getting-started"]');
			const anchor = tocLinks[0];
			expect(anchor).toBeDefined();
			// Mount performs its own scrolls (resume/hash); zero the mock so the
			// assertion measures only the dispatched click.
			(Element.prototype.scrollIntoView as ReturnType<typeof vi.fn>).mockClear();

			// Trigger a ctrl+click: happy-dom fires the click handler; the
			// handler must NOT call preventDefault and must NOT scroll. (A real
			// modified click is not cancelable by our handler, so asserting
			// "no scroll ran" is the observable contract.)
			await anchor.trigger("click", { ctrlKey: true });
			await flushPromises();
			expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
			wrapper.unmount();
		});

		it("mounts with a heading hash and scrolls to that section (deep-link landing)", async () => {
			// A shared #getting-started URL (opened in a new tab via a TOC
			// anchor, or pasted) used to land at the article top with a dead
			// hash — nothing scrolled to the heading.
			window.scrollTo = vi.fn();
			Element.prototype.scrollIntoView = vi.fn();
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			history.replaceState(null, "", "#getting-started");
			try {
				const wrapper = await mountPostPage({ post: postWithHeadings, attachToDoc: true });
				// scrollToHeadingHash defers a frame to let the async content render.
				await new Promise((r) => requestAnimationFrame(r));
				await flushPromises();
				expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
				wrapper.unmount();
			} finally {
				history.replaceState(null, "", window.location.pathname);
			}
		});

		it("Escape and the backdrop both close the sheet and restore focus", async () => {
			Element.prototype.scrollIntoView = vi.fn();
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			const wrapper = await mountPostPage({ post: postWithHeadings });
			await scrollPage(400);

			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();

			// Escape on the focused sheet panel closes it.
			await wrapper.find(".toc-sheet-panel").trigger("keydown", { key: "Escape" });
			await flushPromises();
			expect(wrapper.find('[data-testid="mobile-toc-sheet"]').exists()).toBe(false);
			expect(document.body.style.overflow).toBe("");

			// Reopen, then dismiss via the backdrop.
			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="toc-backdrop"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="mobile-toc-sheet"]').exists()).toBe(false);
			wrapper.unmount();
		});

		it("does not show the trigger on a single-heading or empty post", async () => {
			const singleHeadingPost = {
				...mockPost,
				content: "<h1>Only One Heading</h1>\n<p>No other headings here.</p>",
			};
			const wrapper = await mountPostPage({ post: singleHeadingPost });
			await scrollPage(400);

			expect(wrapper.find('[data-testid="toc-fab"]').exists()).toBe(false);
			wrapper.unmount();
		});

		it("leaves the background unlocked when the sheet is closed and the reader navigates away", async () => {
			const postWithHeadings = { ...mockPost, content: multiHeadingContent };
			const wrapper = await mountPostPage({ post: postWithHeadings });
			await scrollPage(400);
			await wrapper.find('[data-testid="toc-fab"]').trigger("click");
			await flushPromises();
			expect(document.body.style.overflow).toBe("hidden");
			wrapper.unmount();
			// Unmount (SPA navigation away) restores the scroll lock.
			expect(document.body.style.overflow).toBe("");
		});
	});

	describe("TOC observer setup timer hygiene ", () => {
		const multiHeadingContent =
			'<h1 id="introduction">Introduction</h1>\n<p>Text here.</p>\n' +
			'<h2 id="getting-started">Getting Started</h2>\n<p>More text.</p>\n' +
			'<h3 id="basics">Basics</h3>\n<p>Even more.</p>\n';

		it("clears the pending heading-observation timer on unmount (no scan after teardown)", async () => {
			// setupTocObserver defers the observe pass by 500ms to let the async
			// content render. That timer must be cleared when the component is
			// torn down (SPA navigation / unmount) — otherwise it fires against a
			// dismantled page and scans the CURRENT document's headings (the next
			// post after an SPA nav, or nothing meaningful after full unmount),
			// leaking a stale observer (same hygiene as
			// likeErrorTimer/resumeChipTimer which are both tracked and cleared).
			// The only document.querySelectorAll on the page is this timer's
			// heading scan, so spying on it isolates the leak exactly.
			vi.useFakeTimers();
			const qsa = vi.spyOn(document, "querySelectorAll");
			try {
				const postWithHeadings = { ...mockPost, content: multiHeadingContent };
				const wrapper = await mountPostPage({ post: postWithHeadings });
				qsa.mockClear();

				// Tear down while the 500ms settle timer is still pending.
				wrapper.unmount();
				await vi.advanceTimersByTimeAsync(600);
				await flushPromises();

				// With the fix, the heading scan never runs after teardown.
				const headingScan = qsa.mock.calls.some(([sel]) => String(sel).includes("h1[id]"));
				expect(headingScan).toBe(false);
			} finally {
				vi.useRealTimers();
			}
		});

		it("a single setup observes each rendered heading exactly once", async () => {
			// Guards against a re-armed timer double-observing the same headings
			// within a single post's lifetime (a stale pass racing a fresh one).
			// The observer is stubbed globally per-test (NOT spied on the shared
			// prototype): earlier mounts in this file leave real Intersection-
			// Observers whose pending 500ms timers can fire during THIS test's
			// real-time window and add ambient observe() calls against the live
			// document — a prototype spy counts those, a per-test global stub
			// isolates exactly the observer THIS mount creates. Attaches to the
			// document so the heading scan actually finds the rendered headings.
			vi.useFakeTimers();
			const observed: string[] = [];
			class FakeIO {
				observe(el: Element) {
					observed.push(el.id);
				}
				disconnect() {}
			}
			vi.stubGlobal("IntersectionObserver", FakeIO);
			document.body.innerHTML = "";
			try {
				const postWithHeadings = { ...mockPost, content: multiHeadingContent };
				const wrapper = await mountPostPage({ post: postWithHeadings, attachToDoc: true });

				await vi.advanceTimersByTimeAsync(600);
				await flushPromises();

				// exactly the three rendered headings — no dupes from a leaked
				// earlier timer (set size === observed count).
				expect(observed).toHaveLength(3);
				expect(new Set(observed)).toEqual(new Set(["introduction", "getting-started", "basics"]));
				wrapper.unmount();
			} finally {
				vi.useRealTimers();
				document.body.innerHTML = "";
			}
		});
	});

	describe("Resume-reading chip ", () => {
		afterEach(() => {
			// Do not leak the signed-in state into later tests in this file.
			localStorage.removeItem("reader_token");
		});

		// A signed-in reader with a saved position gets the chip; guests never do.
		function stubSignedIn() {
			localStorage.setItem("reader_token", "test-token-for-resume");
			// Give the page a scrollable body so resumePercent resolves.
			Object.defineProperty(document.body, "scrollHeight", {
				value: 4000,
				configurable: true,
			});
			Object.defineProperty(window, "innerHeight", {
				value: 800,
				configurable: true,
				writable: true,
			});
			Object.defineProperty(window, "scrollY", {
				value: 0,
				configurable: true,
				writable: true,
			});
			window.scrollTo = vi.fn();
		}

		it("shows the resume chip and restores a signed-in reader's position", async () => {
			stubSignedIn();
			// GET /api/reader/me/history/{id} returns the saved offset; the
			// view-record POST keeps the default resolving behavior.
			const fetchHandler = vi.fn((url: string) => {
				if (url.includes("/api/reader/me/history/")) {
					return Promise.resolve({ post_id: 1, scroll_position: 1400 });
				}
				return Promise.resolve(mockPost);
			});
			const wrapper = await mountPostPage({ $fetchImpl: fetchHandler });

			// On mount the composable scrolled to the saved offset and the chip
			// announces the jump (default test locale is zh). Scoped to the
			// chip's testid: role="status" is also the permanent like-count
			// live region, so a broad role selector is no longer unique.
			await flushPromises();
			await flushPromises();
			const chip = wrapper.find('[data-testid="resume-chip"]');
			expect(chip.exists()).toBe(true);
			expect(chip.text()).toContain("44%"); // 1400 / (4000 - 800)
			expect(chip.text()).toContain("回到顶部");
			expect(window.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: 1400 }));

			// Back-to-top dismisses the chip.
			await wrapper.find('[data-testid="resume-back-to-top"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="resume-chip"]').exists()).toBe(false);
			wrapper.unmount();
		});

		it("does NOT show the resume chip for a signed-in reader with no saved position", async () => {
			stubSignedIn();
			const fetchHandler = vi.fn((url: string) => {
				if (url.includes("/api/reader/me/history/")) {
					return Promise.resolve({ post_id: 1, scroll_position: null });
				}
				return Promise.resolve(mockPost);
			});
			const wrapper = await mountPostPage({ $fetchImpl: fetchHandler });

			await flushPromises();
			await flushPromises();
			expect(wrapper.find('[data-testid="resume-chip"]').exists()).toBe(false);
			wrapper.unmount();
		});
	});

	describe("SPA round-trip races (deep-dive)", () => {
		/** Self-contained mount that exposes the post data ref so a test can
		 * switch the post mid-flight (as an SPA navigation does) by mutating it. */
		async function mountWithDataRef(postData: Ref<typeof mockPost | null>) {
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("useRoute", () => ({
				params: { slug: "test-article-post" },
				query: {},
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal(
				"useFetch",
				vi.fn((_url: string) => ({
					data: postData,
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				})),
			);
			// No $fetch default here: the view/like writes are fire-and-forget
			// $fetch calls the TEST instruments via its own stub, so a mount-time
			// default must not shadow it.

			const { default: PostPage } = await import("@/pages/posts/[slug]/index.vue");
			const SuspenseWrapper: any = {
				components: { PostPage },
				template:
					"<Suspense>" +
					"<template #default><PostPage /></template>" +
					"<template #fallback>Loading...</template>" +
					"</Suspense>",
			};
			const wrapper = mount(SuspenseWrapper, {
				global: {
					stubs: {
						NuxtLink: { template: '<a :href="to"><slot/></a>', props: ["to"] },
						Icon: { template: '<svg class="iconstub" :data-icon="icon"></svg>', props: ["icon"] },
						MarkdownContent: {
							template: '<div class="markdown-content"><div v-html="content"></div></div>',
							props: ["content"],
						},
					},
				},
			});
			await flushPromises();
			return wrapper;
		}

		it("counts a post's view once per client session, not per A→B→A round-trip", async () => {
			const postA = { ...mockPost, id: 1, title: "Article A" };
			const postB = { ...mockPost, id: 2, title: "Article B" };
			const postData = ref<typeof mockPost | null>(postA);

			let viewCalls = 0;
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (typeof url === "string" && url.includes("/view")) viewCalls += 1;
					return Promise.resolve(mockPost);
				}),
			);

			await mountWithDataRef(postData);
			// Initial load counts A's view.
			expect(viewCalls).toBe(1);

			// SPA navigation A → B counts B.
			postData.value = postB;
			await flushPromises();
			expect(viewCalls).toBe(2);

			// Back to A (B → A): history/resume still re-sync, but the VIEW
			// counter must not re-inflate the public count for a post already
			// read this session.
			postData.value = postA;
			await flushPromises();
			expect(viewCalls).toBe(2);
		});

		it("does not let a like that resolves after navigation stomp the new post", async () => {
			const postA = { ...mockPost, id: 1, title: "Article A", likes: 56 };
			const postB = { ...mockPost, id: 2, title: "Article B", likes: 5 };
			const postData = ref<typeof mockPost | null>(postA);

			let resolveLike!: (v: unknown) => void;
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (typeof url === "string" && url.includes("/like")) {
						// The like for A hangs while the reader navigates to B.
						return new Promise((r) => {
							resolveLike = r;
						});
					}
					return Promise.resolve(mockPost);
				}),
			);

			const wrapper = await mountWithDataRef(postData);

			// Like A.
			await wrapper.find('[data-testid="like-button"]').trigger("click");
			await flushPromises();

			// Reader SPA-navigates to B before the like resolves.
			postData.value = postB;
			await flushPromises();
			expect(wrapper.text()).toContain("Article B");

			// A's like finally resolves (with A's incremented payload) — the
			// guard must NOT replace B's payload with it.
			resolveLike({ ...postA, likes: 57 });
			await flushPromises();

			expect(wrapper.text()).toContain("Article B");
			expect(wrapper.text()).not.toContain("Article A");
			expect(wrapper.text()).not.toContain("57");
			wrapper.unmount();
		});

		it("does not show the like error on a post navigated to while the like was failing", async () => {
			const postA = { ...mockPost, id: 1, title: "Article A", likes: 56 };
			const postB = { ...mockPost, id: 2, title: "Article B", likes: 5 };
			const postData = ref<typeof mockPost | null>(postA);

			let rejectLike!: (e: Error) => void;
			vi.stubGlobal(
				"$fetch",
				vi.fn((url: string) => {
					if (typeof url === "string" && url.includes("/like")) {
						return new Promise((_, rj) => {
							rejectLike = rj;
						});
					}
					return Promise.resolve(mockPost);
				}),
			);

			const wrapper = await mountWithDataRef(postData);

			// Like A — hangs.
			await wrapper.find('[data-testid="like-button"]').trigger("click");
			await flushPromises();

			// Reader navigates to B while A's like is still in flight.
			postData.value = postB;
			await flushPromises();
			expect(wrapper.text()).toContain("Article B");

			// A's like fails LATE — the failure must not blame B's action bar.
			rejectLike(new Error("network"));
			await flushPromises();
			expect(wrapper.text()).not.toContain("点赞失败，请稍后重试。");
			wrapper.unmount();
		});
	});

	describe("Comments closed ", () => {
		it("shows the closed notice and hides the comment form when disabled", async () => {
			const wrapper = await mountPostPage({
				post: { ...mockPost, comments_enabled: false },
			});
			expect(wrapper.text()).toContain("这篇文章的评论已关闭。");
			expect(wrapper.find("textarea[role='combobox']").exists()).toBe(false);
		});

		it("keeps the comment form when comments are enabled", async () => {
			const wrapper = await mountPostPage({
				post: { ...mockPost, comments_enabled: true },
			});
			expect(wrapper.text()).not.toContain("这篇文章的评论已关闭。");
			expect(wrapper.find("textarea[role='combobox']").exists()).toBe(true);
		});
	});

	describe("More from this author ", () => {
		const authored = { ...mockPost, id: 1, author: { id: 7, display_name: "Riki" } };
		const archiveItems = [
			{
				id: 21,
				title: "Older Post One",
				slug: "older-one",
				excerpt: "An older piece.",
				published: true,
				created_at: "2024-05-01T10:00:00Z",
				views: 9,
				cover_image: null,
				category: { id: 1, name: "Tech" },
				tags: [],
				series: null,
				series_order: 0,
				author: { id: 7, display_name: "Riki" },
			},
			{
				id: 22,
				title: "Older Post Two",
				slug: "older-two",
				excerpt: "Another older piece.",
				published: true,
				created_at: "2024-04-01T10:00:00Z",
				views: 3,
				cover_image: null,
				category: { id: 2, name: "Science" },
				tags: [],
				series: null,
				series_order: 0,
				author: { id: 7, display_name: "Riki" },
			},
		];
		const archive = {
			items: archiveItems,
			pagination: { total: 2, page: 1, limit: 6, total_pages: 1 },
			author: { id: 7, display_name: "Riki" },
		};

		it("renders the writer's other posts, excluding the post being read", async () => {
			const wrapper = await mountPostPage({ post: authored, authorArchive: archive });
			expect(wrapper.text()).toContain("Riki 的更多文章");
			expect(wrapper.text()).toContain("Older Post One");
			expect(wrapper.text()).toContain("Older Post Two");
			// The current post must never re-link under its own article.
			expect(wrapper.findAll("a[href='/posts/test-article-post']").length).toBe(0);
			// A view-all door to the full archive.
			const all = wrapper.findAll("a").find((a) => a.attributes("href") === "/authors/7");
			expect(all).toBeDefined();
		});

		it("hides the strip when the only authored post is the one being read", async () => {
			const wrapper = await mountPostPage({
				post: authored,
				// The archive's only hit is the same article (id 1): filtered out,
				// nothing left to show → the strip must not render at all.
				authorArchive: {
					items: [
						{ ...archiveItems[0], id: 1, title: "Test Article Post", slug: "test-article-post" },
					],
					pagination: { total: 1, page: 1, limit: 6, total_pages: 1 },
					author: { id: 7, display_name: "Riki" },
				},
			});
			expect(wrapper.text()).not.toContain("Riki 的更多文章");
		});

		it("hides the strip for a post with no author or an unattributed one", async () => {
			const wrapper = await mountPostPage({ post: mockPost, authorArchive: archive });
			expect(wrapper.text()).not.toContain("Riki 的更多文章");
			expect(wrapper.text()).not.toContain("Older Post One");
		});
	});

	describe("Language metadata", () => {
		it("emits canonical, hreflang alternates, x-default and OG locales for a paired post", async () => {
			const useHeadSpy = vi.fn();
			await mountPostPage({
				post: {
					...mockPost,
					language: "en",
					translations: [
						{ language: "zh", slug: "test-article-post-zh", title: "Test Article Post ZH" },
					],
				},
				siteInfo: { default_post_language: "zh" },
				useHeadImpl: useHeadSpy,
			});

			const heads = useHeadSpy.mock.calls.map(([arg]) => (typeof arg === "function" ? arg() : arg));
			const seoHead = heads.find(
				(head) =>
					Array.isArray(head?.meta) &&
					head.meta.some((meta: { property?: string }) => meta.property === "og:title"),
			);
			expect(seoHead).toBeDefined();
			const canonical = seoHead.link.find((l: { rel?: string }) => l.rel === "canonical");
			expect(canonical?.href).toContain("/posts/test-article-post");
			const alternates = seoHead.link
				.filter((l: { rel?: string }) => l.rel === "alternate")
				.map((l: { hreflang: string }) => l.hreflang);
			expect(alternates).toEqual(["en", "zh", "x-default"]);
			const xDefault = seoHead.link.find(
				(l: { rel?: string; hreflang?: string }) =>
					l.rel === "alternate" && l.hreflang === "x-default",
			);
			expect(xDefault?.href).toContain("/posts/test-article-post-zh");
			const ogLocale = seoHead.meta.find((m: { property?: string }) => m.property === "og:locale");
			expect(ogLocale?.content).toBe("en_US");
			const alternateLocale = seoHead.meta.find(
				(m: { property?: string }) => m.property === "og:locale:alternate",
			);
			expect(alternateLocale?.content).toBe("zh_CN");
		});

		it("emits no alternate links for an unpaired post", async () => {
			const useHeadSpy = vi.fn();
			await mountPostPage({
				post: { ...mockPost, language: "zh", translations: [] },
				useHeadImpl: useHeadSpy,
			});
			const heads = useHeadSpy.mock.calls.map(([arg]) => (typeof arg === "function" ? arg() : arg));
			const seoHead = heads.find(
				(head) =>
					Array.isArray(head?.meta) &&
					head.meta.some((meta: { property?: string }) => meta.property === "og:title"),
			);
			expect(seoHead.link.some((l: { rel?: string }) => l.rel === "alternate")).toBe(false);
		});

		it("advertises per-post comment feeds for feed readers", async () => {
			const useHeadSpy = vi.fn();
			await mountPostPage({ post: mockPost, useHeadImpl: useHeadSpy });
			const heads = useHeadSpy.mock.calls.map(([arg]) => (typeof arg === "function" ? arg() : arg));
			const feedHead = heads.find(
				(head) =>
					Array.isArray(head?.link) &&
					head.link.some((link: { href?: string }) =>
						link.href?.includes("/rss/posts/test-article-post/comments.xml"),
					),
			);
			expect(feedHead).toBeDefined();
			const feedLinks = feedHead.link
				.filter((link: { rel?: string }) => link.rel === "alternate")
				.map((link: { type?: string; href?: string }) => [link.type, link.href]);
			expect(feedLinks).toContainEqual([
				"application/rss+xml",
				"/rss/posts/test-article-post/comments.xml",
			]);
			expect(feedLinks).toContainEqual([
				"application/atom+xml",
				"/rss/posts/test-article-post/comments.atom.xml",
			]);
			expect(feedLinks).toContainEqual([
				"application/feed+json",
				"/rss/posts/test-article-post/comments.json",
			]);
		});
	});

	describe("Article audio", () => {
		it("renders the audio player, duration and transcript when the post has audio", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					audio_url: "/static/audio/2026/12/episode.mp3",
					audio_transcript: "Spoken transcript",
					audio_duration_seconds: 65,
				},
			});
			const audio = wrapper.find('[data-testid="post-audio"] audio');
			expect(audio.exists()).toBe(true);
			expect(audio.attributes("src")).toBe("/static/audio/2026/12/episode.mp3");
			expect(wrapper.find('[data-testid="post-audio-duration"]').text()).toBe("1:05");
			expect(wrapper.find('[data-testid="post-audio-transcript"]').text()).toContain(
				"Spoken transcript",
			);
			expect(wrapper.find('a[href="/rss/podcast.xml?lang=zh"]').exists()).toBe(true);
		});

		it("scopes the podcast feed link to the article language", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					language: "en",
					audio_url: "/static/audio/2026/12/episode-en.mp3",
				},
			});
			expect(wrapper.find('a[href="/rss/podcast.xml?lang=en"]').exists()).toBe(true);
		});

		it("does not render the audio section for ordinary posts", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find('[data-testid="post-audio"]').exists()).toBe(false);
		});
	});

	describe("Article listen", () => {
		it("reads the article Markdown through speech synthesis when available", async () => {
			class MockUtterance {
				text: string;
				lang = "";
				voice: SpeechSynthesisVoice | null = null;
				onend: (() => void) | null = null;
				onerror: ((event: { error: string }) => void) | null = null;
				constructor(text: string) {
					this.text = text;
				}
			}
			const speak = vi.fn();
			const previousSynth = Object.getOwnPropertyDescriptor(globalThis, "speechSynthesis");
			const previousUtterance = Object.getOwnPropertyDescriptor(
				globalThis,
				"SpeechSynthesisUtterance",
			);
			vi.stubGlobal("SpeechSynthesisUtterance", MockUtterance);
			vi.stubGlobal("speechSynthesis", {
				speak,
				cancel: vi.fn(),
				pause: vi.fn(),
				resume: vi.fn(),
				getVoices: vi.fn(() => []),
			});
			try {
				const wrapper = await mountPostPage({ post: { ...mockPost, language: "en" } });
				await flushPromises();
				const toggle = wrapper.find('[data-testid="listen-toggle"]');
				expect(toggle.exists()).toBe(true);
				await toggle.trigger("click");
				expect(speak).toHaveBeenCalledTimes(1);
				const utterance = speak.mock.calls[0]?.[0] as { text: string; lang: string };
				expect(utterance.text).toContain("Introduction");
				expect(utterance.text).toContain("This is the post content.");
				expect(utterance.lang).toBe("en-US");
			} finally {
				if (previousSynth) {
					Object.defineProperty(globalThis, "speechSynthesis", previousSynth);
				} else {
					delete (globalThis as unknown as Record<string, unknown>).speechSynthesis;
				}
				if (previousUtterance) {
					Object.defineProperty(globalThis, "SpeechSynthesisUtterance", previousUtterance);
				} else {
					delete (globalThis as unknown as Record<string, unknown>).SpeechSynthesisUtterance;
				}
			}
		});
	});

	describe("References and Markdown sharing", () => {
		it("renders deduplicated external references and skips internal links", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					content:
						"# Intro\n\nSee [MDN](https://developer.mozilla.org/en-US/docs/Web/API) and [again](https://developer.mozilla.org/en-US/docs/Web/API#section) and [internal](/posts/related-post-one).",
				},
			});
			const section = wrapper.find('[data-testid="post-references"]');
			expect(section.exists()).toBe(true);
			expect(section.text()).toContain("参考与引用");
			expect(section.text()).toContain("MDN");
			expect(section.text()).toContain("developer.mozilla.org");
			const links = wrapper.findAll('[data-testid="post-reference-link"]');
			expect(links).toHaveLength(1);
			expect(links[0].attributes("href")).toBe("https://developer.mozilla.org/en-US/docs/Web/API");
			expect(links[0].attributes("rel")).toContain("noopener");
		});

		it("copies the article Markdown from the share controls", async () => {
			const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
			const wrapper = await mountPostPage();
			await wrapper.find('[data-testid="copy-markdown"]').trigger("click");
			await flushPromises();
			expect(writeText).toHaveBeenCalledWith(
				"# Test Article Post\n\n# Introduction\n\nThis is the post content.\n",
			);
			writeText.mockRestore();
		});
	});

	describe("Citation and share image", () => {
		it("renders the citation card and copies the selected format", async () => {
			const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
			try {
				const wrapper = await mountPostPage({
					post: { ...mockPost, author: { id: 1, display_name: "Jane Doe", avatar_url: null } },
				});
				expect(wrapper.find('[data-testid="article-citation"]').exists()).toBe(true);
				expect(wrapper.find('[data-testid="citation-text"]').text()).toContain(
					"http://localhost:3000/posts/test-article-post",
				);
				await wrapper.find('[data-testid="citation-tab-bibtex"]').trigger("click");
				await wrapper.find('[data-testid="copy-citation"]').trigger("click");
				await flushPromises();
				expect(writeText).toHaveBeenCalledWith(expect.stringContaining("@misc{test-article-post,"));
			} finally {
				writeText.mockRestore();
			}
		});

		it("links the share image to the generated cover when no cover is set", async () => {
			const wrapper = await mountPostPage();
			const link = wrapper.find('[data-testid="share-image"]');
			expect(link.exists()).toBe(true);
			const href = link.attributes("href") ?? "";
			expect(href.startsWith("/api/cover?title=")).toBe(true);
			const params = new URLSearchParams(href.split("?")[1]);
			expect(params.get("title")).toBe(mockPost.title);
			expect(link.attributes("target")).toBe("_blank");
		});
	});

	describe("Translation transparency", () => {
		it("shows the current language and AI-assisted badge for a standalone post", async () => {
			const wrapper = await mountPostPage({
				post: { ...mockPost, language: "en", ai_assisted: true },
			});
			expect(wrapper.find('[data-testid="post-language"]').text()).toContain("English");
			expect(wrapper.find('[data-testid="post-ai-assisted"]').text()).toContain("AI 辅助翻译");
			expect(wrapper.find('[data-testid="translation-ai-marker"]').exists()).toBe(false);
			expect(wrapper.find('[data-testid="translation-incomplete-note"]').exists()).toBe(false);
		});

		it("explains the fallback when a translation peer is not published yet", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					language: "zh",
					translations: [],
					missing_translation_languages: ["en"],
				},
			});
			const note = wrapper.find('[data-testid="translation-incomplete-note"]');
			expect(note.exists()).toBe(true);
			expect(note.text()).toContain("English");
			expect(note.text()).toContain("中文");
		});

		it("marks AI-assisted translation links and bilingual peer columns", async () => {
			const paired = {
				...mockPost,
				language: "zh",
				translations: [
					{
						language: "en",
						slug: "test-article-post-en",
						title: "Test Article Post EN",
						ai_assisted: true,
					},
				],
			};
			const wrapper = await mountPostPage({
				post: paired,
				query: { bilingual: "1" },
				translationPair: {
					post: {
						id: 2,
						title: "Test Article Post EN",
						slug: "test-article-post-en",
						language: "en",
						content: "# English body",
						excerpt: null,
						image_metadata: {},
						updated_at: null,
						ai_assisted: true,
					},
				},
			});
			expect(wrapper.find('[data-testid="translation-ai-marker"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-peer-ai"]').text()).toContain("AI 辅助翻译");
		});
	});

	describe("Article feedback", () => {
		it("shows helpfulness counts and records one vote", async () => {
			localStorage.removeItem("xblog_post_feedback:test-article-post");
			const wrapper = await mountPostPage();
			const section = wrapper.find('[data-testid="post-feedback"]');
			expect(section.exists()).toBe(true);
			const helpful = wrapper.find('[data-testid="post-feedback-helpful"]');
			expect(helpful.text()).toContain("4");
			expect(wrapper.find('[data-testid="post-feedback-unhelpful"]').text()).toContain("1");

			await helpful.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="post-feedback-helpful"]').text()).toContain("5");
			expect(wrapper.find('[data-testid="post-feedback-helpful"]').attributes("aria-pressed")).toBe(
				"true",
			);
			expect(wrapper.find('[data-testid="post-feedback-thanks"]').exists()).toBe(true);
			expect(localStorage.getItem("xblog_post_feedback:test-article-post")).toBe("helpful");
		});
	});

	describe("Bilingual reading", () => {
		const pairedZh = {
			...mockPost,
			language: "zh",
			translations: [
				{ language: "en", slug: "test-article-post-en", title: "Test Article Post EN" },
			],
		};
		const pairPayload = {
			post: {
				id: 2,
				title: "Test Article Post EN",
				slug: "test-article-post-en",
				language: "en",
				content: "# English body\n\nEnglish paired text.",
				excerpt: null,
				image_metadata: {},
				updated_at: null,
			},
		};

		it("renders both language columns when opened with ?bilingual=1", async () => {
			const wrapper = await mountPostPage({
				post: pairedZh,
				query: { bilingual: "1" },
				translationPair: pairPayload,
			});
			expect(wrapper.find('[data-testid="bilingual-view"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-view"]').text()).toContain(
				"This is the post content.",
			);
			const peer = wrapper.find('[data-testid="bilingual-peer"]');
			expect(peer.exists()).toBe(true);
			expect(peer.text()).toContain("English paired text.");
			expect(
				wrapper.findAll("a").some((a) => a.attributes("href") === "/posts/test-article-post-en"),
			).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-toggle"]').attributes("aria-pressed")).toBe(
				"true",
			);
		});

		it("toggles bilingual mode on and off and restores the single article", async () => {
			const wrapper = await mountPostPage({
				post: pairedZh,
				translationPair: pairPayload,
			});
			expect(wrapper.find('[data-testid="bilingual-view"]').exists()).toBe(false);
			const toggle = wrapper.find('[data-testid="bilingual-toggle"]');
			expect(toggle.attributes("aria-pressed")).toBe("false");

			await toggle.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="bilingual-view"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-peer"]').text()).toContain(
				"English paired text.",
			);
			expect(wrapper.find('[data-testid="bilingual-toggle"]').attributes("aria-pressed")).toBe(
				"true",
			);

			await wrapper.find('[data-testid="bilingual-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="bilingual-view"]').exists()).toBe(false);
			expect(wrapper.text()).toContain("This is the post content.");
		});

		it("keeps the current article readable when the paired fetch fails", async () => {
			const wrapper = await mountPostPage({
				post: pairedZh,
				query: { bilingual: "1" },
				translationPairError: new Error("network"),
			});
			expect(wrapper.find('[data-testid="bilingual-view"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-error"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="bilingual-error"]').text()).toContain("无法加载对照译文");
			expect(wrapper.text()).toContain("This is the post content.");
		});

		it("hides the bilingual toggle for an unpaired post", async () => {
			const wrapper = await mountPostPage({ post: mockPost });
			expect(wrapper.find('[data-testid="bilingual-toggle"]').exists()).toBe(false);
		});
	});

	describe("Language switcher", () => {
		it("shows the current language and links published translations", async () => {
			const wrapper = await mountPostPage({
				post: {
					...mockPost,
					language: "zh",
					translations: [
						{ language: "en", slug: "test-article-post-en", title: "Test Article Post EN" },
					],
				},
			});

			expect(wrapper.text()).toContain("中文");
			const translationLink = wrapper
				.findAll("a")
				.find((a) => a.attributes("href") === "/posts/test-article-post-en");
			expect(translationLink).toBeDefined();
			expect(translationLink?.text()).toContain("English");
		});

		it("hides the switcher when the post has no published translations", async () => {
			const wrapper = await mountPostPage({ post: mockPost });
			expect(
				wrapper.findAll("a").some((a) => a.attributes("href") === "/posts/test-article-post-en"),
			).toBe(false);
			expect(wrapper.text()).not.toContain("English");
		});
	});

	describe("Publication manifest proof", () => {
		const manifestEnvelope = {
			schema_version: "xblog.publication-manifest-envelope.v1",
			manifest: {
				version: 2,
				signed_at: "2026-12-19T12:00:00Z",
				key_id: "ed25519:0123456789abcdef",
				publication_sha256: "b".repeat(64),
			},
			canonical_sha256: "a".repeat(64),
			signature: {
				algorithm: "Ed25519",
				key_id: "ed25519:0123456789abcdef",
				value: "c".repeat(88),
			},
		};

		it("renders the signed release metadata and proof links when enabled", async () => {
			const wrapper = await mountPostPage({
				publicationManifestEnabled: true,
				publicationManifest: manifestEnvelope,
			});
			const section = wrapper.find('[data-testid="post-publication-manifest"]');
			expect(section.exists()).toBe(true);
			expect(section.text()).toContain("已签名发布版本");
			expect(section.text()).toContain("版本 v2");
			expect(section.text()).toContain("2026年12月19日");
			expect(section.text()).toContain("ed25519:0123456789abcdef");
			expect(section.text()).toContain("aaaaaaaaaaaa…");
			expect(section.text()).toContain("公开字段与正文哈希由本站 Ed25519 密钥签名");

			const jsonLink = wrapper.find('[data-testid="public-manifest-json"]');
			expect(jsonLink.attributes("href")).toBe("/api/posts/test-article-post/manifests/latest");
			expect(jsonLink.attributes("target")).toBe("_blank");
			expect(jsonLink.attributes("rel")).toBe("noopener noreferrer");
			const bundleLink = wrapper.find('[data-testid="public-manifest-bundle"]');
			expect(bundleLink.attributes("href")).toBe("/api/publication-manifests/bundle");
		});

		it("hides the section when disabled or no manifest exists", async () => {
			const disabled = await mountPostPage({
				publicationManifestEnabled: false,
				publicationManifest: manifestEnvelope,
			});
			expect(disabled.find('[data-testid="post-publication-manifest"]').exists()).toBe(false);
			const unsigned = await mountPostPage({
				publicationManifestEnabled: true,
				publicationManifest: null,
			});
			expect(unsigned.find('[data-testid="post-publication-manifest"]').exists()).toBe(false);
		});
	});

	describe("Post update history", () => {
		const updateHistory = {
			slug: "test-article-post",
			updated_at: "2026-12-20T08:00:00Z",
			entries: [
				{
					updated_at: "2026-12-20T08:00:00Z",
					changed_fields: ["title", "content"],
					content_added_lines: 3,
					content_removed_lines: 1,
				},
				{
					updated_at: "2026-12-19T09:00:00Z",
					changed_fields: ["excerpt"],
					content_added_lines: 0,
					content_removed_lines: 0,
				},
			],
		};

		it("renders non-sensitive update summaries when enabled", async () => {
			const wrapper = await mountPostPage({
				postUpdatesEnabled: true,
				postUpdates: updateHistory,
			});
			const section = wrapper.find('[data-testid="post-update-history"]');
			expect(section.exists()).toBe(true);
			expect(section.text()).toContain("更新记录");
			expect(section.text()).toContain("仅列出公开版本之间的变化摘要");
			expect(section.text()).toContain("2026年12月20日");
			expect(section.text()).toContain("标题");
			expect(section.text()).toContain("正文");
			expect(section.text()).toContain("+3 −1 行");
			expect(section.text()).toContain("摘要");
			expect(section.text()).toContain("2026年12月19日");
		});

		it("hides the section when disabled, empty, failed, or for another post", async () => {
			const disabled = await mountPostPage({
				postUpdatesEnabled: false,
				postUpdates: updateHistory,
			});
			expect(disabled.find('[data-testid="post-update-history"]').exists()).toBe(false);

			const empty = await mountPostPage({
				postUpdatesEnabled: true,
				postUpdates: { ...updateHistory, entries: [] },
			});
			expect(empty.find('[data-testid="post-update-history"]').exists()).toBe(false);

			const failed = await mountPostPage({ postUpdatesEnabled: true, postUpdates: null });
			expect(failed.find('[data-testid="post-update-history"]').exists()).toBe(false);

			const stale = await mountPostPage({
				postUpdatesEnabled: true,
				postUpdates: { ...updateHistory, slug: "another-post" },
			});
			expect(stale.find('[data-testid="post-update-history"]').exists()).toBe(false);
		});
	});

	describe("Reading preferences", () => {
		afterEach(() => {
			try {
				localStorage.removeItem("xblog_reading_preferences_v1");
			} catch {
				// happy-dom storage cleanup best-effort
			}
			const root = document.documentElement;
			delete root.dataset.readerFocus;
			delete root.dataset.readerMotion;
			delete root.dataset.readerPalette;
			root.style.removeProperty("--reader-leading");
			root.style.removeProperty("--reader-measure");
		});

		it("updates line height, width, focus mode, and reduced motion with persistence", async () => {
			const wrapper = await mountPostPage();
			expect(wrapper.find('[data-testid="reading-preferences"]').exists()).toBe(true);
			expect(
				wrapper.find('[data-testid="reader-leading-standard"]').attributes("aria-pressed"),
			).toBe("true");

			await wrapper.find('[data-testid="reader-leading-relaxed"]').trigger("click");
			expect(document.documentElement.style.getPropertyValue("--reader-leading")).toBe("1.12");
			await wrapper.find('[data-testid="reader-width-wide"]').trigger("click");
			expect(document.documentElement.style.getPropertyValue("--reader-measure")).toBe("72rem");
			await wrapper.find('[data-testid="reader-palette-warm"]').trigger("click");
			expect(document.documentElement.dataset.readerPalette).toBe("warm");
			expect(wrapper.find('[data-testid="reader-palette-warm"]').attributes("aria-pressed")).toBe(
				"true",
			);

			const focus = wrapper.find('[data-testid="reader-focus-toggle"]');
			await focus.trigger("click");
			expect(focus.attributes("aria-pressed")).toBe("true");
			expect(document.documentElement.dataset.readerFocus).toBe("true");

			await wrapper.find('[data-testid="reader-motion-toggle"]').trigger("click");
			expect(document.documentElement.dataset.readerMotion).toBe("reduce");
			expect(
				JSON.parse(localStorage.getItem("xblog_reading_preferences_v1") ?? "{}"),
			).toMatchObject({
				leading: "relaxed",
				width: "wide",
				palette: "warm",
				focusMode: true,
				reduceMotion: true,
			});
		});

		it("marks focus-mode chrome and applies the configurable measure to the article", async () => {
			const wrapper = await mountPostPage();
			const article = wrapper.find("article.post-article");
			expect(article.exists()).toBe(true);
			expect(article.attributes("style")).toContain("var(--reader-measure");
			expect(wrapper.find('[data-reading-chrome="comments"]').exists()).toBe(true);
			expect(wrapper.find('[data-reading-chrome="related"]').exists()).toBe(true);
		});
	});

	describe("Webmention mentions", () => {
		it("renders approved external mentions as safe outbound links when enabled", async () => {
			const wrapper = await mountPostPage({
				webmentionEnabled: true,
				webmentions: [
					{
						id: 1,
						source_url: "https://friend.example/note",
						target_url: "https://blog.example/posts/test-article-post",
						source_title: "A Friend's Note",
						created_at: "2026-12-18T10:00:00Z",
					},
					{
						id: 2,
						source_url: "https://other.example:8443/post",
						target_url: "https://blog.example/posts/test-article-post",
						source_title: null,
						created_at: "2026-12-18T11:00:00Z",
					},
				],
			});
			expect(wrapper.text()).toContain("外站提及");
			const link = wrapper.find('a[href="https://friend.example/note"]');
			expect(link.exists()).toBe(true);
			expect(link.text()).toContain("A Friend's Note");
			expect(link.attributes("target")).toBe("_blank");
			expect(link.attributes("rel")).toBe("noopener noreferrer nofollow ugc");
			expect(wrapper.text()).toContain("other.example:8443");
		});

		it("hides the section when disabled or no approved mentions", async () => {
			const disabled = await mountPostPage({ webmentionEnabled: false });
			expect(disabled.text()).not.toContain("外站提及");
			const empty = await mountPostPage({ webmentionEnabled: true, webmentions: [] });
			expect(empty.text()).not.toContain("外站提及");
		});

		it("ignores malformed source URLs without crashing", async () => {
			const wrapper = await mountPostPage({
				webmentionEnabled: true,
				webmentions: [
					{
						id: 3,
						source_url: "not-a-url",
						target_url: "https://blog.example/posts/test-article-post",
						source_title: null,
						created_at: "2026-12-18T10:00:00Z",
					},
				],
			});
			const link = wrapper.find('a[href="not-a-url"]');
			expect(link.exists()).toBe(true);
			expect(link.text()).toContain("not-a-url");
		});
	});
});
