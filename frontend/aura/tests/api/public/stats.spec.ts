import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import { getBlogStats, useBlogStats } from "~~/api/public/stats.ts";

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
	vi.stubGlobal("$fetch", (async (path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return {};
	}) as Mock);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("public stats", () => {
	it("preserves the blog stats endpoint", () => {
		useBlogStats();

		expect(queryCalls[0]).toEqual({
			path: "/api/stats",
			options: { baseURL: "https://api.example.test", onResponseError: expect.any(Function) },
		});
	});

	it("fetches blog stats imperatively through the command transport", async () => {
		await getBlogStats();

		expect(commandCalls[0].path).toBe("/api/stats");
		expect(commandCalls[0].options).toEqual({ baseURL: "https://api.example.test" });
	});
});
