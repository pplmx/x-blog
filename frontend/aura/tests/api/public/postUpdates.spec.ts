import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { usePostUpdates } from "~~/api/public/postUpdates.ts";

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

describe("public post update history", () => {
	it("builds a reactive updates path and encodes the slug", () => {
		let slug: string | null = "hello world";
		usePostUpdates(() => slug);

		const path = queryCalls[0].path as () => string | null;
		expect(queryCalls[0].options.baseURL).toBe("https://api.example.test");
		expect(path()).toBe("/api/posts/hello%20world/updates");
		slug = "a/b";
		expect(path()).toBe("/api/posts/a%2Fb/updates");
		slug = null;
		expect(path()).toBeNull();
	});

	it("skips the request when given an empty static slug", () => {
		usePostUpdates("");
		const path = queryCalls[0].path as () => string | null;
		expect(path()).toBeNull();
	});
});
