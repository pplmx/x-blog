import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { useSiteInfo } from "~~/api/site.ts";

let queryCalls: Array<{ path: unknown; options: Record<string, unknown> }>;

beforeEach(() => {
	queryCalls = [];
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
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("site queries", () => {
	it("requests public site metadata from /api/site", () => {
		useSiteInfo();
		expect(queryCalls[0]?.path).toBe("/api/site");
	});
});
