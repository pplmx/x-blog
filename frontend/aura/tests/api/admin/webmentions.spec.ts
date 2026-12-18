import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import { getAdminWebmentions, moderateAdminWebmention } from "~~/api/admin/webmentions";
import { usePostWebmentions } from "~~/api/public/webmentions";

let fetchCalls: Array<{ url: string; options: Record<string, unknown> }>;
let queryCalls: Array<{ path: unknown; options: Record<string, unknown> }>;

beforeEach(() => {
	fetchCalls = [];
	queryCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal(
		"$fetch",
		vi.fn(async (url: string, options: Record<string, unknown> = {}) => {
			fetchCalls.push({ url, options });
			return { id: 1, status: "approved" };
		}) as Mock,
	);
	vi.stubGlobal(
		"useFetch",
		vi.fn((path: unknown, options: Record<string, unknown> = {}) => {
			queryCalls.push({ path, options });
			return { data: null, error: null };
		}) as Mock,
	);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("Webmention API clients", () => {
	it("builds the admin queue query with auth headers and status filter", async () => {
		await getAdminWebmentions({ status: "pending", page: 2, limit: 20 });
		expect(fetchCalls[0].url).toBe("/api/admin/webmentions?status=pending&page=2&limit=20");
		expect(fetchCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("omits the status filter for the all view", async () => {
		await getAdminWebmentions({ status: "all", page: 1, limit: 20 });
		expect(fetchCalls[0].url).toBe("/api/admin/webmentions?page=1&limit=20");
	});

	it("posts moderation action and trims/omits an empty reason", async () => {
		await moderateAdminWebmention(9, "reject", "  spam  ");
		expect(fetchCalls[0].url).toBe("/api/admin/webmentions/9/moderate");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { "Content-Type": "application/json", Authorization: "Bearer admin-jwt" },
			body: { action: "reject", reason: "spam" },
		});
		await moderateAdminWebmention(9, "approve", "   ");
		expect(fetchCalls[1].options.body).toEqual({ action: "approve", reason: null });
	});

	it("builds a reactive public mention path and skips null post ids", () => {
		let postId: number | null = null;
		usePostWebmentions(() => postId);
		const path = queryCalls[0].path as () => string | null;
		expect(path()).toBeNull();
		postId = 12;
		expect(path()).toBe("/api/webmentions/post/12");
		expect(queryCalls[0].options.query).toEqual({ limit: 20 });
	});
});
