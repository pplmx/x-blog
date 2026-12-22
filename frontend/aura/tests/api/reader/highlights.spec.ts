import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	createReaderHighlight,
	deleteReaderHighlight,
	getReaderHighlights,
	setReaderHighlightPublic,
	updateReaderHighlightNote,
	useReaderHighlights,
} from "~~/api/reader/highlights.ts";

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
		return Promise.resolve({});
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "reader_token" ? "reader-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("reader highlights queries", () => {
	it("lists the reader's highlights reactively with the reader auth header", () => {
		useReaderHighlights();

		expect(queryCalls[0].path).toBe("/api/reader/me/highlights");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
		expect(queryCalls[0].options.server).toBe(false);
	});

	it("fetches the highlights imperatively with paging + auth header", async () => {
		await getReaderHighlights(2, 20);

		expect(commandCalls[0].path).toBe("/api/reader/me/highlights");
		expect(commandCalls[0].options.query).toEqual({ page: 2, limit: 20 });
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("narrows the fetch to a single post when postId is given", async () => {
		await getReaderHighlights(1, 50, 7);

		expect(commandCalls[0].options.query).toEqual({ page: 1, limit: 50, post_id: 7 });
	});
});

describe("reader highlights commands", () => {
	it("creates a highlight with a POST body + reader headers", async () => {
		await createReaderHighlight(7, "the key passage", "a note");

		expect(commandCalls[0].path).toBe("/api/reader/me/highlights");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({
			post_id: 7,
			text: "the key passage",
			note: "a note",
		});
		expect(commandCalls[0].options.headers).toMatchObject({ Authorization: "Bearer reader-jwt" });
	});

	it("creates a highlight without a note (note omitted)", async () => {
		await createReaderHighlight(7, "the key passage");

		expect(commandCalls[0].options.body).toEqual({ post_id: 7, text: "the key passage" });
	});

	it("updates a highlight's note with a PATCH", async () => {
		await updateReaderHighlightNote(3, "refined note");

		expect(commandCalls[0].path).toBe("/api/reader/me/highlights/3");
		expect(commandCalls[0].options.method).toBe("PATCH");
		expect(commandCalls[0].options.body).toEqual({ note: "refined note" });
	});

	it("toggles a highlight's public switch with a PATCH", async () => {
		await setReaderHighlightPublic(3, true);

		expect(commandCalls[0].path).toBe("/api/reader/me/highlights/3");
		expect(commandCalls[0].options.method).toBe("PATCH");
		expect(commandCalls[0].options.body).toEqual({ is_public: true });
		expect(commandCalls[0].options.headers).toMatchObject({ Authorization: "Bearer reader-jwt" });
	});

	it("deletes a highlight with a DELETE", async () => {
		await deleteReaderHighlight(3);

		expect(commandCalls[0].path).toBe("/api/reader/me/highlights/3");
		expect(commandCalls[0].options.method).toBe("DELETE");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});
});
