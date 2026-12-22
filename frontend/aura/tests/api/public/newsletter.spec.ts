import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import { useNewsletterArchive } from "~~/api/public/newsletter";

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

describe("public newsletter archive query", () => {
	it("builds the archive URL from reactive page and language", () => {
		let page = 1;
		let language: string | undefined = "en";
		useNewsletterArchive(
			() => page,
			() => language,
		);
		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/newsletter/archive?page=1&limit=10&language=en");

		page = 2;
		language = undefined;
		expect(path()).toBe("/api/newsletter/archive?page=2&limit=10");
	});
});
