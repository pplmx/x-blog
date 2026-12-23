import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	createAdminPage,
	createAdminPagePreviewLink,
	diffAdminPageRevision,
	fetchAdminPageMarkdown,
	fetchAdminPageRevisions,
	importAdminPage,
	listAdminPagePreviewLinks,
	previewAdminPageImport,
	restoreAdminPageRevision,
	revokeAdminPagePreviewLink,
	revokeAllAdminPagePreviewLinks,
	updateAdminPage,
} from "~~/api/admin/pages";

let fetchCalls: Array<{ url: string; options: Record<string, unknown> }>;

beforeEach(() => {
	fetchCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal(
		"$fetch",
		vi.fn(async (url: string, options: Record<string, unknown> = {}) => {
			fetchCalls.push({ url, options });
			return '---\nkind: "page"\n---\nBody';
		}) as Mock,
	);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin pages API client", () => {
	it("downloads page Markdown with admin auth and text response type", async () => {
		const markdown = await fetchAdminPageMarkdown(5);
		expect(markdown).toBe('---\nkind: "page"\n---\nBody');
		expect(fetchCalls[0].url).toBe("/api/admin/pages/5/export");
		expect(fetchCalls[0].options).toMatchObject({
			headers: { Authorization: "Bearer admin-jwt" },
			responseType: "text",
		});
	});

	it("sends JSON content type when creating and updating a page", async () => {
		const input = {
			title: "New page",
			slug: "new-page",
			language: "en" as const,
			content: "Body",
			published: false,
		};
		await createAdminPage(input);
		expect(fetchCalls[0].url).toBe("/api/admin/pages");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { "Content-Type": "application/json", Authorization: "Bearer admin-jwt" },
			body: JSON.stringify(input),
		});

		await updateAdminPage(5, { title: "Updated" });
		expect(fetchCalls[1].url).toBe("/api/admin/pages/5");
		expect(fetchCalls[1].options).toMatchObject({
			method: "PATCH",
			headers: { "Content-Type": "application/json", Authorization: "Bearer admin-jwt" },
			body: JSON.stringify({ title: "Updated" }),
		});
	});

	it("previews a page Markdown import as multipart form data", async () => {
		const file = new File(['---\nkind: "page"\n---\nBody'], "page.md", {
			type: "text/markdown",
		});
		await previewAdminPageImport(file);
		expect(fetchCalls[0].url).toBe("/api/admin/pages/import/preview");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
		const form = fetchCalls[0].options.body as FormData;
		expect(form).toBeInstanceOf(FormData);
		expect((form.get("file") as File).name).toBe("page.md");
	});

	it("loads page revision history and diffs a revision", async () => {
		await fetchAdminPageRevisions(5);
		expect(fetchCalls[0].url).toBe("/api/admin/pages/5/revisions");
		expect(fetchCalls[0].options).toMatchObject({
			headers: { Authorization: "Bearer admin-jwt" },
		});

		await diffAdminPageRevision(5, 9, 4);
		expect(fetchCalls[1].url).toBe("/api/admin/pages/5/revisions/9/diff");
		expect(fetchCalls[1].options).toMatchObject({
			query: { against_revision_id: 4 },
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("manages page preview links", async () => {
		await createAdminPagePreviewLink(5);
		expect(fetchCalls[0].url).toBe("/api/admin/pages/5/preview-link");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});

		await listAdminPagePreviewLinks(5);
		expect(fetchCalls[1].url).toBe("/api/admin/pages/5/preview-links");
		expect(fetchCalls[1].options).toMatchObject({
			headers: { Authorization: "Bearer admin-jwt" },
		});

		await revokeAdminPagePreviewLink(5, 9);
		expect(fetchCalls[2].url).toBe("/api/admin/pages/5/preview-links/9");
		expect(fetchCalls[2].options).toMatchObject({
			method: "DELETE",
			headers: { Authorization: "Bearer admin-jwt" },
		});

		await revokeAllAdminPagePreviewLinks(5);
		expect(fetchCalls[3].url).toBe("/api/admin/pages/5/preview-links");
		expect(fetchCalls[3].options).toMatchObject({
			method: "DELETE",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("restores a page revision with a POST", async () => {
		await restoreAdminPageRevision(5, 9);
		expect(fetchCalls[0].url).toBe("/api/admin/pages/5/revisions/9/restore");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("imports a page Markdown file as multipart form data", async () => {
		const file = new File(['---\nkind: "page"\n---\nBody'], "page.md", {
			type: "text/markdown",
		});
		await importAdminPage(file);
		expect(fetchCalls[0].url).toBe("/api/admin/pages/import");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
		const form = fetchCalls[0].options.body as FormData;
		expect(form).toBeInstanceOf(FormData);
		expect((form.get("file") as File).name).toBe("page.md");
	});
});
