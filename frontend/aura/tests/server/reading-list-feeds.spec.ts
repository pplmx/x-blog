import { beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

vi.stubGlobal(
	"defineEventHandler",
	(fn: (event: never) => unknown) => fn as (event: never) => unknown,
);

interface FetchCall {
	url: string;
	options: Record<string, unknown>;
}

let fetchCalls: FetchCall[];
let mockFetchRaw: Mock;
const apiUrl = "http://localhost:18888";

function makeEvent(folderId: string) {
	return {
		params: { folderId },
		headers: {},
		query: {},
		status: undefined as number | undefined,
		responseHeaders: {} as Record<string, string>,
	};
}

beforeEach(() => {
	fetchCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({ public: { apiUrl } }));
	vi.stubGlobal(
		"getRouterParam",
		(event: { params?: Record<string, string> }, name: string) => event.params?.[name] ?? "",
	);
	vi.stubGlobal(
		"getRequestHeader",
		(event: { headers?: Record<string, string> }, name: string) => event.headers?.[name] ?? null,
	);
	vi.stubGlobal("getQuery", (event: { query?: Record<string, string> }) => event.query ?? {});
	vi.stubGlobal("setResponseStatus", (event: { status?: number }, status: number) => {
		event.status = status;
	});
	vi.stubGlobal(
		"setResponseHeader",
		(event: { responseHeaders: Record<string, string> }, key: string, value: string) => {
			event.responseHeaders[key.toLowerCase()] = value;
		},
	);
	mockFetchRaw = vi.fn((url: string, options: Record<string, unknown> = {}) => {
		fetchCalls.push({ url, options });
		return Promise.resolve({
			status: 200,
			headers: new Headers({ etag: '"feed-etag"', "content-type": "application/rss+xml" }),
			_data: "<rss/>",
		});
	}) as Mock;
	vi.stubGlobal("$fetch", Object.assign(vi.fn(), { raw: mockFetchRaw }));
	vi.stubGlobal("createError", (opts: Record<string, unknown>) => {
		const err = new Error(opts.statusMessage as string);
		Object.assign(err, opts);
		return err;
	});
});

async function loadRoute(kind: "xml" | "json") {
	const mod =
		kind === "xml"
			? await import("~/../server/routes/rss/lists/[folderId]/feed.xml")
			: await import("~/../server/routes/rss/lists/[folderId]/feed.json");
	return mod.default as (event: never) => Promise<unknown>;
}

describe("public reading list feed proxy routes", () => {
	it("forwards the RSS path and Accept header", async () => {
		const event = makeEvent("12");
		const handler = await loadRoute("xml");
		const result = await handler(event as never);

		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/lists/12/feed.xml`);
		expect(fetchCalls[0].options.headers).toMatchObject({ accept: "application/rss+xml" });
		expect(event.status).toBe(200);
		expect(result).toBe("<rss/>");
	});

	it("forwards the JSON feed path with JSON Feed Accept", async () => {
		const event = makeEvent("12");
		const handler = await loadRoute("json");
		await handler(event as never);

		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/lists/12/feed.json`);
		expect(fetchCalls[0].options.headers).toMatchObject({ accept: "application/feed+json" });
	});

	it("rejects non-numeric folder ids before touching the backend", async () => {
		for (const folderId of ["", "abc", "12/../x", "12.5"]) {
			const event = makeEvent(folderId);
			for (const kind of ["xml", "json"] as const) {
				const handler = await loadRoute(kind);
				await expect(async () => handler(event as never)).rejects.toMatchObject({
					statusCode: 404,
				});
			}
		}
		expect(fetchCalls).toHaveLength(0);
	});
});
