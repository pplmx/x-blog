import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";
import { ref } from "vue";

import {
	batchDeleteAdminMediaFiles,
	deleteAdminMediaFile,
	getAdminMediaMetadata,
	updateAdminMediaMetadata,
	useAdminMedia,
} from "~~/api/admin/media";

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

describe("admin media query", () => {
	it("lists reactively with page, page_size, trimmed q, and admin headers", () => {
		const q = ref("  abc  ");
		useAdminMedia(ref(2), 60, q, { immediate: false });

		const path = queryCalls[0].path as { value: string };
		expect(path.value).toBe("/api/upload/files?page=2&page_size=60&q=abc");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(queryCalls[0].options.server).toBe(false);
		expect(queryCalls[0].options.immediate).toBe(false);

		q.value = "next";
		expect(path.value).toBe("/api/upload/files?page=2&page_size=60&q=next");
	});

	it("omits an empty search term", () => {
		useAdminMedia(1, 60, ref("   "));

		const path = queryCalls[0].path as { value: string };
		expect(path.value).toBe("/api/upload/files?page=1&page_size=60");
	});
});

describe("admin media commands", () => {
	it("deletes one upload using the canonical path derived from its URL", async () => {
		await deleteAdminMediaFile("/static/uploads/2026/07/11111111-2222-4444-8888-000000000001.png");

		expect(commandCalls[0].path).toBe(
			"/api/upload/files/2026/07/11111111-2222-4444-8888-000000000001.png",
		);
		expect(commandCalls[0].options.method).toBe("DELETE");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("rejects a malformed upload URL before calling the API", async () => {
		await expect(deleteAdminMediaFile("/static/uploads/2026/7/bad.png")).rejects.toThrow(
			"Invalid upload URL",
		);
		expect(commandCalls).toHaveLength(0);
	});

	it("batch-deletes uploads with a JSON body and admin headers", async () => {
		const urls = [
			"/static/uploads/2026/07/11111111-2222-4444-8888-000000000001.png",
			"/static/uploads/2026/07/11111111-2222-4444-8888-000000000002.png",
		];
		await batchDeleteAdminMediaFiles(urls);

		expect(commandCalls[0].path).toBe("/api/upload/files/batch-delete");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({ urls });
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("propagates a fail-closed 409 from batch delete instead of swallowing it", async () => {
		const conflict = Object.assign(new Error("conflict"), {
			status: 409,
			data: { error: { message: "Cannot delete images referenced by post(s): A" } },
		});
		vi.stubGlobal(
			"$fetch",
			vi.fn(() => Promise.reject(conflict)),
		);

		await expect(
			batchDeleteAdminMediaFiles([
				"/static/uploads/2026/07/11111111-2222-4444-8888-000000000001.png",
			]),
		).rejects.toBe(conflict);
	});

	it("reads media metadata with admin headers", async () => {
		await getAdminMediaMetadata("/static/uploads/2026/07/11111111-2222-4444-8888-000000000001.png");

		expect(commandCalls[0].path).toBe(
			"/api/upload/files/2026/07/11111111-2222-4444-8888-000000000001.png/metadata",
		);
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.method).toBeUndefined();
	});

	it("updates media metadata with a JSON PUT and admin headers", async () => {
		await updateAdminMediaMetadata(
			"/static/uploads/2026/07/11111111-2222-4444-8888-000000000001.png",
			{ alt_text: "Chart", caption: "Trend" },
		);

		expect(commandCalls[0].path).toBe(
			"/api/upload/files/2026/07/11111111-2222-4444-8888-000000000001.png/metadata",
		);
		expect(commandCalls[0].options.method).toBe("PUT");
		expect(commandCalls[0].options.body).toEqual({ alt_text: "Chart", caption: "Trend" });
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("rejects malformed URLs before reading or updating metadata", async () => {
		await expect(getAdminMediaMetadata("/static/uploads/2026/7/bad.png")).rejects.toThrow(
			"Invalid upload URL",
		);
		await expect(
			updateAdminMediaMetadata("/static/uploads/2026/7/bad.png", { alt_text: "x" }),
		).rejects.toThrow("Invalid upload URL");
		expect(commandCalls).toHaveLength(0);
	});
});
