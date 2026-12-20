import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import { getAdminExportCsv } from "~~/api/admin/export";

let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve("id,title\r\n");
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin CSV export", () => {
	it("downloads posts CSV with status/date filters and admin headers", async () => {
		const csv = await getAdminExportCsv("posts", {
			status: "draft",
			dateFrom: "2026-01-01",
			dateTo: "2026-02-01",
		});

		expect(csv).toBe("id,title\r\n");
		expect(commandCalls[0].path).toBe(
			"/api/export/posts.csv?status=draft&date_from=2026-01-01&date_to=2026-02-01",
		);
		expect(commandCalls[0].options.headers).toEqual({
			Accept: "text/csv",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("downloads comments CSV with the approval filter", async () => {
		await getAdminExportCsv("comments", { isApproved: false });

		expect(commandCalls[0].path).toBe("/api/export/comments.csv?is_approved=false");
		expect(commandCalls[0].options.headers).toEqual({
			Accept: "text/csv",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("downloads newsletter CSV with the confirmation filter", async () => {
		await getAdminExportCsv("newsletter", {
			status: "confirmed",
			dateFrom: "2026-01-01",
			dateTo: "2026-01-31",
		});

		expect(commandCalls[0].path).toBe(
			"/api/export/newsletter.csv?status=confirmed&date_from=2026-01-01&date_to=2026-01-31",
		);
		expect(commandCalls[0].options.headers).toEqual({
			Accept: "text/csv",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("omits filters not applicable to the chosen export", async () => {
		await getAdminExportCsv("posts", { isApproved: true });
		await getAdminExportCsv("comments", { status: "draft" });

		expect(commandCalls[0].path).toBe("/api/export/posts.csv");
		expect(commandCalls[1].path).toBe("/api/export/comments.csv");
	});
});
