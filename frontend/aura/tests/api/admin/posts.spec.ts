import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";
import { ref } from "vue";

import {
	batchUpdateAdminPostStatus,
	batchUpdateAdminPostTaxonomy,
	createAdminPost,
	createAITranslationDraft,
	generateAIReview,
	generateAISummary,
	issuePublicationManifest,
	anchorPublicationManifest,
	refreshPublicationManifestAnchor,
	createPostPreviewLink,
	createTranslationDraft,
	fetchAdminPostMarkdown,
	linkPostTranslation,
	unlinkPostTranslation,
	importAdminPost,
	previewAdminPostImport,
	deleteAdminPost,
	getAdminPost,
	getAdminPosts,
	getAdminPostViewsTrend,
	getPostRevisionDiff,
	getPostRevisions,
	listPostPreviewLinks,
	restorePostRevision,
	revokeAllPostPreviewLinks,
	revokePostPreviewLink,
	updateAdminPost,
	useAdminPost,
	useAdminPosts,
	usePostRevisions,
} from "~~/api/admin/posts";

let queryCalls: Array<{ path: unknown; options: Record<string, unknown> }>;
let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	queryCalls = [];
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal(
		"useFetch",
		vi.fn((path: unknown, options: Record<string, unknown> = {}) => {
			queryCalls.push({ path, options });
			return { data: null, error: null };
		}),
	);
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({});
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin post queries", () => {
	it("lists posts reactively with search/filter/pagination query", () => {
		useAdminPosts({ q: "vue", status: "published", skip: 20, limit: 10 });

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/admin/posts?q=vue&status=published&skip=20&limit=10");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(queryCalls[0].options.server).toBe(false);
	});

	it("re-evaluates the listing path when a filter params ref changes", () => {
		const params = ref({ q: "vue", status: "draft", skip: 20, limit: 10 });
		useAdminPosts(params);

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/admin/posts?q=vue&status=draft&skip=20&limit=10");
		params.value = { status: "published", skip: 40, limit: 10 };
		expect(path()).toBe("/api/admin/posts?status=published&skip=40&limit=10");
	});

	it("omits empty list filters", () => {
		useAdminPosts();

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/admin/posts");
	});

	it("fetches a post for editing reactively", () => {
		useAdminPost(42);

		expect(queryCalls[0].path).toBe("/api/admin/posts/42");
		expect(queryCalls[0].options.server).toBe(false);
	});

	it("lists post revisions reactively", () => {
		usePostRevisions(42);

		expect(queryCalls[0].path).toBe("/api/admin/posts/42/revisions");
		expect(queryCalls[0].options.server).toBe(false);
	});
});

describe("admin post command", () => {
	it("lists a page of admin posts imperatively with admin headers", async () => {
		await getAdminPosts({ q: "vue", status: "published", skip: 100, limit: 100 });

		expect(commandCalls[0].path).toBe("/api/admin/posts");
		expect(commandCalls[0].options.query).toEqual({
			q: "vue",
			status: "published",
			skip: 100,
			limit: 100,
		});
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});
	it("fetches a post imperatively", async () => {
		await getAdminPost(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("loads revision history imperatively", async () => {
		await getPostRevisions(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/revisions");
	});

	it("fetches a revision diff against the current post", async () => {
		await getPostRevisionDiff(42, 7);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/revisions/7/diff");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.query).toBeUndefined();
	});

	it("fetches a revision diff against another revision", async () => {
		await getPostRevisionDiff(42, 7, 6);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/revisions/7/diff");
		expect(commandCalls[0].options.query).toEqual({ against_revision_id: 6 });
	});

	it("restores a revision with POST", async () => {
		await restorePostRevision(42, 7);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/revisions/7/restore");
		expect(commandCalls[0].options.method).toBe("POST");
	});

	it("creates a post with a POST body", async () => {
		await createAdminPost({ title: "T", slug: "t", content: "# c", published: false });

		expect(commandCalls[0].path).toBe("/api/admin/posts");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({
			title: "T",
			slug: "t",
			content: "# c",
			published: false,
		});
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("updates a post with PUT", async () => {
		await updateAdminPost(10, { title: "Updated" });

		expect(commandCalls[0].path).toBe("/api/admin/posts/10");
		expect(commandCalls[0].options.method).toBe("PUT");
		expect(commandCalls[0].options.body).toEqual({ title: "Updated" });
	});

	it("deletes a post with DELETE", async () => {
		await deleteAdminPost(5);

		expect(commandCalls[0].path).toBe("/api/admin/posts/5");
		expect(commandCalls[0].options.method).toBe("DELETE");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("downloads a post Markdown export as text", async () => {
		await fetchAdminPostMarkdown(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/export");
		expect(commandCalls[0].options.responseType).toBe("text");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("posts a bulk taxonomy payload", async () => {
		await batchUpdateAdminPostTaxonomy({
			ids: [3, 4],
			category_id: null,
			add_tag_ids: [10],
			remove_tag_ids: [11],
		});

		expect(commandCalls[0].path).toBe("/api/admin/posts/bulk/taxonomy");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.body).toEqual({
			ids: [3, 4],
			category_id: null,
			add_tag_ids: [10],
			remove_tag_ids: [11],
		});
	});

	it("posts a bounded bulk status payload", async () => {
		await batchUpdateAdminPostStatus([3, 4], "published");

		expect(commandCalls[0].path).toBe("/api/admin/posts/bulk/status");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.body).toEqual({ ids: [3, 4], status: "published" });
	});

	it("previews and imports Markdown as multipart uploads", async () => {
		const file = new File(["---\ntitle: X\n---\nbody"], "x.md", { type: "text/markdown" });
		await previewAdminPostImport(file);
		await importAdminPost(file);

		expect(commandCalls[0].path).toBe("/api/admin/posts/import/preview");
		expect(commandCalls[1].path).toBe("/api/admin/posts/import");
		for (const call of commandCalls) {
			expect(call.options.method).toBe("POST");
			expect(call.options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
			expect((call.options.body as FormData).get("file")).toBe(file);
		}
	});

	it("creates, links, and unlinks translations with admin calls", async () => {
		await createTranslationDraft(42, "en");
		await createAITranslationDraft(42, "en");
		await linkPostTranslation(42, "english-slug");
		await linkPostTranslation(42, 7);
		await unlinkPostTranslation(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/translations/new");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({ language: "en" });
		expect(commandCalls[1].path).toBe("/api/admin/posts/42/translations/ai-draft");
		expect(commandCalls[1].options.method).toBe("POST");
		expect(commandCalls[1].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[1].options.body).toEqual({ language: "en" });
		expect(commandCalls[2].path).toBe("/api/admin/posts/42/translations");
		expect(commandCalls[2].options.body).toEqual({ target_slug: "english-slug" });
		expect(commandCalls[3].options.body).toEqual({ target_post_id: 7 });
		expect(commandCalls[4].path).toBe("/api/admin/posts/42/translations");
		expect(commandCalls[4].options.method).toBe("DELETE");
		expect(commandCalls[4].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("issues a publication manifest with an admin POST and no body", async () => {
		await issuePublicationManifest(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/manifests");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.body).toBeUndefined();
	});

	it("anchors and refreshes a publication manifest with admin POSTs and no body", async () => {
		await anchorPublicationManifest(42, 3);
		await refreshPublicationManifestAnchor(42, 3);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/manifests/3/anchor");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.body).toBeUndefined();
		expect(commandCalls[1].path).toBe("/api/admin/posts/42/manifests/3/anchor/refresh");
		expect(commandCalls[1].options.method).toBe("POST");
		expect(commandCalls[1].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[1].options.body).toBeUndefined();
	});

	it("requests an AI summary suggestion with an admin POST and no body", async () => {
		await generateAISummary(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/ai-summary");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.body).toBeUndefined();
	});

	it("requests an AI review suggestion with an admin POST and no body", async () => {
		await generateAIReview(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/ai-review");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.body).toBeUndefined();
	});

	it("creates a preview link with an admin POST", async () => {
		await createPostPreviewLink(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/preview-link");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("lists and revokes preview links with admin GET/DELETE", async () => {
		await listPostPreviewLinks(42);
		await revokePostPreviewLink(42, 7);
		await revokeAllPostPreviewLinks(42);

		expect(commandCalls[0].path).toBe("/api/admin/posts/42/preview-links");
		expect(commandCalls[0].options.method).toBe("GET");
		expect(commandCalls[1].path).toBe("/api/admin/posts/42/preview-links/7");
		expect(commandCalls[1].options.method).toBe("DELETE");
		expect(commandCalls[2].path).toBe("/api/admin/posts/42/preview-links");
		expect(commandCalls[2].options.method).toBe("DELETE");
		for (const call of commandCalls) {
			expect(call.options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		}
	});

	it("fetches the per-post views trend with an admin GET", async () => {
		await getAdminPostViewsTrend(42);

		expect(commandCalls[0].path).toBe("/api/admin/stats/views/posts/42?days=30");
		expect(commandCalls[0].options.method ?? "GET").toBe("GET");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});
});
