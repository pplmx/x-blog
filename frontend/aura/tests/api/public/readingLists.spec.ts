import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import { getPublicReadingList, getReaderPublicLists } from "~~/api/public/readingLists.ts";

let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({});
	}) as Mock);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("public reading lists", () => {
	it("lists a reader's public reading lists anonymously", async () => {
		await getReaderPublicLists(5);

		expect(commandCalls[0]).toEqual({
			path: "/api/readers/5/lists",
			options: { baseURL: "https://api.example.test" },
		});
	});

	it("fetches a shared list with pagination and no auth headers", async () => {
		await getPublicReadingList(9, 2, 12);

		expect(commandCalls[0].path).toBe("/api/reading-lists/9");
		expect(commandCalls[0].options.query).toEqual({ page: 2, limit: 12 });
		expect(commandCalls[0].options.headers).toBeUndefined();
	});
});
