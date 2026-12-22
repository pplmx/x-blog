import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	followReader,
	followReaderCategory,
	followReaderSeries,
	followReaderTag,
	getReaderCategoryFollows,
	getReaderFollows,
	getReaderFollowsFeed,
	getReaderSeriesFollows,
	getReaderTagFollows,
	markReaderFollowsFeedSeen,
	setCategoryFollowNotify,
	setSeriesFollowNotify,
	setTagFollowNotify,
	unfollowReader,
	unfollowReaderCategory,
	unfollowReaderSeries,
	unfollowReaderTag,
	useReaderCategoryFollows,
	useReaderFollowsFeed,
	useReaderSeriesFollows,
	useReaderTagFollows,
} from "~~/api/reader/follows.ts";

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

describe("reader follow queries", () => {
	it("fetches the follows feed reactively", () => {
		useReaderFollowsFeed(9);

		expect(queryCalls[0].path).toBe("/api/reader/me/follows-feed");
		expect(queryCalls[0].options.query).toEqual({ limit: 9 });
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
		expect(queryCalls[0].options.server).toBe(false);
	});

	it("passes the content language to the follows feed", () => {
		useReaderFollowsFeed(9, "en");

		expect(queryCalls[0].options.query).toEqual({ limit: 9, language: "en" });
	});

	it("fetches series follows reactively", () => {
		useReaderSeriesFollows();

		expect(queryCalls[0].path).toBe("/api/reader/me/series-follows");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("fetches category follows reactively", () => {
		useReaderCategoryFollows();

		expect(queryCalls[0].path).toBe("/api/reader/me/category-follows");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});
});

describe("reader follow commands", () => {
	it("follows a series with PUT", async () => {
		await followReaderSeries(5);

		expect(commandCalls[0].path).toBe("/api/reader/me/series/5/follow");
		expect(commandCalls[0].options.method).toBe("PUT");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("toggles series notify with PATCH + body", async () => {
		await setSeriesFollowNotify(5, false);

		expect(commandCalls[0].path).toBe("/api/reader/me/series/5/follow");
		expect(commandCalls[0].options.method).toBe("PATCH");
		expect(commandCalls[0].options.body).toEqual({ notify: false });
	});

	it("unfollows a series with DELETE", async () => {
		await unfollowReaderSeries(5);

		expect(commandCalls[0].path).toBe("/api/reader/me/series/5/follow");
		expect(commandCalls[0].options.method).toBe("DELETE");
	});

	it("follows a category with PUT", async () => {
		await followReaderCategory(8);

		expect(commandCalls[0].path).toBe("/api/reader/me/categories/8/follow");
		expect(commandCalls[0].options.method).toBe("PUT");
	});

	it("toggles category notify with PATCH + body", async () => {
		await setCategoryFollowNotify(8, true);

		expect(commandCalls[0].path).toBe("/api/reader/me/categories/8/follow");
		expect(commandCalls[0].options.method).toBe("PATCH");
		expect(commandCalls[0].options.body).toEqual({ notify: true });
	});

	it("unfollows a category with DELETE", async () => {
		await unfollowReaderCategory(8);

		expect(commandCalls[0].path).toBe("/api/reader/me/categories/8/follow");
		expect(commandCalls[0].options.method).toBe("DELETE");
	});
});

describe("reader tag follow API ", () => {
	it("fetches tag follows reactively", () => {
		useReaderTagFollows();

		expect(queryCalls[0].path).toBe("/api/reader/me/tag-follows");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("follows a tag with PUT", async () => {
		await followReaderTag(3);

		expect(commandCalls[0].path).toBe("/api/reader/me/tags/3/follow");
		expect(commandCalls[0].options.method).toBe("PUT");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("toggles tag notify with PATCH + body", async () => {
		await setTagFollowNotify(3, false);

		expect(commandCalls[0].path).toBe("/api/reader/me/tags/3/follow");
		expect(commandCalls[0].options.method).toBe("PATCH");
		expect(commandCalls[0].options.body).toEqual({ notify: false });
	});

	it("unfollows a tag with DELETE", async () => {
		await unfollowReaderTag(3);

		expect(commandCalls[0].path).toBe("/api/reader/me/tags/3/follow");
		expect(commandCalls[0].options.method).toBe("DELETE");
	});
});

describe("reader follow GET commands ($fetch seam for onMounted pattern)", () => {
	it("fetches the follows feed with page and language", async () => {
		await getReaderFollowsFeed(12, 2, "zh");

		expect(commandCalls[0].path).toBe("/api/reader/me/follows-feed");
		expect(commandCalls[0].options.query).toEqual({ limit: 12, page: 2, language: "zh" });
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("marks the follows feed seen", async () => {
		await markReaderFollowsFeedSeen();

		expect(commandCalls[0].path).toBe("/api/reader/me/follows-feed/seen");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("fetches series follows imperatively", async () => {
		await getReaderSeriesFollows();

		expect(commandCalls[0].path).toBe("/api/reader/me/series-follows");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("fetches category follows imperatively", async () => {
		await getReaderCategoryFollows();

		expect(commandCalls[0].path).toBe("/api/reader/me/category-follows");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("fetches tag follows imperatively", async () => {
		await getReaderTagFollows();

		expect(commandCalls[0].path).toBe("/api/reader/me/tag-follows");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});
});

describe("reader-to-reader follow API ", () => {
	it("fetches the followed readers imperatively", async () => {
		await getReaderFollows();

		expect(commandCalls[0].path).toBe("/api/reader/me/follows/readers");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("follows a reader with PUT", async () => {
		await followReader(12);

		expect(commandCalls[0].path).toBe("/api/reader/me/follows/readers/12");
		expect(commandCalls[0].options.method).toBe("PUT");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});

	it("unfollows a reader with DELETE", async () => {
		await unfollowReader(12);

		expect(commandCalls[0].path).toBe("/api/reader/me/follows/readers/12");
		expect(commandCalls[0].options.method).toBe("DELETE");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer reader-jwt" });
	});
});
