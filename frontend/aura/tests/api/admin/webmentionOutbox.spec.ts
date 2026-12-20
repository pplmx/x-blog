import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	deleteAdminWebmention,
	getAdminWebmentionCandidates,
	getAdminWebmentionOutbox,
	resendAdminWebmentions,
	retryFailedAdminWebmentions,
	sendAdminWebmention,
	sendAdminWebmentionDeleteNotices,
} from "~~/api/admin/webmentionOutbox";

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
			return { id: 1, status: "sent" };
		}) as Mock,
	);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("Webmention outbox API client", () => {
	it("queries history with status/page/limit and auth headers", async () => {
		await getAdminWebmentionOutbox({ status: "failed", page: 2, limit: 20 });
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox?status=failed&page=2&limit=20");
		expect(fetchCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("omits the status filter for all", async () => {
		await getAdminWebmentionOutbox({ status: "all" });
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox?page=1&limit=20");
	});

	it("passes the post_id filter when provided", async () => {
		await getAdminWebmentionOutbox({ post_id: 5 });
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox?post_id=5&page=1&limit=20");
	});

	it("posts an explicit send with trimmed target URL", async () => {
		await sendAdminWebmention(7, "  https://target.example/article  ");
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { "Content-Type": "application/json", Authorization: "Bearer admin-jwt" },
			body: { post_id: 7, target_url: "https://target.example/article" },
		});
	});

	it("loads external link candidates for a post", async () => {
		await getAdminWebmentionCandidates(7);
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox/posts/7/candidates");
		expect(fetchCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("deletes one local outbox record", async () => {
		await deleteAdminWebmention(9);
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox/9");
		expect(fetchCalls[0].options).toMatchObject({
			method: "DELETE",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("posts deletion notices for an unpublished post", async () => {
		await sendAdminWebmentionDeleteNotices(7);
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox/posts/7/delete-notices");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("posts a resend for every previously sent target", async () => {
		await resendAdminWebmentions(7);
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox/posts/7/resend");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});

	it("posts a bulk retry for every failed target", async () => {
		await retryFailedAdminWebmentions(7);
		expect(fetchCalls[0].url).toBe("/api/admin/webmention-outbox/posts/7/retry-failed");
		expect(fetchCalls[0].options).toMatchObject({
			method: "POST",
			headers: { Authorization: "Bearer admin-jwt" },
		});
	});
});
