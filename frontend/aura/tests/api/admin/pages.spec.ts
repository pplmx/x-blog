import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	fetchAdminPageMarkdown,
	importAdminPage,
	previewAdminPageImport,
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
