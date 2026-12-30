/**
 * Admin Post Editor Page Tests
 *
 * Tests the post editor page: creating new posts, editing existing posts,
 * form rendering, field interactions, submit handling, and cancel behavior.
 *
 * Mocks the api domain modules (posts, series, taxonomy, push) to test the
 * page in isolation. Uses a <Suspense> wrapper since the page uses `await`
 * composables in <script setup>.
 */

import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import MarkdownContent from "~~/components/MarkdownContent.vue";
import {
	readOfflinePostDraft,
	sanitizeOfflineDraftForm,
	writeOfflinePostDraft,
} from "~~/composables/useOfflinePostDraft";
import { mountWithSuspense as baseMountWithSuspense } from "./helpers.ts";

/**
 * Editor wrappers stay live across tests unless unmounted, and every live
 * editor instance keeps its per-instance 800ms autosave debounce timer armed
 * (a REAL timer in the non-fake-timer describes). A leaked timer firing
 * ~800ms of real time later — naturally within a full-dir run — calls
 * createAdminPost/updateAdminPost through the shared module mocks and makes
 * the fake-timer auto-save tests see 2 calls instead of 1.
 * Register every wrapper here and unmount them in the top-level afterEach so
 * onBeforeUnmount clears each debounce before it can misfire into later tests.
 */
const mountedWrappers: VueWrapper[] = [];
async function mountWithSuspense(PageComponent: any, stubs: Record<string, any> = {}) {
	const wrapper = await baseMountWithSuspense(PageComponent, stubs);
	mountedWrappers.push(wrapper);
	return wrapper;
}

const {
	mockFetchSiteInfo,
	mockFetchAdminCategories,
	mockFetchAdminTags,
	mockFetchAdminPost,
	mockFetchAdminSeries,
	mockCreateAdminPost,
	mockCreateAITranslationDraft,
	mockGenerateAIReview,
	mockGenerateAISummary,
	mockGetPublicationManifestStatus,
	mockIssuePublicationManifest,
	mockCreatePostPreviewLink,
	mockCreateTranslationDraft,
	mockLinkPostTranslation,
	mockUnlinkPostTranslation,
	mockListPostPreviewLinks,
	mockRevokePostPreviewLink,
	mockRevokeAllPostPreviewLinks,
	mockFetchAdminPostMarkdown,
	mockUpdateAdminPost,
	mockNotifyPushSubscribers,
	mockFetchPostRevisions,
	mockFetchPostRevisionDiff,
	mockRestorePostRevision,
	mockFetchPostViewsTrend,
	mockAdminAuthors,
	mockCurrentAdmin,
	mockListPostTemplates,
	mockApplyPostTemplate,
} = vi.hoisted(() => ({
	mockFetchSiteInfo: vi.fn(),
	mockFetchAdminCategories: vi.fn(),
	mockFetchAdminTags: vi.fn(),
	mockFetchAdminPost: vi.fn(),
	mockFetchAdminSeries: vi.fn(),
	mockCreateAdminPost: vi.fn(),
	mockCreateAITranslationDraft: vi.fn(),
	mockGenerateAIReview: vi.fn(),
	mockGenerateAISummary: vi.fn(),
	mockGetPublicationManifestStatus: vi.fn(),
	mockIssuePublicationManifest: vi.fn(),
	mockCreatePostPreviewLink: vi.fn(),
	mockCreateTranslationDraft: vi.fn(),
	mockLinkPostTranslation: vi.fn(),
	mockUnlinkPostTranslation: vi.fn(),
	mockListPostPreviewLinks: vi.fn(),
	mockRevokePostPreviewLink: vi.fn(),
	mockRevokeAllPostPreviewLinks: vi.fn(),
	mockFetchAdminPostMarkdown: vi.fn(),
	mockUpdateAdminPost: vi.fn(),
	mockNotifyPushSubscribers: vi.fn(),
	mockFetchPostRevisions: vi.fn(),
	mockFetchPostRevisionDiff: vi.fn(),
	mockRestorePostRevision: vi.fn(),
	mockFetchPostViewsTrend: vi.fn(),
	mockAdminAuthors: vi.fn(),
	mockCurrentAdmin: vi.fn(),
	mockListPostTemplates: vi.fn(),
	mockApplyPostTemplate: vi.fn(),
}));

vi.mock("~~/api/site", () => ({
	useSiteInfo: mockFetchSiteInfo,
}));
vi.mock("~~/api/admin/taxonomy", () => ({
	useAdminCategories: mockFetchAdminCategories,
	useAdminTags: mockFetchAdminTags,
}));
vi.mock("~~/api/admin/push", () => ({
	notifyPushSubscribers: mockNotifyPushSubscribers,
}));
vi.mock("~~/api/admin/posts", () => ({
	useAdminPost: mockFetchAdminPost,
	createAdminPost: mockCreateAdminPost,
	createAITranslationDraft: mockCreateAITranslationDraft,
	generateAIReview: mockGenerateAIReview,
	generateAISummary: mockGenerateAISummary,
	getPublicationManifestStatus: mockGetPublicationManifestStatus,
	issuePublicationManifest: mockIssuePublicationManifest,
	createPostPreviewLink: mockCreatePostPreviewLink,
	createTranslationDraft: mockCreateTranslationDraft,
	linkPostTranslation: mockLinkPostTranslation,
	unlinkPostTranslation: mockUnlinkPostTranslation,
	listPostPreviewLinks: mockListPostPreviewLinks,
	revokePostPreviewLink: mockRevokePostPreviewLink,
	revokeAllPostPreviewLinks: mockRevokeAllPostPreviewLinks,
	fetchAdminPostMarkdown: mockFetchAdminPostMarkdown,
	updateAdminPost: mockUpdateAdminPost,
	getPostRevisions: mockFetchPostRevisions,
	getPostRevisionDiff: mockFetchPostRevisionDiff,
	restorePostRevision: mockRestorePostRevision,
	getAdminPostViewsTrend: mockFetchPostViewsTrend,
}));
vi.mock("~~/api/admin/series", () => ({
	useAdminSeries: mockFetchAdminSeries,
}));
vi.mock("~~/api/admin/templates", () => ({
	listAdminPostTemplates: mockListPostTemplates,
	applyAdminPostTemplate: mockApplyPostTemplate,
}));
// Author attribution picker: the editor reads the pen-named
// admins + the current admin from /api/admin/users, mock both flat.
vi.mock("~~/api/admin/users", () => ({
	useAdminAuthors: mockAdminAuthors,
	useCurrentAdmin: mockCurrentAdmin,
}));

const runtimeFeatureFlags = vi.hoisted(() => ({
	aiTranslationEnabled: "1",
	aiSummaryEnabled: "1",
	aiReviewEnabled: "1",
	publicationManifestEnabled: "1",
}));
vi.stubGlobal("useRuntimeConfig", () => ({
	public: {
		apiUrl: "http://localhost:18888",
		aiTranslationEnabled: runtimeFeatureFlags.aiTranslationEnabled,
		aiSummaryEnabled: runtimeFeatureFlags.aiSummaryEnabled,
		aiReviewEnabled: runtimeFeatureFlags.aiReviewEnabled,
		publicationManifestEnabled: runtimeFeatureFlags.publicationManifestEnabled,
	},
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

// Capture the route-leave guard callback so we can exercise it directly
// (the unit-test mount has no active router, so onBeforeRouteLeave wouldn't
// otherwise be invocable).
let capturedRouteLeave: (() => boolean) | null = null;
vi.mock("vue-router", () => ({
	onBeforeRouteLeave: (cb: () => boolean) => {
		capturedRouteLeave = cb;
	},
}));

const mockCategories = [
	{ id: 1, name: "Tech" },
	{ id: 2, name: "Design" },
];
const mockTags = [
	{ id: 1, name: "React" },
	{ id: 2, name: "TypeScript" },
];

const mockExistingPost = {
	id: 1,
	title: "Existing Post",
	slug: "existing-post",
	language: "en",
	content: "# Existing Content",
	excerpt: "Existing excerpt",
	published: true,
	pinned: false,
	cover_image: null,
	category_id: 1,
	tag_ids: [1],
	// series fields
	series_id: 2,
	series_order: 3,
	series_title: "Deep Dive",
	series_slug: "deep-dive",
	created_at: "2024-01-01T00:00:00Z",
	updated_at: "2024-01-01T00:00:00Z",
};

const mockSeries = [
	{
		id: 1,
		title: "Nuxt 3 Essentials",
		slug: "nuxt-3-essentials",
		description: null,
		post_count: 1,
	},
	{ id: 2, title: "Deep Dive", slug: "deep-dive", description: null, post_count: 2 },
];

function setupRoute(id = "new") {
	vi.stubGlobal("useRoute", () => ({
		params: { id },
		query: {},
	}));
}

function setupMocks() {
	mockFetchSiteInfo.mockReturnValue({
		data: ref({ default_post_language: "zh" }),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockFetchAdminCategories.mockReturnValue({
		data: ref(mockCategories),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockFetchAdminTags.mockReturnValue({
		data: ref(mockTags),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockFetchAdminPost.mockReturnValue({
		data: ref(mockExistingPost),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockFetchAdminSeries.mockReturnValue({
		data: ref(mockSeries),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	// Author attribution: the writing admin (no pen name →
	// the picker labels them "me") and one other pen-named admin.
	mockCurrentAdmin.mockReturnValue({
		data: ref({
			id: 1,
			username: "admin",
			role: "editor",
			is_superuser: false,
			display_name: null,
		}),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockAdminAuthors.mockReturnValue({
		data: ref([{ id: 2, display_name: "Editor Pen" }]),
		pending: ref(false),
		error: ref(null),
		refresh: vi.fn(),
	});
	mockCreateAdminPost.mockResolvedValue({ id: 1 });
	mockCreateTranslationDraft.mockResolvedValue({ id: 9, language: "en" });
	mockCreateAITranslationDraft.mockResolvedValue({ id: 11, language: "en" });
	mockGenerateAISummary.mockResolvedValue({ excerpt: "AI suggested excerpt" });
	mockGetPublicationManifestStatus.mockResolvedValue({
		schema_version: "xblog.publication-manifest-status.v1",
		eligible: true,
		status: "unsigned",
		current_publication_sha256: "current-publication-sha",
		signing_key_id: "ed25519:abcdef0123456789",
		changed_fields: [],
		latest: null,
		versions: [],
	});
	mockIssuePublicationManifest.mockResolvedValue({
		reused: false,
		manifest: {
			schema_version: "xblog.publication-manifest-envelope.v1",
			manifest: {
				schema: "xblog.publication-manifest.v1",
				version: 1,
				key_id: "ed25519:abcdef0123456789",
				site_url: "https://blog.example",
				publication_sha256: "pubsha",
				signed_at: "2026-12-19T12:00:00Z",
				publication: {
					slug: "existing-post",
					content_sha256: "content",
				},
			},
			canonical_sha256: "canonical-sha-256-value",
			signature: {
				algorithm: "Ed25519",
				key_id: "ed25519:abcdef0123456789",
				value: "sig",
			},
		},
	});
	mockGenerateAIReview.mockResolvedValue({
		summary: "Overall clear",
		suggestions: [
			{
				category: "Clarity",
				priority: "high",
				issue: "The opening is dense",
				suggestion: "Split it into shorter sentences",
			},
			{
				category: "Structure",
				priority: "medium",
				issue: "No section headings",
				suggestion: "Add headings for each topic",
			},
		],
	});
	mockLinkPostTranslation.mockResolvedValue({
		translation_group_key: "group-key",
		translations: [
			{
				id: 2,
				title: "Linked Translation",
				slug: "linked-translation",
				language: "en",
				status: "draft",
			},
		],
	});
	mockUnlinkPostTranslation.mockResolvedValue(undefined);
	mockCreatePostPreviewLink.mockResolvedValue({
		id: 1,
		token: "preview-token",
		path: "/preview/preview-token",
		expires_at: "2026-12-21T00:00:00Z",
	});
	mockListPostPreviewLinks.mockResolvedValue({ items: [] });
	mockRevokePostPreviewLink.mockResolvedValue(undefined);
	mockRevokeAllPostPreviewLinks.mockResolvedValue({ revoked: 0 });
	mockUpdateAdminPost.mockResolvedValue({ id: 1 });
	mockFetchPostViewsTrend.mockResolvedValue(null);
	mockListPostTemplates.mockResolvedValue([
		{
			id: 7,
			name: "Weekly digest",
			description: "Recurring roundup",
			title: "Template title",
			slug: "template-slug",
			body: "# Template body",
			category_name: "Tech",
			tags: ["React", "TypeScript"],
			series_slug: "deep-dive",
			created_at: "2026-01-01T00:00:00",
			updated_at: "2026-01-01T00:00:00",
		},
	]);
	mockApplyPostTemplate.mockResolvedValue({
		template_id: 7,
		post_id: null,
		applied_fields: ["title", "slug", "body", "category", "tags", "series"],
		title: "Template title",
		slug: "template-slug",
		body: "# Template body",
		category_name: "Tech",
		category_id: 1,
		tags: ["React", "TypeScript"],
		tag_ids: [1, 2],
		series_slug: "deep-dive",
		series_id: 2,
	});
}

async function loadPage() {
	const { default: PostEditor } = await import("@/pages/admin/posts/[id].vue");
	return PostEditor;
}

describe("Admin Post Editor Page", () => {
	beforeEach(() => {
		localStorage.clear();
	});

	afterEach(() => {
		// Unmount any editor wrappers a test left live so their per-instance
		// real debounce timers are cleared — this runs after the
		// Draft auto-save describe's own fake-timer-aware unmount, so already-
		// unmounted wrappers here are safe no-ops.
		for (const wrapper of mountedWrappers.splice(0)) wrapper.unmount();
		localStorage.clear();
		vi.restoreAllMocks();
	});

	describe("Translations", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
			vi.stubGlobal(
				"navigateTo",
				vi.fn(() => Promise.resolve()),
			);
		});

		it("lists linked translations and unlinks the post from its group", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: "group-1",
					translations: [
						{
							id: 2,
							title: "English Version",
							slug: "english-version",
							language: "en",
							status: "published",
						},
					],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(wrapper.text()).toContain("English Version");
			expect(wrapper.text()).toContain("已发布");
			expect(
				wrapper.findAll("button").some((button) => button.text().includes("创建English翻译草稿")),
			).toBe(false);

			const unlink = wrapper
				.findAll("button")
				.find((button) => button.text().trim() === "取消关联");
			await unlink?.trigger("click");
			await flushPromises();

			expect(mockUnlinkPostTranslation).toHaveBeenCalledWith(1);
			expect(wrapper.text()).toContain("还没有关联的翻译文章");
		});

		it("links an existing post by slug and shows the returned translation", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			await wrapper.find("#translation-link-slug").setValue("linked-translation");
			const link = wrapper
				.findAll("button")
				.find((button) => button.text().trim() === "关联已有文章");
			await link?.trigger("click");
			await flushPromises();

			expect(mockLinkPostTranslation).toHaveBeenCalledWith(1, "linked-translation");
			expect(wrapper.text()).toContain("Linked Translation");
		});

		it("creates a translation draft in the opposite language and navigates to it", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const create = wrapper
				.findAll("button")
				.find((button) => button.text().includes("创建English翻译草稿"));
			expect(create).toBeDefined();
			await create?.trigger("click");
			await flushPromises();

			expect(mockCreateTranslationDraft).toHaveBeenCalledWith(1, "en");
			expect(navigateTo).toHaveBeenCalledWith("/admin/posts/9");
		});

		it("waits for an in-flight autosave before creating a translation draft", async () => {
			vi.useFakeTimers();
			try {
				mockFetchAdminPost.mockReturnValue({
					data: ref({
						...mockExistingPost,
						language: "zh",
						translation_group_key: null,
						translations: [],
					}),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();

				const updateGate = Promise.withResolvers<{ id: number }>();
				mockUpdateAdminPost.mockImplementation(() => updateGate.promise);

				await wrapper.find("#post-title").setValue("Edited Title");
				await vi.advanceTimersByTimeAsync(1000);
				await flushPromises();
				expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);

				const create = wrapper
					.findAll("button")
					.find((button) => button.text().includes("创建English翻译草稿"));
				await create?.trigger("click");
				await flushPromises();
				expect(mockCreateTranslationDraft).not.toHaveBeenCalled();

				updateGate.resolve({ id: 1 });
				await flushPromises();
				expect(mockCreateTranslationDraft).toHaveBeenCalledWith(1, "en");
				expect(navigateTo).toHaveBeenCalledWith("/admin/posts/9");
			} finally {
				for (const wrapper of mountedWrappers.splice(0)) wrapper.unmount();
				vi.useRealTimers();
			}
		});

		it("generates an AI translation draft after confirmation and navigates to it", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const confirmMock = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmMock);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			const button = wrapper.find('[data-testid="create-ai-translation"]');
			expect(button.exists()).toBe(true);
			expect(button.text()).toContain("生成English AI 翻译草稿");
			expect(wrapper.text()).toContain("AI 只生成未发布草稿");

			await button.trigger("click");
			await flushPromises();

			expect(confirmMock).toHaveBeenCalledTimes(1);
			expect(confirmMock.mock.calls[0]?.[0]).toContain("人工审核");
			expect(mockCreateAITranslationDraft).toHaveBeenCalledWith(1, "en");
			expect(navigateTo).toHaveBeenCalledWith("/admin/posts/11");
		});

		it("does not call the AI endpoint when confirmation is cancelled", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			vi.stubGlobal(
				"confirm",
				vi.fn(() => false),
			);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="create-ai-translation"]').trigger("click");
			await flushPromises();
			expect(mockCreateAITranslationDraft).not.toHaveBeenCalled();
			expect(navigateTo).not.toHaveBeenCalled();
		});

		it("hides the AI translation action when the runtime flag is off", async () => {
			runtimeFeatureFlags.aiTranslationEnabled = "";
			try {
				mockFetchAdminPost.mockReturnValue({
					data: ref({
						...mockExistingPost,
						language: "zh",
						translation_group_key: null,
						translations: [],
					}),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				expect(wrapper.find('[data-testid="create-ai-translation"]').exists()).toBe(false);
				expect(wrapper.text()).not.toContain("AI 只生成未发布草稿");
			} finally {
				runtimeFeatureFlags.aiTranslationEnabled = "1";
			}
		});

		it("shows the backend error when AI draft generation fails", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			mockCreateAITranslationDraft.mockRejectedValueOnce({
				data: { error: { message: "AI provider request failed" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="create-ai-translation"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[role="alert"]').text()).toContain("AI provider request failed");
			expect(navigateTo).not.toHaveBeenCalled();
		});

		it("shows the backend error when linking fails", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					language: "zh",
					translation_group_key: null,
					translations: [],
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockLinkPostTranslation.mockRejectedValue({
				data: { error: { message: "Translations must use different content languages" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			await wrapper.find("#translation-link-slug").setValue("same-language");
			const link = wrapper
				.findAll("button")
				.find((button) => button.text().trim() === "关联已有文章");
			await link?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("Translations must use different content languages");
		});
	});

	describe("AI summary suggestion", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
		});

		it("shows a suggestion first and only applies it after explicit confirmation", async () => {
			const confirmMock = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmMock);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const button = wrapper.find('[data-testid="generate-ai-summary"]');
			expect(button.exists()).toBe(true);
			await button.trigger("click");
			await flushPromises();

			expect(confirmMock).toHaveBeenCalledTimes(1);
			expect(confirmMock.mock.calls[0]?.[0]).toContain("摘要建议");
			expect(mockGenerateAISummary).toHaveBeenCalledWith(1);
			expect(wrapper.find("#post-excerpt").element).toHaveProperty("value", "Existing excerpt");
			const suggestion = wrapper.find('[data-testid="ai-summary-suggestion"]');
			expect(suggestion.exists()).toBe(true);
			expect(suggestion.text()).toContain("AI suggested excerpt");

			await wrapper.find('[data-testid="apply-ai-summary"]').trigger("click");
			await flushPromises();
			expect(wrapper.find("#post-excerpt").element).toHaveProperty("value", "AI suggested excerpt");
			expect(wrapper.find('[data-testid="ai-summary-suggestion"]').exists()).toBe(false);
		});

		it("discards a suggestion without changing the excerpt", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-summary"]').trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="discard-ai-summary"]').trigger("click");
			await flushPromises();
			expect(wrapper.find("#post-excerpt").element).toHaveProperty("value", "Existing excerpt");
			expect(wrapper.find('[data-testid="ai-summary-suggestion"]').exists()).toBe(false);
		});

		it("does not call the AI endpoint when confirmation is cancelled", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => false),
			);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-summary"]').trigger("click");
			await flushPromises();
			expect(mockGenerateAISummary).not.toHaveBeenCalled();
			expect(wrapper.find('[data-testid="ai-summary-suggestion"]').exists()).toBe(false);
		});

		it("hides the AI summary action when the runtime flag is off", async () => {
			runtimeFeatureFlags.aiSummaryEnabled = "";
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				expect(wrapper.find('[data-testid="generate-ai-summary"]').exists()).toBe(false);
			} finally {
				runtimeFeatureFlags.aiSummaryEnabled = "1";
			}
		});

		it("shows the backend error when AI summary generation fails", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			mockGenerateAISummary.mockRejectedValueOnce({
				data: { error: { message: "AI provider request failed" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-summary"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="ai-summary-error"]').text()).toContain(
				"AI provider request failed",
			);
			expect(wrapper.find('[data-testid="ai-summary-suggestion"]').exists()).toBe(false);
		});
	});

	describe("AI review suggestions", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
		});

		it("shows suggestions after confirmation without mutating the post and closes them", async () => {
			const confirmMock = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmMock);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const button = wrapper.find('[data-testid="generate-ai-review"]');
			expect(button.exists()).toBe(true);
			const contentBefore = (wrapper.find("#post-content").element as HTMLTextAreaElement).value;
			await button.trigger("click");
			await flushPromises();

			expect(confirmMock).toHaveBeenCalledTimes(1);
			expect(confirmMock.mock.calls[0]?.[0]).toContain("审阅建议");
			expect(mockGenerateAIReview).toHaveBeenCalledWith(1);
			const result = wrapper.find('[data-testid="ai-review-result"]');
			expect(result.exists()).toBe(true);
			expect(result.text()).toContain("Overall clear");
			expect(result.text()).toContain("The opening is dense");
			expect(result.text()).toContain("Split it into shorter sentences");
			expect(result.text()).toContain("Structure");
			expect(wrapper.find("#post-content").element).toHaveProperty("value", contentBefore);

			await wrapper.find('[data-testid="close-ai-review"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="ai-review-result"]').exists()).toBe(false);
		});

		it("shows the empty state when the model returns no suggestions", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			mockGenerateAIReview.mockResolvedValueOnce({ summary: "Looks fine", suggestions: [] });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-review"]').trigger("click");
			await flushPromises();
			const result = wrapper.find('[data-testid="ai-review-result"]');
			expect(result.text()).toContain("Looks fine");
			expect(result.text()).toContain("未发现明显问题");
		});

		it("does not call the AI endpoint when confirmation is cancelled", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => false),
			);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-review"]').trigger("click");
			await flushPromises();
			expect(mockGenerateAIReview).not.toHaveBeenCalled();
			expect(wrapper.find('[data-testid="ai-review-result"]').exists()).toBe(false);
		});

		it("hides the AI review action when the runtime flag is off", async () => {
			runtimeFeatureFlags.aiReviewEnabled = "";
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				expect(wrapper.find('[data-testid="generate-ai-review"]').exists()).toBe(false);
			} finally {
				runtimeFeatureFlags.aiReviewEnabled = "1";
			}
		});

		it("shows the backend error when AI review fails", async () => {
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			mockGenerateAIReview.mockRejectedValueOnce({
				data: { error: { message: "AI provider request failed" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="generate-ai-review"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="ai-review-error"]').text()).toContain(
				"AI provider request failed",
			);
			expect(wrapper.find('[data-testid="ai-review-result"]').exists()).toBe(false);
		});
	});

	describe("Publication manifest", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
		});

		it("issues a manifest from the editor and shows the public link and hash", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(wrapper.find('[data-testid="publication-manifest"]').exists()).toBe(true);
			expect(mockGetPublicationManifestStatus).toHaveBeenCalledWith(1);
			const initialStatus = wrapper.find('[data-testid="manifest-status"]');
			expect(initialStatus.attributes("data-status")).toBe("unsigned");
			expect(initialStatus.text()).toContain("该文章尚未签发发布 Manifest");
			await wrapper.find('[data-testid="issue-publication-manifest"]').trigger("click");
			await flushPromises();
			expect(mockIssuePublicationManifest).toHaveBeenCalledWith(1);
			const result = wrapper.find('[data-testid="manifest-result"]');
			expect(result.exists()).toBe(true);
			expect(result.text()).toContain("v1");
			expect(result.text()).toContain("已签发");
			expect(result.text()).toContain("canonical-sha-256-value");
			expect(wrapper.find('[data-testid="manifest-status"]').attributes("data-status")).toBe(
				"current",
			);
			expect(wrapper.find('[data-testid="manifest-status"]').text()).toContain(
				"最新已发布内容与 manifest v1 一致",
			);
			const historyItems = wrapper.findAll('[data-testid="manifest-history-item"]');
			expect(historyItems).toHaveLength(1);
			expect(historyItems[0].text()).toContain("v1");
			expect(historyItems[0].text()).toContain("2026-12-19T12:00:00Z");
			expect(wrapper.find('[data-testid="manifest-history-link"]').attributes("href")).toBe(
				"/api/posts/existing-post/manifests/1",
			);
			const link = wrapper.find('[data-testid="manifest-link"]');
			expect(link.attributes("href")).toBe("/api/posts/existing-post/manifests/latest");
		});

		it("shows content drift and the latest manifest link from status", async () => {
			mockGetPublicationManifestStatus.mockResolvedValueOnce({
				schema_version: "xblog.publication-manifest-status.v1",
				eligible: true,
				status: "changed",
				current_publication_sha256: "new-sha",
				signing_key_id: "ed25519:abcdef0123456789",
				changed_fields: ["title", "content"],
				versions: [
					{
						version: 2,
						signed_at: "2026-12-19T12:00:00Z",
						key_id: "ed25519:abcdef0123456789",
						canonical_sha256: "latest-manifest-sha",
						publication_sha256: "old-sha",
					},
					{
						version: 1,
						signed_at: "2026-12-18T12:00:00Z",
						key_id: "ed25519:0000000000000000",
						canonical_sha256: "first-manifest-sha",
						publication_sha256: "first-sha",
					},
				],
				latest: {
					schema_version: "xblog.publication-manifest-envelope.v1",
					manifest: {
						schema: "xblog.publication-manifest.v1",
						version: 2,
						key_id: "ed25519:abcdef0123456789",
						publication_sha256: "old-sha",
						publication: { slug: "existing-post" },
					},
					canonical_sha256: "latest-manifest-sha",
					signature: {
						algorithm: "Ed25519",
						key_id: "ed25519:abcdef0123456789",
						value: "sig",
					},
				},
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			const status = wrapper.find('[data-testid="manifest-status"]');
			expect(status.attributes("data-status")).toBe("changed");
			expect(status.text()).toContain("已发布内容相对 manifest v2 已变化");
			expect(wrapper.find('[data-testid="manifest-changed-fields"]').text()).toContain(
				"相对最新 Manifest 变化：标题、正文",
			);
			expect(status.text()).toContain("latest-manifest-sha");
			expect(wrapper.find('[data-testid="manifest-status-link"]').attributes("href")).toBe(
				"/api/posts/existing-post/manifests/latest",
			);
			const historyItems = wrapper.findAll('[data-testid="manifest-history-item"]');
			expect(historyItems).toHaveLength(2);
			expect(historyItems[0].text()).toContain("v2");
			expect(historyItems[1].text()).toContain("v1");
			expect(
				wrapper
					.findAll('[data-testid="manifest-history-link"]')
					.map((item) => item.attributes("href")),
			).toEqual(["/api/posts/existing-post/manifests/2", "/api/posts/existing-post/manifests/1"]);
		});

		it("shows a retryable status error without hiding the issue action", async () => {
			mockGetPublicationManifestStatus
				.mockRejectedValueOnce({ statusCode: 500 })
				.mockResolvedValueOnce({
					schema_version: "xblog.publication-manifest-status.v1",
					eligible: true,
					status: "unsigned",
					current_publication_sha256: "current-publication-sha",
					signing_key_id: "ed25519:abcdef0123456789",
					changed_fields: [],
					latest: null,
					versions: [],
				});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect(wrapper.find('[data-testid="manifest-status-error"]').text()).toContain(
				"无法检查发布 manifest 状态",
			);
			expect(wrapper.find('[data-testid="issue-publication-manifest"]').exists()).toBe(true);
			await wrapper.find('[data-testid="manifest-status-retry"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="manifest-status"]').attributes("data-status")).toBe(
				"unsigned",
			);
		});

		it("hides the manifest panel when the runtime flag is off", async () => {
			runtimeFeatureFlags.publicationManifestEnabled = "";
			mockGetPublicationManifestStatus.mockClear();
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				expect(wrapper.find('[data-testid="publication-manifest"]').exists()).toBe(false);
				expect(mockGetPublicationManifestStatus).not.toHaveBeenCalled();
			} finally {
				runtimeFeatureFlags.publicationManifestEnabled = "1";
			}
		});

		it("shows the backend error when manifest issuance fails", async () => {
			mockIssuePublicationManifest.mockRejectedValueOnce({
				data: { error: { message: "Post must be published and visible" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="issue-publication-manifest"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="manifest-error"]').text()).toContain(
				"Post must be published and visible",
			);
			expect(wrapper.find('[data-testid="manifest-result"]').exists()).toBe(false);
		});
	});

	describe("Content language", () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it("defaults a new post to the configured default language and submits it", async () => {
			mockFetchSiteInfo.mockReturnValue({
				data: ref({ default_post_language: "en" }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const languageSelect = wrapper.find("#post-language");
			expect((languageSelect.element as HTMLSelectElement).value).toBe("en");
			await wrapper.find("#post-title").setValue("Configured Default");
			await wrapper.find("#post-slug").setValue("configured-default");
			await wrapper.find("textarea").setValue("# Body");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			const [payload] = mockCreateAdminPost.mock.calls.at(-1) as any[];
			expect(payload.language).toBe("en");
		});

		it("preserves the stored language on edit and sends the selected value", async () => {
			setupRoute("1");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const languageSelect = wrapper.find("#post-language");
			expect((languageSelect.element as HTMLSelectElement).value).toBe("en");
			await languageSelect.setValue("zh");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			const [id, payload] = mockUpdateAdminPost.mock.calls.at(-1) as any[];
			expect(id).toBe(1);
			expect(payload.language).toBe("zh");
		});
	});

	describe('Create Mode (id = "new")', () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it('renders the page heading as "新建文章"', async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("新建文章");
		});

		it("renders form with empty fields", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const titleInput = wrapper.find('input[type="text"]');
			expect(titleInput.exists()).toBe(true);
			expect(titleInput.element.value).toBe("");
		});

		it("renders category select with options", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const select = wrapper.find("select");
			expect(select.exists()).toBe(true);
			const options = wrapper.findAll("option");
			expect(options.length).toBeGreaterThanOrEqual(2); // "选择分类" + categories
		});

		it("renders tag checkboxes", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			expect(wrapper.text()).toContain("React");
			expect(wrapper.text()).toContain("TypeScript");
		});

		it("renders save and cancel buttons", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const buttons = wrapper.findAll('button[type="submit"]');
			expect(buttons.length).toBeGreaterThan(0);
			expect(wrapper.text()).toContain("保存文章");
			expect(wrapper.text()).toContain("取消");
		});

		it('renders a "Back to list" link', async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const backLink = wrapper.find('a[href="/admin/posts"]');
			expect(backLink.exists()).toBe(true);
		});

		it("calls createAdminPost when form is submitted", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// Fill in required fields
			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("New Article Title");

			const slugInput = wrapper.findAll('input[type="text"]')[1];
			await slugInput.setValue("new-article-title");

			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# Content here");

			// Submit the form
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalled();
		});

		it("navigates to the NEW post's editor after a manual create, not list page 1 ", async () => {
			// The old save dropped a newly-created draft on list page 1 where it
			// wasn't even visible (created_at-desc ordering) with no context.
			// Manual-save of a new post now lands on its editor so the author can
			// keep working / review what just got created.
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			mockCreateAdminPost.mockResolvedValue({ id: 42 });

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// Fill required fields so the create proceeds.
			await wrapper.find('input[type="text"]').setValue("Brand New");
			await wrapper.find("textarea").setValue("# Body");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalled();
			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts/42", { replace: true });
		});

		it("auto-generates slug from title", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("My Test Article");

			const slugButton = wrapper.find('button[type="button"]');
			if (slugButton.text().includes("Slug")) {
				await slugButton.trigger("click");
			}

			// The slug button should call generateSlug
			expect(wrapper.text()).toContain("Slug");
		});

		it("generates slugs matching the backend for astral, underscore and numeric titles", async () => {
			const cases: Array<[string, string]> = [
				["🚀", "post-1202r"],
				["foo_bar", "foobar"],
				["2026", "2026"],
			];
			for (const [title, expected] of cases) {
				mockCreateAdminPost.mockClear();
				setupRoute("new");
				setupMocks();
				mockCreateAdminPost.mockResolvedValue({ id: 9 });
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();

				await wrapper.find('input[type="text"]').setValue(title);
				await wrapper.find("textarea").setValue("# body");
				await wrapper.find("form").trigger("submit.prevent");
				await flushPromises();

				const payload = mockCreateAdminPost.mock.calls[0]?.[0] as { slug?: string } | undefined;
				expect(payload?.slug).toBe(expected);
				wrapper.unmount();
			}
		});

		it("auto-generates a VALID ASCII slug for a Chinese-only title on submit ", async () => {
			// ASCII-only \w strips CJK, so a Chinese-only title previously
			// produced "" or "-" -> backend 422 -> new post could not be saved.
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("我的第一篇中文博客");
			// Leave slug empty (new-post default); fill content to satisfy submit.
			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# 正文");

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalled();
			const [payload] = mockCreateAdminPost.mock.calls[0] as any[];
			const slug = payload?.slug;
			// Must be non-empty and match the backend's slug pattern.
			expect(slug).toBeTruthy();
			expect(/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug)).toBe(true);
		});

		it("displays submit error when createAdminPost fails", async () => {
			mockCreateAdminPost.mockRejectedValue(new Error("Network error"));

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// Fill in required fields
			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Test Title");

			const slugInput = wrapper.findAll('input[type="text"]')[1];
			await slugInput.setValue("test-title");

			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# Content");

			// Submit the form
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("保存文章失败，请重试。");
		});

		it("shows the backend detail and does not navigate when createAdminPost returns an HTTP error", async () => {
			// The post command rejects with a FetchError (422 detail arrives
			// in .data.detail) — the editor must surface it and not redirect.
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			mockCreateAdminPost.mockRejectedValue({
				data: { detail: "Slug 'test-title' already exists" },
			});

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Test Title");

			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# Content");

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("Slug 'test-title' already exists");
			expect(mockNavigateTo).not.toHaveBeenCalled();
		});

		it("displays submit error when updateAdminPost fails", async () => {
			mockUpdateAdminPost.mockRejectedValue(new Error("Network error"));

			setupRoute("1");
			mockFetchAdminPost.mockReturnValue({
				data: ref(mockExistingPost),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// Submit the form
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("保存文章失败，请重试。");
		});
	});

	describe("Edit Mode (id = numeric)", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
		});

		it('renders the page heading as "编辑文章"', async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("编辑文章");
		});

		it("downloads a Markdown export for an existing post", async () => {
			mockFetchAdminPostMarkdown.mockResolvedValue("---\ntitle: Export\n---\nbody");
			const createObjectURL = vi.fn(() => "blob:markdown");
			const revokeObjectURL = vi.fn();
			const originalURL = globalThis.URL;
			vi.stubGlobal("URL", { ...originalURL, createObjectURL, revokeObjectURL });
			const click = vi
				.spyOn(HTMLAnchorElement.prototype, "click")
				.mockImplementation(() => undefined);
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();

				const exportButton = wrapper
					.findAll("button")
					.find((button) => button.text().includes("导出 Markdown"));
				expect(exportButton).toBeDefined();
				await exportButton?.trigger("click");
				await flushPromises();

				expect(mockFetchAdminPostMarkdown).toHaveBeenCalledWith(1);
				expect(createObjectURL).toHaveBeenCalled();
				expect(click).toHaveBeenCalled();
				expect(revokeObjectURL).toHaveBeenCalledWith("blob:markdown");
			} finally {
				click.mockRestore();
				vi.stubGlobal("URL", originalURL);
			}
		});

		it("shows an inline error when the Markdown export fails", async () => {
			mockFetchAdminPostMarkdown.mockRejectedValue(new Error("offline"));
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const exportButton = wrapper
				.findAll("button")
				.find((button) => button.text().includes("导出 Markdown"));
			await exportButton?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("导出失败，请稍后重试");
		});

		it("copies a read-only preview link for a draft", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const writeText = vi.fn().mockResolvedValue(undefined);
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText },
				configurable: true,
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const previewButton = wrapper
				.findAll("button")
				.find((button) => button.text().includes("复制预览链接"));
			expect(previewButton).toBeDefined();
			expect(previewButton?.attributes("disabled")).toBeUndefined();
			await previewButton?.trigger("click");
			await flushPromises();

			expect(mockCreatePostPreviewLink).toHaveBeenCalledWith(1);
			expect(writeText).toHaveBeenCalledWith(
				new URL("/preview/preview-token", window.location.origin).toString(),
			);
			expect(wrapper.text()).toContain("预览链接已复制");
		});

		it("lists active preview links with creation and expiry times", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockListPostPreviewLinks.mockResolvedValue({
				items: [
					{
						id: 7,
						created_at: "2026-12-15T10:00:00",
						expires_at: "2026-12-22T10:00:00",
					},
				],
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(mockListPostPreviewLinks).toHaveBeenCalledWith(1);
			expect(wrapper.text()).toContain("有效预览链接");
			expect(wrapper.text()).toContain("创建于");
			expect(wrapper.text()).toContain("有效期至");
			expect(wrapper.text()).toContain("撤销全部");
		});

		it("shows the empty preview-links state when there are none", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(wrapper.text()).toContain("暂无有效预览链接");
			expect(wrapper.findAll("button").some((button) => button.text().trim() === "撤销全部")).toBe(
				false,
			);
		});

		it("revokes one preview link and refreshes the list", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockListPostPreviewLinks
				.mockResolvedValueOnce({
					items: [
						{
							id: 7,
							created_at: "2026-12-15T10:00:00",
							expires_at: "2026-12-22T10:00:00",
						},
					],
				})
				.mockResolvedValueOnce({ items: [] });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const revokeButton = wrapper
				.findAll("button")
				.find((button) => button.text().trim() === "撤销");
			expect(revokeButton).toBeDefined();
			await revokeButton?.trigger("click");
			await flushPromises();

			expect(mockRevokePostPreviewLink).toHaveBeenCalledWith(1, 7);
			expect(mockListPostPreviewLinks).toHaveBeenCalledTimes(2);
			expect(wrapper.text()).toContain("预览链接已撤销");
			expect(wrapper.text()).toContain("暂无有效预览链接");
		});

		it("refreshes active preview links after a status-transition save", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					...mockExistingPost,
					published: true,
					publish_at: "2099-01-01T00:00:00Z",
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockListPostPreviewLinks
				.mockResolvedValueOnce({
					items: [
						{
							id: 7,
							created_at: "2026-12-15T10:00:00",
							expires_at: "2026-12-22T10:00:00",
						},
					],
				})
				.mockResolvedValueOnce({ items: [] });
			mockUpdateAdminPost.mockResolvedValue({ id: 1 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect(wrapper.text()).toContain("撤销全部");

			await wrapper.find("#published").setChecked(false);
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalled();
			expect(mockListPostPreviewLinks).toHaveBeenCalledTimes(2);
			expect(wrapper.text()).toContain("暂无有效预览链接");
		});

		it("revokes all preview links and reports the count", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockListPostPreviewLinks
				.mockResolvedValueOnce({
					items: [
						{
							id: 7,
							created_at: "2026-12-15T10:00:00",
							expires_at: "2026-12-22T10:00:00",
						},
						{
							id: 8,
							created_at: "2026-12-15T11:00:00",
							expires_at: "2026-12-22T11:00:00",
						},
					],
				})
				.mockResolvedValueOnce({ items: [] });
			mockRevokeAllPostPreviewLinks.mockResolvedValue({ revoked: 2 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const revokeAllButton = wrapper
				.findAll("button")
				.find((button) => button.text().trim() === "撤销全部");
			await revokeAllButton?.trigger("click");
			await flushPromises();

			expect(mockRevokeAllPostPreviewLinks).toHaveBeenCalledWith(1);
			expect(wrapper.text()).toContain("已撤销 2 个预览链接");
		});

		it("ignores a stale preview-list response after a newer refresh", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			type PreviewLink = { id: number; created_at: string; expires_at: string };
			const first = Promise.withResolvers<{ items: PreviewLink[] }>();
			const second = Promise.withResolvers<{ items: PreviewLink[] }>();
			mockListPostPreviewLinks
				.mockReturnValueOnce(first.promise)
				.mockReturnValueOnce(second.promise);
			const writeText = vi.fn().mockResolvedValue(undefined);
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText },
				configurable: true,
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const previewButton = wrapper
				.findAll("button")
				.find((button) => button.text().includes("复制预览链接"));
			await previewButton?.trigger("click");
			await flushPromises();
			expect(mockListPostPreviewLinks).toHaveBeenCalledTimes(2);

			second.resolve({
				items: [
					{
						id: 8,
						created_at: "2026-12-16T10:00:00",
						expires_at: "2026-12-23T10:00:00",
					},
				],
			});
			await flushPromises();
			const revokeButtons = () =>
				wrapper.findAll("button").filter((button) => button.text().trim() === "撤销");
			expect(revokeButtons()).toHaveLength(1);

			first.resolve({
				items: [
					{
						id: 7,
						created_at: "2026-12-15T10:00:00",
						expires_at: "2026-12-22T10:00:00",
					},
					{
						id: 9,
						created_at: "2026-12-15T11:00:00",
						expires_at: "2026-12-22T11:00:00",
					},
				],
			});
			await flushPromises();
			expect(revokeButtons()).toHaveLength(1);
		});

		it("shows preview-link load and revoke errors", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, published: false, publish_at: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			mockListPostPreviewLinks.mockRejectedValueOnce(new Error("offline"));
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect(wrapper.text()).toContain("无法加载预览链接");

			mockListPostPreviewLinks.mockResolvedValueOnce({
				items: [
					{
						id: 7,
						created_at: "2026-12-15T10:00:00",
						expires_at: "2026-12-22T10:00:00",
					},
				],
			});
			mockRevokePostPreviewLink.mockRejectedValueOnce(new Error("offline"));
			const second = await mountWithSuspense(PostEditor);
			await flushPromises();
			const revokeButton = second
				.findAll("button")
				.find((button) => button.text().trim() === "撤销");
			await revokeButton?.trigger("click");
			await flushPromises();

			expect(second.text()).toContain("撤销预览链接失败，请稍后重试");
			expect(second.text()).toContain("撤销全部");
		});

		it("renders the 30-day reading trend for an existing post", async () => {
			mockFetchPostViewsTrend.mockResolvedValue({
				total: 7,
				series: [
					{ day: "2026-12-01", views: 3 },
					{ day: "2026-12-02", views: 4 },
				],
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(mockFetchPostViewsTrend).toHaveBeenCalledWith(1, 30);
			expect(wrapper.text()).toContain("阅读趋势（30 天）");
			expect(wrapper.text()).toContain("近 30 天 7 次阅读");
		});

		it("loads existing post data into the form", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			expect(titleInput.element.value).toBe("Existing Post");
		});

		it("calls updateAdminPost when form is submitted", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Updated Title");

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalledWith(1, expect.any(Object));
		});

		it("stays in the editor and shows an inline success flash on manual save of an existing post ", async () => {
			// The old flow navigated to list page 1 on every save with no
			// confirmation — an older post (created_at-desc) vanished from view
			// and there was no signal the save landed. Saving an existing post
			// now keeps the operator in the editor with a visible "Saved" flash.
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalledWith(1, expect.any(Object));
			expect(mockNavigateTo).not.toHaveBeenCalled();
			expect(wrapper.find('[data-testid="save-success"]').exists()).toBe(true);
			expect(wrapper.text()).toContain("已保存");
			// NOTE: no unstubAllGlobals — it strips the file-level useRuntimeConfig/
			// useHead stubs that later tests depend on (they re-stub navigateTo).
		});

		it("auto-clears the 'Saved' flash ~3s after a successful save regression", async () => {
			// The success flash is a transient confirmation, not a sticky banner:
			// it must fade on its own so it doesn't keep claiming "just saved"
			// over subsequent edits. The handler's finally used to clear the
			// just-armed timer, leaving the banner on screen forever.
			vi.useFakeTimers();
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();

				const form = wrapper.find("form");
				await form.trigger("submit.prevent");
				await flushPromises();

				expect(wrapper.find('[data-testid="save-success"]').exists()).toBe(true);

				vi.advanceTimersByTime(3000);
				await flushPromises();

				expect(wrapper.find('[data-testid="save-success"]').exists()).toBe(false);
			} finally {
				vi.useRealTimers();
			}
		});

		it("does not lose keystrokes typed while an autosave is in flight (deep-dive autosave race)", async () => {
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("1");
				setupMocks();

				// First autosave stays in flight until we resolve it, so the
				// "second edit made during the request" window is real.
				let resolveSave: (v: { id: number }) => void = () => {};
				mockUpdateAdminPost.mockImplementationOnce(
					() =>
						new Promise((res) => {
							resolveSave = res;
						}),
				);

				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				const titleInput = wrapper.find('input[type="text"]');

				// Type once -> the debounced autosave starts and hangs in flight
				// (an autosave may already have run from the edit-mode load, so
				// the exact count is irrelevant — the hang is what matters).
				await titleInput.setValue("Draft One");
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				expect(mockUpdateAdminPost.mock.calls.length).toBeGreaterThanOrEqual(1);

				// Type more while the save is still in flight. When the in-flight
				// save lands, the completion must NOT mark this edit as saved —
				// it was never persisted.
				await titleInput.setValue("Draft One Plus");
				resolveSave({ id: 1 });
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				await flushPromises();

				// The tail edit was persisted by a second update, not dropped.
				const calls = mockUpdateAdminPost.mock.calls;
				expect(calls.length).toBeGreaterThanOrEqual(2);
				const last = calls[calls.length - 1][1] as { title: string };
				expect(last.title).toBe("Draft One Plus");
			} finally {
				// Drop the instance so its onBeforeUnmount clears the autosave
				// debounce and window beforeunload listener before real timers
				// return isolation.
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("does not lose keystrokes typed while a MANUAL save is in flight ", async () => {
			// handleSubmit used to blanket-clear isDirty on success, so edits made
			// while the manual save was in flight were dropped (the debounced
			// autosave early-returns on a clean flag) and the unflush guards were
			// disarmed. It must recompute dirtiness against the persisted snapshot
			// and flush the tail through the autosave pipeline.
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("1");
				setupMocks();
				mockUpdateAdminPost.mockResolvedValue({ id: 1 });

				let resolveSave: (v: { id: number }) => void = () => {};
				mockUpdateAdminPost.mockImplementationOnce(
					() =>
						new Promise((res) => {
							resolveSave = res;
						}),
				);

				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				const titleInput = wrapper.find('input[type="text"]');
				await titleInput.setValue("Manual Save Draft");

				// Start a manual save on the existing post (id 1); it stays in flight.
				await wrapper.find("form").trigger("submit.prevent");
				await flushPromises();
				expect(mockUpdateAdminPost.mock.calls.length).toBeGreaterThanOrEqual(1);

				// Type MORE while the manual save is in flight — this tail must not
				// be dropped when the save resolves.
				await titleInput.setValue("Manual Save Draft Plus");
				resolveSave({ id: 1 });
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				await flushPromises();

				const calls = mockUpdateAdminPost.mock.calls;
				expect(calls.length).toBeGreaterThanOrEqual(2);
				const last = calls[calls.length - 1][1] as { title: string };
				expect(last.title).toBe("Manual Save Draft Plus");
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("shows loading state while fetching post", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref(null),
				pending: ref(true),
				error: ref(null),
				refresh: vi.fn(),
			});

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("加载中");
		});

		it("shows error state when post fetch fails", async () => {
			mockFetchAdminPost.mockReturnValue({
				data: ref(null),
				pending: ref(false),
				error: ref({ message: "Post not found" }),
				refresh: vi.fn(),
			});

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("Post not found");
		});
	});

	describe("Form Interactions", () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it("shows slug preview with current slug value", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const slugInput = wrapper.findAll('input[type="text"]')[1];
			await slugInput.setValue("my-slug");

			expect(wrapper.text()).toContain("/posts/my-slug");
		});

		it("toggles tag selection on click", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const tagCheckbox = wrapper.find('input[type="checkbox"]');
			await tagCheckbox.setChecked();
			await flushPromises();

			// The checkbox should be checked
			expect(tagCheckbox.element.checked).toBe(true);
		});

		it("navigates back on cancel", async () => {
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);

			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const cancelButton = wrapper
				.findAll('button[type="button"]')
				.find((b) => b.text().includes("取消"));
			if (cancelButton) {
				await cancelButton.trigger("click");
				expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts", {
					replace: true,
				});
			}
		});
	});

	describe("Publish Options", () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it("renders published checkbox", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("保存为草稿");
		});

		it("renders pinned checkbox", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("置顶文章");
		});

		it('shows "已发布" when published is checked', async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const publishedCheckbox = wrapper.find("#published");
			expect(publishedCheckbox.exists()).toBe(true);
			await publishedCheckbox.setChecked();
			await flushPromises();

			expect(wrapper.text()).toContain("已发布");
		});

		it("shows the scheduled no-notify hint only when the post is published AND scheduled", async () => {
			// no background scheduler, so a published+scheduled
			// post goes live silently — the editor must tell the operator to
			// notify manually instead of leaving them to discover the gap later.
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// New post, draft by default: no hint.
			expect(wrapper.text()).not.toContain("定时发布的文章会按时上线");

			// Publish it but leave it unscheduled: still no hint.
			const publishedCheckbox = wrapper.find("#published");
			await publishedCheckbox.setChecked();
			await flushPromises();
			expect(wrapper.text()).not.toContain("定时发布的文章会按时上线");

			// Set the publish_at datetime → the no-notify hint appears.
			const publishAt = wrapper.find("#publish_at");
			await publishAt.setValue("2026-09-01T10:00");
			await flushPromises();
			expect(wrapper.text()).toContain("定时发布的文章会按时上线");
		});

		it("renders cover image URL input", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("封面图 URL");
		});

		it("cover picker button opens the media library modal and fills the cover field", async () => {
			const PostEditor = await loadPage();
			// Stub the picker (it mounts an async media fetch we don't want to
			// exercise here) and capture the open prop + emitted select.
			const wrapper = await mountWithSuspense(PostEditor, {
				MediaPickerModal: {
					props: ["open"],
					template:
						"<div data-testid=\"media-picker\" :data-open=\"String(open)\"><button @click=\"$emit('select', '/static/uploads/2026/07/x.png'); $emit('close')\">pick</button></div>",
				},
			});
			// The cover row has its own media-library button (distinct title from
			// the content toolbar's insert button).
			const coverPickers = wrapper.findAll('button[title="从媒体库选择封面"]');
			expect(coverPickers.length).toBeGreaterThan(0);
			await coverPickers[0].trigger("click");
			// The picker's `open` prop flips to true (rendered, not a setup
			// snapshot). There are two MediaPickerModal instances (content
			// toolbar + cover); the cover button must open the cover one.
			const pickers = wrapper.findAll('[data-testid="media-picker"]');
			expect(pickers.some((p) => p.attributes("data-open") === "true")).toBe(true);
			// And picking on the OPEN picker fills the cover field.
			const openPicker = pickers.find((p) => p.attributes("data-open") === "true");
			if (!openPicker) throw new Error("expected the cover media picker to be open");
			await openPicker.find("button").trigger("click");

			expect((wrapper.find("#cover_image").element as HTMLInputElement).value).toBe(
				"/static/uploads/2026/07/x.png",
			);
		});
	});

	describe("Web Push notify ", () => {
		beforeEach(() => {
			setupRoute("1"); // existing post — published=true shows the notify button
			setupMocks();
			mockNotifyPushSubscribers.mockResolvedValue({ total: 1, sent: 1, failed: 0, removed: 0 });
			// restoreAllMocks (afterEach) doesn't zero a plain vi.fn's call
			// history — without this the previous notify test's call leaks into
			// the next test's toHaveBeenCalledTimes(1).
			mockNotifyPushSubscribers.mockClear();
		});

		it("renders the notify button for a published post", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("通知订阅者");
		});

		it("sends a notification when the notify button is clicked", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const notifyBtn = wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			expect(notifyBtn).toBeDefined();
			await notifyBtn?.trigger("click");
			await flushPromises();

			expect(mockNotifyPushSubscribers).toHaveBeenCalled();
			const [payload] = mockNotifyPushSubscribers.mock.calls[0] as [
				{ title: string; body: string; url: string },
			];
			expect(payload.title).toBe("Existing Post");
			expect(payload.url).toBe("/posts/existing-post");
			expect(wrapper.text()).toContain("已通知订阅者");
		});

		it("single-flights a slow notify so a double-click cannot push twice", async () => {
			// The dispatch is a broadcast to every subscriber; the in-flight guard
			// must swallow a re-entrant click during the await (the button's
			// :disabled only paints on the next render). Hold the push open and
			// confirm a second tap is a no-op.
			let releasePush!: (value: unknown) => void;
			mockNotifyPushSubscribers.mockImplementation(
				() =>
					new Promise<unknown>((resolve) => {
						releasePush = resolve;
					}),
			);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const notifyBtn = () =>
				wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			await notifyBtn()?.trigger("click");
			await flushPromises();
			expect(mockNotifyPushSubscribers).toHaveBeenCalledTimes(1);

			await notifyBtn()?.trigger("click");
			await flushPromises();
			expect(mockNotifyPushSubscribers).toHaveBeenCalledTimes(1);

			releasePush(undefined);
			await flushPromises();
			expect(mockNotifyPushSubscribers).toHaveBeenCalledTimes(1);
			expect(wrapper.text()).toContain("已通知订阅者");
		});

		it("shows a failure message when notification dispatch fails", async () => {
			mockNotifyPushSubscribers.mockRejectedValue(new Error("boom"));
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const notifyBtn = wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			await notifyBtn?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("通知发送失败");
		});
	});

	describe("Series assignment ", () => {
		beforeEach(() => {
			setupMocks();
		});

		it("renders the series selector with available series", async () => {
			setupRoute("new");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			expect(wrapper.text()).toContain("系列");
			expect(wrapper.text()).toContain("无系列");
			expect(wrapper.text()).toContain("Deep Dive");
			expect(wrapper.text()).toContain("Nuxt 3 Essentials");
		});

		it("populates the series dropdown from an assigned post (edit mode)", async () => {
			setupRoute("1");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			// mockExistingPost has series_id 2 (Deep Dive) — the order input
			// should be enabled and carry the stored position.
			const selects = wrapper.findAll("select");
			const seriesSelect = selects[selects.length - 1];
			expect((seriesSelect.element as HTMLSelectElement).value).toBe("2");
			const orderInput = wrapper.find('input[type="number"]');
			expect((orderInput.element as HTMLInputElement).value).toBe("3");
		});

		it("submits series_id and series_order on create", async () => {
			setupRoute("new");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Series Member Post");
			const slugInput = wrapper.findAll('input[type="text"]')[1];
			await slugInput.setValue("series-member-post");
			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# Content");

			// pick Deep Dive (id 2) and set order 4
			const selects = wrapper.findAll("select");
			const seriesSelect = selects[selects.length - 1];
			await seriesSelect.setValue("2");
			const orderInput = wrapper.find('input[type="number"]');
			await orderInput.setValue("4");
			await flushPromises();

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalled();
			// last call — earlier tests in the file already submitted creates
			const [payload] = mockCreateAdminPost.mock.calls.at(-1) as any[];
			expect(payload.series_id).toBe(2);
			expect(payload.series_order).toBe(4);
		});

		it("clears series_order when the series membership is removed", async () => {
			setupRoute("1");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			// assign order 3, then clear the series back to "无系列" ('' value)
			const selects = wrapper.findAll("select");
			const seriesSelect = selects[selects.length - 1];
			await seriesSelect.setValue("");
			await flushPromises();

			const orderInput = wrapper.find('input[type="number"]');
			expect((orderInput.element as HTMLInputElement).value).toBe("0");

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalled();
			// last call — earlier tests in the file already submitted updates
			const [id, payload] = mockUpdateAdminPost.mock.calls.at(-1) as any[];
			expect(id).toBe(1);
			// Explicit null (not undefined/absent) — the backend's exclude_unset
			// contract only treats a present null as "clear the series".
			expect(payload.series_id).toBe(null);
			expect(payload.series_order).toBe(0);
		});
	});

	describe("Deep-dive payload normalization ", () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it("clears an assigned category with an explicit null on save ", async () => {
			// Edit-mode: mockExistingPost has category_id 1 (Tech). Clearing it
			// to "无分类" used to serialize to `undefined` → JSON.stringify drops
			// the key → the backend's exclude_unset treated it as "unchanged" and
			// the category was never actually cleared — a silent no-op.
			setupRoute("1");
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// The author select comes before category in the
			// form, so target the category picker by id — positional selects[0]
			// now points at the author.
			const categorySelect = wrapper.find("#post-category");
			await categorySelect.setValue(""); // category "unassigned" option
			await flushPromises();

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalled();
			const [id, payload] = mockUpdateAdminPost.mock.calls.at(-1) as any[];
			expect(id).toBe(1);
			expect(payload.category_id).toBe(null);
		});

		it("sends the selected tags as NAMES on create ", async () => {
			// The backend create schema takes `tags: list[str]` (names); update
			// takes `tag_ids`. The picker edits ids — the editor must translate
			// them into names for a create, or a fast Save silently drops them.
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Tagged Draft");
			const slugInput = wrapper.findAll('input[type="text"]')[1];
			await slugInput.setValue("tagged-draft");
			const contentTextarea = wrapper.find("textarea");
			await contentTextarea.setValue("# body");

			const tagCheckbox = wrapper.find('input[type="checkbox"]');
			await tagCheckbox.setChecked(); // React (id 1)
			await flushPromises();

			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			const [payload] = mockCreateAdminPost.mock.calls.at(-1) as any[];
			expect(payload.tags).toEqual(["React"]);
			expect(payload.tag_ids).toBeUndefined();
		});
	});

	describe("Round 257 autosave races", () => {
		let currentWrapper: VueWrapper | null = null;
		beforeEach(() => {
			vi.useFakeTimers();
			mockCreateAdminPost.mockClear();
			mockUpdateAdminPost.mockClear();
		});
		afterEach(() => {
			// Unmount the editor wrapper BEFORE restoring real timers: the page's
			// onBeforeUnmount clears its pending autosave debounce against the
			// CURRENT (fake) timer pool and removes the window beforeunload
			// listener, so no timers/listeners leak into the next test's pool
			// (coverage-timing flakes in this file).
			currentWrapper?.unmount();
			currentWrapper = null;
			vi.useRealTimers();
			vi.restoreAllMocks();
			// Re-establish the module-scope Nuxt stubs this spec file relies on
			// for the describes that run AFTER this one (Markdown Toolbar etc.) —
			// an unconditional unstubAllGlobals here would strip them mid-file.
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("navigateTo", vi.fn());
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("definePageMeta", vi.fn());
		});

		async function autosaveNewPage() {
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("definePageMeta", vi.fn());
			setupRoute("new");
			setupMocks();
			mockCreateAdminPost.mockResolvedValue({ id: 7 });
			mockUpdateAdminPost.mockResolvedValue({ id: 7 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			currentWrapper = wrapper;
			return { wrapper, mockNavigateTo };
		}

		it("points the address bar at the created draft even when publish_at is set ", async () => {
			// The old bridge compared snapshot() (raw form, local publish_at
			// string) against savedSnapshot (UTC-naive serialized) — unequal once
			// a publish_at was set, so the redirect never fired and a hard refresh
			// re-created a second draft. serializePayload() normalizes both sides.
			const { wrapper, mockNavigateTo } = await autosaveNewPage();

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Scheduled Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# body");
			await wrapper.find("#publish_at").setValue("2026-09-01T12:34");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts/7", { replace: true });
		});

		it("bridges /admin/posts/new even when editing during the first autosave-create", async () => {
			const { wrapper, mockNavigateTo } = await autosaveNewPage();
			const created = Promise.withResolvers<{ id: number }>();
			mockCreateAdminPost.mockReturnValue(created.promise);
			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Initial Draft");
			await wrapper.find('textarea[rows="15"]').setValue("# body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			// Keep typing while the create request is in flight.
			await titleInput.setValue("Edited While Creating");
			created.resolve({ id: 7 });
			await flushPromises();

			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts/7", { replace: true });
		});

		it("manual Save waits for an in-flight autosave-create instead of racing a second create ", async () => {
			const { wrapper } = await autosaveNewPage();

			// The first autosave-create stays in flight until we resolve it:
			// autosavedId is still null when the manual Save lands.
			let resolveCreate!: (v: { id: number }) => void;
			mockCreateAdminPost.mockImplementation(
				() =>
					new Promise((res) => {
						resolveCreate = res;
					}),
			);

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Raced Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			// Manual Save while the create is mid-flight: before the fix this
			// computed targetId=null and fired a SECOND create with the identical
			// slug (backend 422).
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			// Once the autosave create lands, the parked Save continues against
			// the autosaved draft — one update targeting id 7, never a re-create.
			resolveCreate({ id: 7 });
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);
			const [targetId] = mockUpdateAdminPost.mock.calls[0] as [number, unknown];
			expect(targetId).toBe(7);
		});

		it("manual Save that beats the first autosave stamps the draft so later edits update it, never a second create ", async () => {
			// A manual Save firing BEFORE the 800ms autosave debounce creates the
			// post, but pre-fix never stamped autosavedId — so the next keystroke's
			// autosave re-created with the identical slug (backend 422) or, if the
			// slug changed, silently duplicated a draft. The manual create must
			// mirror runAutosave and adopt the created draft.
			const { wrapper } = await autosaveNewPage();
			mockCreateAdminPost.mockResolvedValue({ id: 7 });
			mockUpdateAdminPost.mockResolvedValue({ id: 7 });

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Fast Save Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# body");

			// Manual Save before the debounced autosave ever fires.
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockUpdateAdminPost).not.toHaveBeenCalled();

			// A subsequent edit must autosave INTO the created draft.
			await titleInput.setValue("Fast Save Draft v2");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1); // never re-created
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);
			const [targetId] = mockUpdateAdminPost.mock.calls[0] as [number, unknown];
			expect(targetId).toBe(7);
		});

		it("guards a second manual Save during the autosave wait window ", async () => {
			// The re-entry guard flips isSubmitting BEFORE awaiting the autosave
			// drain — a top-only guard left a wait window where a double-click /
			// Enter re-entered handleSubmit, parked a second waiter, and both
			// resumed to fire duplicate requests (second-review finding).
			const { wrapper } = await autosaveNewPage();

			let resolveCreate!: (v: { id: number }) => void;
			mockCreateAdminPost.mockImplementation(
				() =>
					new Promise((res) => {
						resolveCreate = res;
					}),
			);

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Race Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			// First Save parks on the autosave drain wait…
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();
			// …a second Save during that wait is re-entry-guarded (isSubmitting
			// is already true), so it must NOT enqueue a second request.
			await form.trigger("submit.prevent");
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			resolveCreate({ id: 7 });
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);
		});

		it("Cancel during an in-flight autosave-create does NOT redirect back to the editor ", async () => {
			const { wrapper, mockNavigateTo } = await autosaveNewPage();

			let resolveCreate!: (v: { id: number }) => void;
			mockCreateAdminPost.mockImplementation(
				() =>
					new Promise((res) => {
						resolveCreate = res;
					}),
			);

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Cancel Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			// Cancel navigates to the list while the create is still in flight…
			const cancelButton = wrapper
				.findAll('button[type="button"]')
				.find((b) => b.text().includes("取消"));
			await cancelButton?.trigger("click");
			await flushPromises();
			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts", { replace: true });

			// …and when the create completes, the navigateTo bridge must NOT
			// fight the cancel by redirecting back to /admin/posts/7.
			resolveCreate({ id: 7 });
			await flushPromises();
			expect(mockNavigateTo).toHaveBeenCalledTimes(1);
		});
	});

	describe("Markdown Toolbar", () => {
		beforeEach(() => {
			setupRoute("new");
			setupMocks();
		});

		it("renders toolbar buttons (B, I, H1, H2, H3)", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const text = wrapper.text();
			expect(text).toContain("B");
			expect(text).toContain("I");
			expect(text).toContain("H1");
			expect(text).toContain("H2");
			expect(text).toContain("H3");
		});

		it("renders image upload button with title attribute", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const uploadBtn = wrapper.find('button[title="上传图片"]');
			expect(uploadBtn.exists()).toBe(true);
		});

		it("renders preview toggle button", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("预览");
		});

		it("toggles to preview mode on button click", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const buttons = wrapper.findAll('button[type="button"]');
			const toggleBtn = buttons.find((b) => b.text().includes("预览"));
			expect(toggleBtn).toBeDefined();
			if (toggleBtn) {
				await toggleBtn.trigger("click");
				await flushPromises();
				expect(wrapper.text()).toContain("编辑");
			}
		});

		it("preview renders CONVERTED markdown, not raw source ", async () => {
			const PostEditor = await loadPage();
			// Register the REAL MarkdownContent (the same component the public
			// /posts/[slug] page uses) so the preview is exercised for real.
			const wrapper = await mountWithSuspense(PostEditor, {
				MarkdownContent,
			});
			await flushPromises();

			// Type markdown into the CONTENT textarea (rows=15 — the excerpt
			// textarea appears first in the DOM), then switch to preview.
			const textarea = wrapper.find('textarea[rows="15"]');
			await textarea.setValue("**加粗文本** and `inline code`");
			await flushPromises();

			const buttons = wrapper.findAll('button[type="button"]');
			const toggleBtn = buttons.find((b) => b.text().includes("预览"));
			expect(toggleBtn).toBeDefined();
			await toggleBtn.trigger("click");
			await flushPromises();

			const html = wrapper.html();
			// Converted markdown: **bold** becomes <strong>, not literal source.
			expect(html).toContain("<strong>加粗文本</strong>");
			expect(html).not.toContain("**加粗文本**");
			// Sanitization still applies: dangerous markup in source is stripped.
			expect(html).not.toContain("<script>");
		});

		it("renders image upload file input", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const fileInput = wrapper.find('input[type="file"]');
			expect(fileInput.exists()).toBe(true);
		});

		it("wraps the selected text in bold via the toolbar", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const textarea = wrapper.find('textarea[rows="15"]');
			await textarea.setValue("hello");
			textarea.element.setSelectionRange(0, 5);
			const boldBtn = wrapper.findAll('button[type="button"]').find((b) => b.text().trim() === "B");
			expect(boldBtn).toBeDefined();
			await boldBtn.trigger("click");
			await flushPromises();
			expect((textarea.element as HTMLTextAreaElement).value).toBe("**hello**");
		});

		it("inserts a heading at the cursor via the toolbar", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const textarea = wrapper.find('textarea[rows="15"]');
			await textarea.setValue("Title");
			textarea.element.setSelectionRange(0, 0);
			const h1Btn = wrapper.findAll('button[type="button"]').find((b) => b.text().trim() === "H1");
			expect(h1Btn).toBeDefined();
			await h1Btn.trigger("click");
			await flushPromises();
			expect((textarea.element as HTMLTextAreaElement).value).toBe("# Title");
		});

		it("inserts a link cursor at the edit position via the toolbar", async () => {
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const textarea = wrapper.find('textarea[rows="15"]');
			await textarea.setValue("");
			const linkBtn = wrapper
				.findAll('button[type="button"]')
				.find((b) => b.attributes("title") === "链接");
			expect(linkBtn).toBeDefined();
			await linkBtn.trigger("click");
			await flushPromises();
			expect((textarea.element as HTMLTextAreaElement).value).toContain("[");
			expect((textarea.element as HTMLTextAreaElement).value).toContain("](url)");
		});
	});

	describe("Unsaved-changes guard", () => {
		afterEach(() => {
			vi.restoreAllMocks();
			vi.unstubAllGlobals();
		});

		async function freshGuard() {
			// Reset the module graph so the vue-router mock and component
			// re-evaluate cleanly, then re-establish the shared stubs.
			capturedRouteLeave = null;
			vi.resetModules();
			// The route middleware that loads route-local locale bundles does not
			// run in this page-level mount; load the fresh module's admin table
			// explicitly after resetModules (same contract as production).
			const { loadAdminLocaleBundles } = await import("~~/composables/i18n");
			await loadAdminLocaleBundles();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("definePageMeta", vi.fn());
			vi.stubGlobal(
				"confirm",
				vi.fn(() => true),
			);
			setupRoute();
			setupMocks();
			const { default: PostEditor } = await import("@/pages/admin/posts/[id].vue");
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			return wrapper;
		}

		it("does NOT confirm on leave when the form is untouched", async () => {
			await freshGuard();
			expect(typeof capturedRouteLeave).toBe("function");
			const allowed = await (capturedRouteLeave as () => boolean | Promise<boolean>)();
			expect(globalThis.confirm as ReturnType<typeof vi.fn>).not.toHaveBeenCalled();
			expect(allowed).toBe(true);
		});

		it("flushes an auto-save instead of blocking when leaving with edits ", async () => {
			const wrapper = await freshGuard();
			// Make an edit to a dirty field
			const titleInput = wrapper.find('input[type="text"]');
			expect(titleInput.exists()).toBe(true);
			await titleInput.setValue("Changed Title");
			await flushPromises();

			const decided = await (capturedRouteLeave as () => boolean | Promise<boolean>)();
			// Auto-save persists the edit instead of prompting to abandon it…
			expect(globalThis.confirm).not.toHaveBeenCalled();
			expect(mockCreateAdminPost).toHaveBeenCalled();
			// …and navigation proceeds.
			expect(decided).toBe(true);
		});

		it("confirms before leaving when the leave-flush fails (deep-dive finding)", async () => {
			const wrapper = await freshGuard();
			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Changed Title");
			await flushPromises();

			// The flush now FAILS (e.g. network blip): the old fire-and-forget
			// silently dropped the draft past the route change. A confirmation
			// must surface the loss instead.
			mockCreateAdminPost.mockRejectedValueOnce(new Error("offline"));
			const decided = await (capturedRouteLeave as () => boolean | Promise<boolean>)();
			expect(globalThis.confirm).toHaveBeenCalledWith("有未保存的修改，确定离开吗？");
			// The stubbed confirm returns true → the operator chose to leave anyway.
			expect(decided).toBe(true);
		});

		it("Cancel on a dirty form confirms before discarding (declining aborts)", async () => {
			// Cancel on a dirty form now prompts (same confirm as the restore-
			// revision and route-leave guards): the button sits directly beside
			// Save, so a dirty form with failing autosave silently lost every
			// keystroke on click before. Declining aborts the discard.
			const wrapper = await freshGuard();
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			vi.stubGlobal(
				"confirm",
				vi.fn(() => false),
			);
			await wrapper.find('input[type="text"]').setValue("Changed Title");
			await flushPromises();

			const cancelBtn = wrapper.findAll("button").find((b) => b.text().includes("取消"));
			await cancelBtn?.trigger("click");
			await flushPromises();

			expect(globalThis.confirm as ReturnType<typeof vi.fn>).toHaveBeenCalled();
			// Declined → no navigation, no discard: the editor stays put.
			expect(mockNavigateTo).not.toHaveBeenCalled();
		});

		it("Cancel on a clean form discards without prompting", async () => {
			const wrapper = await freshGuard();
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			vi.stubGlobal(
				"confirm",
				vi.fn(() => false),
			);
			// No edits: the form is clean, so Cancel must not ask.
			const cancelBtn = wrapper.findAll("button").find((b) => b.text().includes("取消"));
			await cancelBtn?.trigger("click");
			await flushPromises();
			expect(globalThis.confirm as ReturnType<typeof vi.fn>).not.toHaveBeenCalled();
			expect(mockNavigateTo).toHaveBeenCalled();
		});
	});

	describe("Draft auto-save ", () => {
		let currentWrapper: VueWrapper | null = null;
		beforeEach(() => {
			vi.useFakeTimers();
			// The module-level mocks accumulate call history across tests;
			// clear them so each auto-save test asserts its own calls only.
			mockCreateAdminPost.mockClear();
			mockUpdateAdminPost.mockClear();
		});
		afterEach(() => {
			// Unmount before restoring real timers (same reason as the Round 257
			// autosave describe): the editor's onBeforeUnmount clears its pending
			// debounce against the current fake pool and drops the window
			// beforeunload listener, isolating each test from the last.
			currentWrapper?.unmount();
			currentWrapper = null;
			vi.useRealTimers();
			vi.restoreAllMocks();
			vi.unstubAllGlobals();
		});

		async function autosavePage(routeId = "new") {
			const mockNavigateTo = vi.fn();
			vi.stubGlobal("navigateTo", mockNavigateTo);
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("definePageMeta", vi.fn());
			setupRoute(routeId);
			setupMocks();
			mockCreateAdminPost.mockResolvedValue({ id: 7 });
			mockUpdateAdminPost.mockResolvedValue({ id: 7 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			currentWrapper = wrapper;
			return { wrapper, mockNavigateTo };
		}

		it("auto-creates a draft (with a derived slug) after the debounce and navigates to it", async () => {
			const { wrapper, mockNavigateTo } = await autosavePage("new");

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("My Auto Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# Draft body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			const [payload] = mockCreateAdminPost.mock.calls[0] as any[];
			expect(payload.title).toBe("My Auto Draft");
			expect(payload.slug).toBe("my-auto-draft");
			expect(payload.content).toBe("# Draft body");
			expect(wrapper.find('[data-testid="autosave-status"]').text()).toContain("已自动保存");
			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts/7", { replace: true });
		});

		it("manual Save on an existing post waits for an in-flight autosave", async () => {
			const { wrapper } = await autosavePage("1");
			const autosaveGate = Promise.withResolvers<{ id: number }>();
			mockUpdateAdminPost.mockImplementationOnce(() => autosaveGate.promise);

			await wrapper.find("#post-title").setValue("Autosaved first");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);

			// Manual Save must park until the earlier autosave lands, then send
			// the latest snapshot — never race two updates out of order.
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);

			autosaveGate.resolve({ id: 1 });
			await flushPromises();
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(2);
		});

		it("updates (not re-creates) the draft on later edits", async () => {
			const { wrapper } = await autosavePage("new");

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("My Auto Draft");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);

			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# Edits");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockUpdateAdminPost).toHaveBeenCalledWith(
				7,
				expect.objectContaining({ content: "# Edits" }),
			);
		});

		it("behaves as an existing post (Edit heading + version history) after the first auto-save creates the draft", async () => {
			// Regression: isNew/postId were setup-time consts, so after the first
			// auto-save pointed the address bar at the created draft the heading
			// kept saying "New Post" and version history never appeared until a
			// full reload. The hydratedId bridge must flip the UI in place.
			const { wrapper, mockNavigateTo } = await autosavePage("new");

			expect(wrapper.find("h1").text()).toContain("新建文章");
			expect(wrapper.find('[data-testid="revision-history"]').exists()).toBe(false);

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("My Auto Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# Draft body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockNavigateTo).toHaveBeenCalledWith("/admin/posts/7", { replace: true });
			await flushPromises();

			expect(wrapper.find("h1").text()).not.toContain("新建文章");
			expect(wrapper.find('[data-testid="revision-history"]').exists()).toBe(true);
		});

		it("manual Save after auto-save updates the autosaved draft instead of a second create (CRITICAL)", async () => {
			// After the debounced auto-save creates the draft and points the
			// address bar at /admin/posts/7, this component instance still holds
			// isNew/postId = null (setup-time consts; SPA reuses the instance on
			// param-only navigation). A plain create in manual Save would regenerate
			// the identical slug → backend 400 "Slug already exists" (or duplicate
			// the post with a changed slug). Save must target the autosaved draft.
			const { wrapper } = await autosavePage("new");

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("My Auto Draft");
			const contentTextarea = wrapper.find('textarea[rows="15"]');
			await contentTextarea.setValue("# Draft body");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();
			expect(mockCreateAdminPost).toHaveBeenCalledTimes(1); // draft exists

			mockCreateAdminPost.mockClear();
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockCreateAdminPost).not.toHaveBeenCalled();
			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);
			const [targetId, payload] = mockUpdateAdminPost.mock.calls[0] as [number, object];
			expect(targetId).toBe(7);
			expect(payload).toMatchObject({ slug: "my-auto-draft", title: "My Auto Draft" });
		});

		it("auto-saves edits to an existing post via the update endpoint", async () => {
			const { wrapper } = await autosavePage("1");

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Existing Updated");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalledWith(
				1,
				expect.objectContaining({ title: "Existing Updated" }),
			);
			expect(wrapper.find('[data-testid="autosave-status"]').text()).toContain("已自动保存");
		});

		it("coalesces a burst of edits into a single save", async () => {
			const { wrapper } = await autosavePage("1");

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("T1");
			await vi.advanceTimersByTimeAsync(400);
			await titleInput.setValue("T2");
			await vi.advanceTimersByTimeAsync(400);
			await titleInput.setValue("T3");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(mockUpdateAdminPost).toHaveBeenCalledTimes(1);
			expect(mockUpdateAdminPost).toHaveBeenCalledWith(1, expect.objectContaining({ title: "T3" }));
		});

		it("shows an error state when the auto-save fails", async () => {
			const { wrapper } = await autosavePage("new");
			mockCreateAdminPost.mockRejectedValue({ data: { detail: "Slug taken" } });

			const titleInput = wrapper.find('input[type="text"]');
			await titleInput.setValue("Collision Draft");
			await vi.advanceTimersByTimeAsync(1000);
			await flushPromises();

			expect(wrapper.find('[data-testid="autosave-status"]').text()).toContain("Slug taken");
		});
	});

	describe("Version history ", () => {
		beforeEach(() => {
			setupRoute("1");
			setupMocks();
			vi.stubGlobal("useRuntimeConfig", () => ({
				public: { apiUrl: "http://localhost:18888" },
			}));
			vi.stubGlobal("useHead", vi.fn());
			vi.stubGlobal("definePageMeta", vi.fn());
			mockFetchPostRevisions.mockResolvedValue([
				{ id: 2, created_at: "2026-01-02T00:00:00Z", title: "existing-post", published: false },
				{ id: 1, created_at: "2026-01-01T00:00:00Z", title: "existing-post", published: false },
			]);
			mockRestorePostRevision.mockResolvedValue({ id: 1 });
		});
		afterEach(() => {
			vi.restoreAllMocks();
			mockFetchPostRevisions.mockClear();
			mockFetchPostRevisionDiff.mockClear();
			mockRestorePostRevision.mockClear();
		});

		async function mountEdit(refreshFn?: ReturnType<typeof vi.fn>) {
			mockFetchAdminPost.mockReturnValue({
				data: ref(mockExistingPost),
				pending: ref(false),
				error: ref(null),
				refresh: refreshFn ?? vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			return wrapper;
		}

		it("renders the history panel only for an existing post and lists revisions when opened", async () => {
			const wrapper = await mountEdit();
			expect(wrapper.find('[data-testid="revision-history"]').exists()).toBe(true);
			expect(wrapper.text()).toContain("版本历史");

			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();

			expect(mockFetchPostRevisions).toHaveBeenCalledWith(1);
			expect(wrapper.findAll('[data-testid="revision-row"]').length).toBe(2);
			expect(wrapper.find('[data-testid="revision-row"]').text()).toContain("恢复此版本");
		});

		it("restores a revision and reloads the live post", async () => {
			const refreshFn = vi.fn();
			const wrapper = await mountEdit(refreshFn);
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();

			const restoreBtn = wrapper.findAll("button").find((b) => b.text().includes("恢复此版本"));
			expect(restoreBtn).toBeDefined();
			await restoreBtn?.trigger("click");
			await flushPromises();

			expect(mockRestorePostRevision).toHaveBeenCalledWith(1, 2); // newest revision id
			expect(refreshFn).toHaveBeenCalled();
			expect(wrapper.find('[data-testid="revision-message"]').text()).toContain("已恢复所选版本");
		});

		it("opens a revision diff, renders line classes and summary, and closes it", async () => {
			mockFetchPostRevisionDiff.mockResolvedValue({
				revision_id: 2,
				against_revision_id: null,
				added: 1,
				removed: 1,
				truncated: false,
				lines: [
					{ kind: "context", old_line: 1, new_line: 1, text: "keep" },
					{ kind: "remove", old_line: 2, new_line: null, text: "old line" },
					{ kind: "add", old_line: null, new_line: 2, text: "new line" },
				],
			});
			const wrapper = await mountEdit();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();

			const compareBtn = wrapper.findAll('[data-testid="revision-compare"]')[0];
			expect(compareBtn.text()).toContain("与当前版本对比");
			await compareBtn.trigger("click");
			await flushPromises();

			expect(mockFetchPostRevisionDiff).toHaveBeenCalledWith(1, 2);
			const diff = wrapper.find('[data-testid="revision-diff"]');
			expect(diff.exists()).toBe(true);
			expect(wrapper.find('[data-testid="revision-diff-summary"]').text()).toContain("新增：1");
			expect(wrapper.find('[data-testid="revision-diff-summary"]').text()).toContain("删除：1");

			const lines = wrapper.findAll('[data-testid="revision-diff-line"]');
			expect(lines).toHaveLength(3);
			expect(lines[0].attributes("data-kind")).toBe("context");
			expect(lines[0].classes()).toContain("diff-context");
			expect(lines[1].attributes("data-kind")).toBe("remove");
			expect(lines[1].classes()).toContain("diff-remove");
			expect(lines[1].classes()).toContain("bg-red-50");
			expect(lines[1].text()).toContain("-");
			expect(lines[2].attributes("data-kind")).toBe("add");
			expect(lines[2].classes()).toContain("diff-add");
			expect(lines[2].classes()).toContain("bg-green-50");
			expect(lines[2].text()).toContain("new line");

			await wrapper.find('[data-testid="revision-diff-close"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="revision-diff"]').exists()).toBe(false);
			expect(wrapper.findAll('[data-testid="revision-diff-line"]')).toHaveLength(0);
			// Closing the diff leaves the revision list and restore action intact.
			expect(wrapper.findAll('[data-testid="revision-row"]')).toHaveLength(2);
		});

		it("shows a loading state while the revision diff is fetched", async () => {
			const gate = Promise.withResolvers<any>();
			mockFetchPostRevisionDiff.mockReturnValue(gate.promise);
			const wrapper = await mountEdit();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.findAll('[data-testid="revision-compare"]')[0].trigger("click");
			await flushPromises();

			expect(wrapper.find('[data-testid="revision-diff-loading"]').exists()).toBe(true);
			expect(wrapper.find('[data-testid="revision-diff-loading"]').text()).toContain(
				"正在加载差异",
			);

			gate.resolve({
				revision_id: 2,
				against_revision_id: null,
				added: 0,
				removed: 0,
				truncated: false,
				lines: [],
			});
			await flushPromises();
			expect(wrapper.find('[data-testid="revision-diff-loading"]').exists()).toBe(false);
			expect(wrapper.find('[data-testid="revision-diff-empty"]').text()).toContain("内容没有变化");
		});

		it("shows the revision diff error state", async () => {
			mockFetchPostRevisionDiff.mockRejectedValue(new Error("diff down"));
			const wrapper = await mountEdit();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.findAll('[data-testid="revision-compare"]')[0].trigger("click");
			await flushPromises();

			const error = wrapper.find('[data-testid="revision-diff-error"]');
			expect(error.exists()).toBe(true);
			expect(error.attributes("role")).toBe("alert");
			expect(error.text()).toContain("加载差异失败");
		});

		it("surfaces the backend detail when revision diff fails", async () => {
			mockFetchPostRevisionDiff.mockRejectedValue({ data: { detail: "Revision not found" } });
			const wrapper = await mountEdit();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.findAll('[data-testid="revision-compare"]')[0].trigger("click");
			await flushPromises();

			expect(wrapper.find('[data-testid="revision-diff-error"]').text()).toContain(
				"Revision not found",
			);
		});

		it("shows a truncated diff notice", async () => {
			mockFetchPostRevisionDiff.mockResolvedValue({
				revision_id: 2,
				against_revision_id: null,
				added: 1200,
				removed: 1,
				truncated: true,
				lines: [{ kind: "add", old_line: null, new_line: 1, text: "line 0" }],
			});
			const wrapper = await mountEdit();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.findAll('[data-testid="revision-compare"]')[0].trigger("click");
			await flushPromises();

			expect(wrapper.find('[data-testid="revision-diff-truncated"]').text()).toContain("已截断");
			expect(wrapper.find('[data-testid="revision-diff-summary"]').text()).toContain("新增：1200");
		});
	});

	describe("Branch-gap coverage (editor)", () => {
		beforeEach(() => {
			vi.stubGlobal("navigateTo", vi.fn());
		});

		it("does not auto-create a draft while the title is empty", async () => {
			// runAutosave early-returns on a title-less new form — an empty new
			// post has nothing worth persisting (L373 `if (!payload.title) return`).
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("new");
				setupMocks();
				mockCreateAdminPost.mockClear();
				mockUpdateAdminPost.mockClear();
				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				const contentTextarea = wrapper.find('textarea[rows="15"]');
				await contentTextarea.setValue("# only content, no title");
				await vi.advanceTimersByTimeAsync(1000);
				await flushPromises();

				expect(mockCreateAdminPost).not.toHaveBeenCalled();
				expect(mockUpdateAdminPost).not.toHaveBeenCalled();
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("flushes and warns via beforeunload when the form is dirty", async () => {
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("new");
				setupMocks();
				mockCreateAdminPost.mockClear();
				mockUpdateAdminPost.mockClear();
				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				await wrapper.find('input[type="text"]').setValue("Dirty Title");
				await flushPromises();

				const event = new Event("beforeunload", { cancelable: true });
				window.dispatchEvent(event);
				await vi.advanceTimersByTimeAsync(1000);
				await flushPromises();

				expect((event as Event & { defaultPrevented?: boolean }).defaultPrevented).toBe(true);
				expect(mockCreateAdminPost).toHaveBeenCalled();
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("round-trips a naive-UTC publish_at into the local datetime input on load", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, publish_at: "2024-05-05T10:00:00" }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect((wrapper.find("#publish_at").element as HTMLInputElement).value).not.toBe("");
		});

		it("tolerates an invalid publish_at on an existing post", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, publish_at: "garbage-date" }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect((wrapper.find("#publish_at").element as HTMLInputElement).value).toBe("");
		});

		it("fills safe defaults when an existing post omits optional fields", async () => {
			setupRoute("5");
			setupMocks();
			mockFetchAdminPost.mockReturnValue({
				data: ref({
					id: 5,
					title: null,
					slug: null,
					content: null,
					excerpt: null,
					published: false,
					pinned: false,
					publish_at: null,
					category_id: null,
					tag_ids: null,
					cover_image: null,
					series_id: null,
					series_order: null,
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect((wrapper.find('input[type="text"]').element as HTMLInputElement).value).toBe("");
			expect((wrapper.find('input[type="number"]').element as HTMLInputElement).value).toBe("0");
			const tagCbx = wrapper.find('input[type="checkbox"]');
			expect((tagCbx.element as HTMLInputElement).checked).toBe(false);
		});

		it("refuses to notify a published post that has no slug yet", async () => {
			setupRoute("1");
			setupMocks();
			mockNotifyPushSubscribers.mockClear();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			await wrapper.find("#post-slug").setValue("");
			await flushPromises();
			const notifyBtn = wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			await notifyBtn?.trigger("click");
			await flushPromises();

			expect(mockNotifyPushSubscribers).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("请先保存文章以生成 slug");
		});

		it("refuses to notify while the form is dirty and unsaved (no persisted content)", async () => {
			// A notify is a broadcast to every subscriber, so it must not send the
			// in-memory draft: a new, titleless post that can't be autosaved yet
			// (no title to derive a slug from) must refuse to notify with a
			// "save first" message instead of pushing formData straight out
			// (deep-dive finding).
			setupRoute("new");
			setupMocks();
			mockNotifyPushSubscribers.mockClear();
			mockNotifyPushSubscribers.mockResolvedValue({ total: 1, sent: 1, failed: 0, removed: 0 });
			mockCreateAdminPost.mockResolvedValue({ id: 1 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			await wrapper.find("#published").setChecked();
			await wrapper.find("#post-slug").setValue("abc");
			await flushPromises();

			const notifyBtn = wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			await notifyBtn?.trigger("click");
			await flushPromises();

			// The post is dirty and unsaved → the push must not fire with the
			// in-memory draft; the user is told to save first.
			expect(mockNotifyPushSubscribers).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("有未保存的修改且保存未成功");
		});

		it("notifies a saved published post that is not dirty (persisted form state)", async () => {
			// A clean (already-saved) published post notifies immediately with the
			// persisted slug — the dirty-flush guard must not block a clean form.
			setupRoute("1");
			setupMocks();
			mockNotifyPushSubscribers.mockClear();
			mockNotifyPushSubscribers.mockResolvedValue({ total: 1, sent: 1, failed: 0, removed: 0 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			const notifyBtn = wrapper.findAll("button").find((b) => b.text().includes("通知订阅者"));
			await notifyBtn?.trigger("click");
			await flushPromises();

			expect(mockNotifyPushSubscribers).toHaveBeenCalledTimes(1);
			const [payload] = mockNotifyPushSubscribers.mock.calls[0] as any[];
			expect(payload.title).toBe("Existing Post");
			expect(payload.url).toBe("/posts/existing-post");
		});

		it("shows an unparseable revision timestamp as-is", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockResolvedValue([
				{ id: 1, created_at: "not-a-date", title: "existing-post", published: false },
			]);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("not-a-date");
		});

		it("closes the revision panel on a second toggle without refetching", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockClear();
			mockFetchPostRevisions.mockResolvedValue([
				{ id: 1, created_at: "2026-01-01T00:00:00Z", title: "existing-post", published: false },
			]);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			const toggle = wrapper.find('[data-testid="revision-toggle"]');
			await toggle.trigger("click");
			await flushPromises();
			expect(mockFetchPostRevisions).toHaveBeenCalledTimes(1);
			await toggle.trigger("click");
			await flushPromises();
			expect(wrapper.findAll('[data-testid="revision-row"]')).toHaveLength(0);
			expect(mockFetchPostRevisions).toHaveBeenCalledTimes(1);
		});

		it("removes a tag from the selection when its checkbox is unchecked", async () => {
			setupRoute("1");
			setupMocks();
			mockUpdateAdminPost.mockClear();
			mockUpdateAdminPost.mockResolvedValue({ id: 1 });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			// mockExistingPost ships tag_ids [1] (React) → pre-checked.
			const tagCbx = wrapper.find('input[type="checkbox"]');
			expect((tagCbx.element as HTMLInputElement).checked).toBe(true);
			await tagCbx.setChecked(false);
			await flushPromises();
			expect((tagCbx.element as HTMLInputElement).checked).toBe(false);

			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();
			const [id, payload] = mockUpdateAdminPost.mock.calls.at(-1) as any[];
			expect(id).toBe(1);
			expect(payload.tag_ids).toEqual([]);
		});

		it("wraps selected text in an edit link from the toolbar", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const textarea = wrapper.find('textarea[rows="15"]');
			await textarea.setValue("hello world");
			textarea.element.setSelectionRange(0, 5);
			const linkBtn = wrapper.findAll("button").find((b) => b.attributes("title") === "链接");
			expect(linkBtn).toBeDefined();
			await linkBtn?.trigger("click");
			await flushPromises();
			expect((textarea.element as HTMLTextAreaElement).value).toBe("[hello](url) world");
		});

		it("renders the empty version-history message", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockResolvedValue([]);
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("暂无历史版本");
		});

		it("renders the version-history load error", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockRejectedValue(new Error("revs down"));
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[role="alert"]').text()).toContain("加载版本历史失败");
		});

		it("aborts a revision restore when dirty edits are declined", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockResolvedValue([
				{ id: 2, created_at: "2026-01-02T00:00:00Z", title: "existing-post", published: false },
			]);
			mockRestorePostRevision.mockClear();
			const originalConfirm = window.confirm;
			window.confirm = vi.fn(() => false);
			try {
				const PostEditor = await loadPage();
				const wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				await wrapper.find('input[type="text"]').setValue("Changed title");
				await flushPromises();
				await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
				await flushPromises();
				const restoreBtn = wrapper.findAll("button").find((b) => b.text().includes("恢复此版本"));
				await restoreBtn?.trigger("click");
				await flushPromises();
				expect(window.confirm).toHaveBeenCalled();
				expect(mockRestorePostRevision).not.toHaveBeenCalled();
			} finally {
				window.confirm = originalConfirm;
			}
		});

		it("surfaces the restore failure detail from the backend", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchPostRevisions.mockResolvedValue([
				{ id: 2, created_at: "2026-01-02T00:00:00Z", title: "existing-post", published: false },
			]);
			mockRestorePostRevision.mockRejectedValue({
				data: { detail: "Restore blocked" },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			await wrapper.find('[data-testid="revision-toggle"]').trigger("click");
			await flushPromises();
			const restoreBtn = wrapper.findAll("button").find((b) => b.text().includes("恢复此版本"));
			await restoreBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="revision-message"]').text()).toContain("Restore blocked");
			expect(wrapper.find('[data-testid="revision-message"]').attributes("role")).toBe("alert");
		});

		it("shows the no-matching-tags hint while searching the tag picker", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			const search = wrapper.find('input[aria-label="搜索标签…"]');
			expect(search.exists()).toBe(true);
			await search.setValue("zzz-none");
			await flushPromises();
			expect(wrapper.text()).toContain("没有匹配的标签");
		});

		it("renders the no-tags placeholder when the tag list is empty", async () => {
			setupRoute("new");
			setupMocks();
			mockFetchAdminTags.mockReturnValue({
				data: ref([]),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("暂无标签");
		});

		it("auto-generates a slug from the title via the auto-Slug button", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await wrapper.find('input[type="text"]').setValue("My Cool Post");
			const slugBtn = wrapper.findAll("button").find((b) => b.text().includes("自动生成 Slug"));
			expect(slugBtn).toBeDefined();
			await slugBtn?.trigger("click");
			await flushPromises();
			const slugInput = wrapper.findAll('input[type="text"]')[1];
			expect((slugInput.element as HTMLInputElement).value).toBe("my-cool-post");
		});

		it("falls back to the generic load error when the fetch error has no message", async () => {
			setupRoute("1");
			setupMocks();
			mockFetchAdminPost.mockReturnValue({
				data: ref(null),
				pending: ref(false),
				error: ref({}),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("加载文章失败");
		});

		it("surfaces a taxonomy load failure with a working retry", async () => {
			setupRoute("new");
			setupMocks();
			const refreshCats = vi.fn();
			mockFetchAdminCategories.mockReturnValue({
				data: ref(null),
				pending: ref(false),
				error: ref(new Error("cats down")),
				refresh: refreshCats,
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("分类/标签/系列加载失败");
			await wrapper.find('[role="alert"] button').trigger("click");
			expect(refreshCats).toHaveBeenCalled();
		});

		it("falls back to the generic autosave error message", async () => {
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("new");
				setupMocks();
				mockCreateAdminPost.mockClear();
				mockCreateAdminPost.mockRejectedValue(new Error("net down"));
				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				await wrapper.find('input[type="text"]').setValue("A Draft");
				await vi.advanceTimersByTimeAsync(1000);
				await flushPromises();
				expect(wrapper.find('[data-testid="autosave-status"]').text()).toContain(
					"自动保存失败，请重试",
				);
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("shows the scheduled badge for a published post with a future publish time", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await wrapper.find("#published").setChecked();
			await wrapper.find("#publish_at").setValue("2030-01-05T10:00");
			await flushPromises();
			// The badge is its own span with the exact label (the schedule label
			// row reads "定时发布 (可选)", so match the badge text exactly).
			expect(wrapper.findAll("span").some((s) => s.text().trim() === "定时发布")).toBe(true);
		});

		it("toggles the pinned label when the pinned checkbox is checked", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			expect(wrapper.text()).toContain("📌 置顶文章");
			await wrapper.find("#pinned").setChecked();
			await flushPromises();
			expect(wrapper.text()).toContain("已置顶");
		});
	});

	describe("Author attribution ", () => {
		const authorSelect = (wrapper: VueWrapper) => wrapper.find("#post-author");

		function fillRequired(wrapper: VueWrapper) {
			const inputs = wrapper.findAll('input[type="text"]');
			return inputs[0].setValue("Author Post").then(() => inputs[1].setValue("author-post"));
		}

		it("renders the author picker with 'me' + pen-named admins on create", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			expect(wrapper.text()).toContain("我（当前编辑）");
			expect(wrapper.text()).toContain("Editor Pen");
			// The writing admin is the default (backend would default it anyway).
			expect((authorSelect(wrapper).element as HTMLSelectElement).value).toBe("1");
		});

		it("submits the default author (writing admin) on create", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await fillRequired(wrapper);
			const textarea = wrapper.find("textarea");
			await textarea.setValue("# Content");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			const [payload] = mockCreateAdminPost.mock.calls.at(-1) as any[];
			expect(payload.author_id).toBe(1);
		});

		it("submits a different author when one is picked", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await fillRequired(wrapper);
			const textarea = wrapper.find("textarea");
			await textarea.setValue("# Content");
			await authorSelect(wrapper).setValue("2"); // Editor Pen
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			const [payload] = mockCreateAdminPost.mock.calls.at(-1) as any[];
			expect(payload.author_id).toBe(2);
		});

		it("pre-selects the stored author when editing an attributed post", async () => {
			setupRoute("1");
			// The existing post is attributed to Editor Pen (id 2).
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, author_id: 2 }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			expect((authorSelect(wrapper).element as HTMLSelectElement).value).toBe("2");
		});

		it("defaults a stored-but-authorless post to the writing admin", async () => {
			setupRoute("1");
			mockFetchAdminPost.mockReturnValue({
				data: ref({ ...mockExistingPost, author_id: null }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			expect((authorSelect(wrapper).element as HTMLSelectElement).value).toBe("1");
		});
	});

	describe("Post templates", () => {
		beforeEach(() => {
			mockListPostTemplates.mockClear();
			mockApplyPostTemplate.mockClear();
			vi.stubGlobal(
				"navigateTo",
				vi.fn(() => Promise.resolve()),
			);
		});

		it("fills a new post from the resolved template defaults and never publishes", async () => {
			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await wrapper.find('[data-testid="templates-toggle"]').trigger("click");
			await flushPromises();
			expect(mockListPostTemplates).toHaveBeenCalledTimes(1);
			expect(wrapper.text()).toContain("Weekly digest");

			await wrapper.find('[data-testid="template-apply"]').trigger("click");
			await flushPromises();
			expect(mockApplyPostTemplate).toHaveBeenCalledWith(7);

			expect((wrapper.find("#post-title").element as HTMLInputElement).value).toBe(
				"Template title",
			);
			expect((wrapper.find("#post-slug").element as HTMLInputElement).value).toBe("template-slug");
			expect((wrapper.find("#post-content").element as HTMLTextAreaElement).value).toBe(
				"# Template body",
			);
			expect((wrapper.find("#post-category").element as HTMLSelectElement).value).toBe("1");
			expect((wrapper.find("#post-series").element as HTMLSelectElement).value).toBe("2");
			expect((wrapper.find("#published").element as HTMLInputElement).checked).toBe(false);
			expect(mockCreateAdminPost).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("已应用模板");
		});

		it("requires explicit field confirmation before replacing an existing post", async () => {
			setupRoute("1");
			setupMocks();
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await wrapper.find('[data-testid="templates-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="template-apply"]').trigger("click");
			await flushPromises();

			// No field changes until the operator confirms.
			expect(wrapper.find('[data-testid="template-confirm"]').exists()).toBe(true);
			expect(mockApplyPostTemplate).not.toHaveBeenCalled();
			expect((wrapper.find("#post-title").element as HTMLInputElement).value).toBe("Existing Post");
			expect((wrapper.find("#post-content").element as HTMLTextAreaElement).value).toBe(
				"# Existing Content",
			);
			expect((wrapper.find("#published").element as HTMLInputElement).checked).toBe(true);

			// Confirm only the body field.
			const confirm = wrapper.find('[data-testid="template-confirm"]');
			const boxes = confirm.findAll('input[type="checkbox"]');
			expect(boxes).toHaveLength(6);
			await boxes[0]!.setValue(false);
			await boxes[1]!.setValue(false);
			await boxes[3]!.setValue(false);
			await boxes[4]!.setValue(false);
			await boxes[5]!.setValue(false);
			await wrapper.find('[data-testid="template-confirm-apply"]').trigger("click");
			await flushPromises();

			expect((wrapper.find("#post-content").element as HTMLTextAreaElement).value).toBe(
				"# Template body",
			);
			expect((wrapper.find("#post-title").element as HTMLInputElement).value).toBe("Existing Post");
			expect((wrapper.find("#post-slug").element as HTMLInputElement).value).toBe("existing-post");
			expect((wrapper.find("#post-category").element as HTMLSelectElement).value).toBe("1");
			expect((wrapper.find("#post-series").element as HTMLSelectElement).value).toBe("2");
			expect((wrapper.find("#published").element as HTMLInputElement).checked).toBe(true);
			expect(mockApplyPostTemplate).not.toHaveBeenCalled();
			expect(wrapper.find('[data-testid="template-confirm"]').exists()).toBe(false);
		});

		it("shows template load errors with a retry", async () => {
			setupRoute("new");
			setupMocks();
			mockListPostTemplates.mockRejectedValueOnce(new Error("network"));
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await wrapper.find('[data-testid="templates-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("加载模板失败");
			const retry = wrapper
				.find('[data-testid="post-templates"]')
				.findAll("button")
				.find((b) => b.text().includes("重试"));
			expect(retry).toBeDefined();
			await retry?.trigger("click");
			await flushPromises();
			expect(mockListPostTemplates).toHaveBeenCalledTimes(2);
			expect(wrapper.text()).toContain("Weekly digest");
		});

		it("surfaces apply errors for a new post", async () => {
			setupRoute("new");
			setupMocks();
			mockApplyPostTemplate.mockRejectedValueOnce({
				status: 422,
				data: { error: { message: "Tag 'React' not found" } },
			});
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);

			await wrapper.find('[data-testid="templates-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="template-apply"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("Tag 'React' not found");
		});
	});

	describe("Offline drafts", () => {
		beforeEach(() => {
			vi.stubGlobal(
				"navigateTo",
				vi.fn(() => Promise.resolve()),
			);
		});

		it("offers to restore or discard a differing local draft on load", async () => {
			setupRoute("1");
			setupMocks();
			writeOfflinePostDraft("1", { title: "Recovered Local Title", content: "# Local Body" });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			expect(wrapper.find('[data-testid="offline-draft-recovery"]').exists()).toBe(true);
			expect(wrapper.text()).toContain("发现本机离线草稿");
			expect((wrapper.find('input[type="text"]').element as HTMLInputElement).value).toBe(
				"Existing Post",
			);

			await wrapper.find('[data-testid="offline-draft-discard"]').trigger("click");
			expect(wrapper.find('[data-testid="offline-draft-recovery"]').exists()).toBe(false);
			expect(readOfflinePostDraft("1")).toBeNull();
		});

		it("restores a local draft into the form and keeps it locally until saved", async () => {
			setupRoute("1");
			setupMocks();
			writeOfflinePostDraft("1", { title: "Recovered Local Title", content: "# Local Body" });
			const PostEditor = await loadPage();
			const wrapper = await mountWithSuspense(PostEditor);
			await flushPromises();

			await wrapper.find('[data-testid="offline-draft-restore"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="offline-draft-recovery"]').exists()).toBe(false);
			expect((wrapper.find('input[type="text"]').element as HTMLInputElement).value).toBe(
				"Recovered Local Title",
			);
			const stored = readOfflinePostDraft("1");
			expect(stored).not.toBeNull();
			expect(sanitizeOfflineDraftForm(stored?.form, {}).title).toBe("Recovered Local Title");
			expect(wrapper.find('[data-testid="offline-draft-saved"]').exists()).toBe(true);
		});

		it("persists a local draft when autosave fails and clears it after a later save succeeds", async () => {
			vi.useFakeTimers();
			let wrapper: VueWrapper | null = null;
			try {
				setupRoute("1");
				setupMocks();
				mockUpdateAdminPost.mockRejectedValueOnce({ data: { detail: "network down" } });
				const PostEditor = await loadPage();
				wrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				const titleInput = wrapper.find('input[type="text"]');

				await titleInput.setValue("Offline Edit");
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				await flushPromises();

				expect(mockUpdateAdminPost).toHaveBeenCalled();
				const draft = readOfflinePostDraft("1");
				expect(draft).not.toBeNull();
				expect(sanitizeOfflineDraftForm(draft?.form, {}).title).toBe("Offline Edit");
				expect(wrapper.find('[data-testid="offline-draft-saved"]').exists()).toBe(true);

				mockUpdateAdminPost.mockResolvedValueOnce({ id: 1 });
				await titleInput.setValue("Back Online");
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				await flushPromises();

				expect(readOfflinePostDraft("1")).toBeNull();
				expect(wrapper.find('[data-testid="offline-draft-saved"]').exists()).toBe(false);
			} finally {
				wrapper?.unmount();
				vi.useRealTimers();
			}
		});

		it("recovers a failed new-post draft from /admin/posts/new", async () => {
			vi.useFakeTimers();
			let firstWrapper: VueWrapper | null = null;
			try {
				setupRoute("new");
				setupMocks();
				mockCreateAdminPost.mockRejectedValueOnce({ data: { detail: "offline" } });
				const PostEditor = await loadPage();
				firstWrapper = await mountWithSuspense(PostEditor);
				await flushPromises();
				await firstWrapper.find('input[type="text"]').setValue("Offline New Post");
				await flushPromises();
				await vi.advanceTimersByTimeAsync(800);
				await flushPromises();

				const draft = readOfflinePostDraft("new");
				expect(draft).not.toBeNull();
				expect(sanitizeOfflineDraftForm(draft?.form, {}).title).toBe("Offline New Post");
			} finally {
				firstWrapper?.unmount();
				vi.useRealTimers();
			}

			setupRoute("new");
			setupMocks();
			const PostEditor = await loadPage();
			const secondWrapper = await mountWithSuspense(PostEditor);
			await flushPromises();
			expect(secondWrapper.find('[data-testid="offline-draft-recovery"]').exists()).toBe(true);
			await secondWrapper.find('[data-testid="offline-draft-restore"]').trigger("click");
			await flushPromises();
			expect((secondWrapper.find('input[type="text"]').element as HTMLInputElement).value).toBe(
				"Offline New Post",
			);
		});
	});
});
