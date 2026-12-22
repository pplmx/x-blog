import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import type { Mock } from "vite-plus/test";

import { getPublicHighlight } from "~~/api/public/highlights.ts";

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

describe("public highlights", () => {
	it("fetches a shared highlight anonymously", async () => {
		await getPublicHighlight(7);

		expect(commandCalls[0].path).toBe("/api/highlights/7");
		expect(commandCalls[0].options.headers).toBeUndefined();
	});
});
