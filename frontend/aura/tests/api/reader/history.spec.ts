import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	clearReaderHistory,
	getReaderHistory,
	getReaderHistoryStats,
	getReaderInProgress,
	getReaderMonthReview,
	getReaderReadingPosition,
	getReaderYearReview,
	importReaderHistory,
	recordReaderHistory,
	useReaderRecommendations,
	useReaderSeriesProgress,
} from "~~/api/reader/history.ts";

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

describe("reader history queries", () => {
	it("fetches recommendations reactively with the reader headers", () => {
		useReaderRecommendations(4);

		expect(queryCalls[0].path).toBe("/api/reader/me/recommendations");
		expect(queryCalls[0].options.query).toEqual({ limit: 4 });
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
		expect(queryCalls[0].options.server).toBe(false);
	});

	it("fetches per-series progress reactively", () => {
		useReaderSeriesProgress("tutorial");

		expect(queryCalls[0].path).toBe("/api/reader/me/series/tutorial/progress");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});
});

describe("reader history commands", () => {
	it("fetches the history list imperatively with reader headers and search", async () => {
		await getReaderHistory(2, 10, "  nuxt  ");

		expect(commandCalls[0].path).toBe("/api/reader/me/history");
		expect(commandCalls[0].options).toEqual({
			baseURL: "https://api.example.test",
			query: { page: 2, limit: 10, q: "nuxt" },
			headers: { Authorization: "Bearer reader-jwt" },
		});
	});

	it("omits the search query when blank", async () => {
		await getReaderHistory(1, 50);

		expect(commandCalls[0].options.query).toEqual({ page: 1, limit: 50, q: undefined });
	});

	it("records a view with an optional scroll position in the body", async () => {
		await recordReaderHistory(7);
		await recordReaderHistory(7, 320);

		expect(commandCalls[0].path).toBe("/api/reader/me/history/7");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toBeUndefined();
		expect(commandCalls[1].options.body).toEqual({ scroll_position: 320 });
	});

	it("reads the reader reading position imperatively", async () => {
		await getReaderReadingPosition(7);

		expect(commandCalls[0].path).toBe("/api/reader/me/history/7");
		expect(commandCalls[0].options.method).toBeUndefined();
	});

	it("fetches history stats imperatively", async () => {
		await getReaderHistoryStats();

		expect(commandCalls[0].path).toBe("/api/reader/me/history/stats");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("fetches a year review with optional year and timezone", async () => {
		await getReaderYearReview(2025, "  Asia/Shanghai ");

		expect(commandCalls[0].path).toBe("/api/reader/me/year-review");
		expect(commandCalls[0].options).toEqual({
			baseURL: "https://api.example.test",
			query: { year: 2025, tz: "Asia/Shanghai" },
			headers: { Authorization: "Bearer reader-jwt" },
		});
	});

	it("omits year and timezone when not supplied for year review", async () => {
		await getReaderYearReview();

		expect(commandCalls[0].options.query).toEqual({ year: undefined, tz: undefined });
	});

	it("fetches a month review with optional year, month and timezone", async () => {
		await getReaderMonthReview(2025, 2, "  Asia/Shanghai ");

		expect(commandCalls[0].path).toBe("/api/reader/me/month-review");
		expect(commandCalls[0].options).toEqual({
			baseURL: "https://api.example.test",
			query: { year: 2025, month: 2, tz: "Asia/Shanghai" },
			headers: { Authorization: "Bearer reader-jwt" },
		});
	});

	it("omits month review filters when not supplied", async () => {
		await getReaderMonthReview();

		expect(commandCalls[0].options.query).toEqual({
			year: undefined,
			month: undefined,
			tz: undefined,
		});
	});

	it("fetches the in-progress continue-reading trail with a bounded limit", async () => {
		await getReaderInProgress(6);

		expect(commandCalls[0].path).toBe("/api/reader/me/history/in-progress");
		expect(commandCalls[0].options.query).toEqual({ limit: 6 });
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("clears history with DELETE", async () => {
		await clearReaderHistory();

		expect(commandCalls[0].path).toBe("/api/reader/me/history");
		expect(commandCalls[0].options.method).toBe("DELETE");
	});

	it("imports the device trail with the reader token and body intact", async () => {
		await importReaderHistory([{ slug: "my-post", viewed_at: "2024-03-01T10:30:00" }]);

		expect(commandCalls[0].path).toBe("/api/reader/me/history/import");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
		expect(commandCalls[0].options.body).toEqual({
			items: [{ slug: "my-post", viewed_at: "2024-03-01T10:30:00" }],
		});
	});
});
