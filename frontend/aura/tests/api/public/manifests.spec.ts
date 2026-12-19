import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { useLatestPostManifest } from "~~/api/public/manifests.ts";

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

describe("public latest post manifest", () => {
	it("builds a reactive latest-manifest path and encodes the slug", () => {
		let slug: string | null = "hello world";
		useLatestPostManifest(() => slug);

		const path = queryCalls[0].path as () => string | null;
		expect(queryCalls[0].options.baseURL).toBe("https://api.example.test");
		expect(path()).toBe("/api/posts/hello%20world/manifests/latest");
		slug = "a/b";
		expect(path()).toBe("/api/posts/a%2Fb/manifests/latest");
		slug = null;
		expect(path()).toBeNull();
	});

	it("skips the request when given an empty static slug", () => {
		useLatestPostManifest("");
		const path = queryCalls[0].path as () => string | null;
		expect(path()).toBeNull();
	});
});
