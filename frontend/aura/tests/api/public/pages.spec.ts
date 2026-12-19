import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import { usePages, usePreviewPage } from "~~/api/public/pages.ts";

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

describe("public pages", () => {
	it("preserves the unfiltered page list endpoint", () => {
		usePages();

		expect(queryCalls[0].path).toBe("/api/pages");
		expect(queryCalls[0].options.baseURL).toBe("https://api.example.test");
	});

	it("builds an encoded page preview path and disables a blank token", () => {
		const token = ref("abc/def");
		usePreviewPage(() => token.value);
		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/preview/pages/abc%2Fdef");
		const enabled = queryCalls[0].options.enabled as { value: boolean };
		expect(enabled.value).toBe(true);
		token.value = "   ";
		expect(enabled.value).toBe(false);
	});

	it("builds a reactive language-filtered URL when given a language", () => {
		let language: "zh" | "en" | undefined = "zh";
		usePages(() => language);

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/pages?language=zh");
		language = "en";
		expect(path()).toBe("/api/pages?language=en");
		language = undefined;
		expect(path()).toBe("/api/pages");
	});
});
