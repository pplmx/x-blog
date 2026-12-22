import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	createReaderSavedSearch,
	deleteReaderSavedSearch,
	getReaderSavedSearches,
	setReaderSavedSearchNotify,
} from "~~/api/reader/savedSearches.ts";

let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({ items: [], total: 0 });
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "reader_token" ? "reader-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("reader saved searches API", () => {
	it("lists saved searches with reader auth", async () => {
		await getReaderSavedSearches();
		expect(commandCalls[0]).toEqual({
			path: "/api/reader/me/saved-searches",
			options: {
				baseURL: "https://api.example.test",
				headers: { Authorization: "Bearer reader-jwt" },
			},
		});
	});

	it("creates a saved search with JSON body and auth", async () => {
		const payload = {
			name: "Quantum",
			q: "quantum",
			category: null,
			tag: null,
			series: null,
			author_id: null,
			language: "en" as const,
			sort: "newest" as const,
			date_from: null,
			date_to: null,
			notify: true,
		};
		await createReaderSavedSearch(payload);
		expect(commandCalls[0]).toEqual({
			path: "/api/reader/me/saved-searches",
			options: {
				baseURL: "https://api.example.test",
				method: "POST",
				headers: {
					Authorization: "Bearer reader-jwt",
					"Content-Type": "application/json",
				},
				body: payload,
			},
		});
	});

	it("toggles notify with PATCH", async () => {
		await setReaderSavedSearchNotify(4, false);
		expect(commandCalls[0]).toEqual({
			path: "/api/reader/me/saved-searches/4",
			options: {
				baseURL: "https://api.example.test",
				method: "PATCH",
				headers: {
					Authorization: "Bearer reader-jwt",
					"Content-Type": "application/json",
				},
				body: { notify: false },
			},
		});
	});

	it("deletes a saved search with DELETE", async () => {
		await deleteReaderSavedSearch(4);
		expect(commandCalls[0]).toEqual({
			path: "/api/reader/me/saved-searches/4",
			options: {
				baseURL: "https://api.example.test",
				method: "DELETE",
				headers: { Authorization: "Bearer reader-jwt" },
			},
		});
	});
});
