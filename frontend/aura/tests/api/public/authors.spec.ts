import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";
import { computed, ref } from "vue";

import { useAuthorPosts } from "~~/api/public/authors.ts";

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
			return { data: ref(null), error: ref(null) };
		}),
	);
	vi.stubGlobal("$fetch", ((_path: string, _options: Record<string, unknown> = {}) =>
		Promise.resolve({})) as Mock);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("public author queries", () => {
	it("rebuilds the author archive URL when the author id or filters change", () => {
		const authorId = ref<number | null>(7);
		const page = ref(1);
		const language = ref<"zh" | "en" | undefined>("en");
		const filters = computed(() => ({
			page: page.value > 1 ? page.value : undefined,
			language: language.value,
		}));
		useAuthorPosts(() => authorId.value, filters);

		const path = queryCalls[0].path as () => string | null;
		expect(typeof path).toBe("function");
		expect(path()).toBe("/api/authors/7/posts?language=en");

		page.value = 2;
		expect(path()).toBe("/api/authors/7/posts?page=2&language=en");

		authorId.value = 9;
		expect(path()).toBe("/api/authors/9/posts?page=2&language=en");

		authorId.value = null;
		expect(path()).toBeNull();
	});
});
