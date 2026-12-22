import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
	setNewsletterDigestLanguage,
	subscribeNewsletter,
	useNewsletterArchive,
} from "~~/api/public/newsletter";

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
	vi.stubGlobal("$fetch", (path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({});
	});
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

describe("public newsletter commands", () => {
	it("includes digest_language only when supplied at subscribe time", async () => {
		await subscribeNewsletter("reader@example.com", true, "en");
		expect(commandCalls[0].path).toBe("/api/newsletter/subscribe");
		expect(commandCalls[0].options.body).toEqual({
			email: "reader@example.com",
			digest_weekly: true,
			digest_language: "en",
		});

		await subscribeNewsletter("reader@example.com", false);
		expect(commandCalls[1].options.body).toEqual({
			email: "reader@example.com",
			digest_weekly: false,
		});
	});

	it("sets digest language with the subscriber token", async () => {
		await setNewsletterDigestLanguage("tok", null);
		expect(commandCalls[0].path).toBe("/api/newsletter/digest-language");
		expect(commandCalls[0].options.body).toEqual({ token: "tok", language: null });
	});
});
