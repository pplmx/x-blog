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
let mockFetch: Mock;
let mockSendStream: Mock;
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
	mockFetch = vi.fn((url: string, options: Record<string, unknown> = {}) => {
		fetchCalls.push({ url, options });
		return Promise.resolve(
			new Response("<rss/>", {
				status: 200,
				headers: { etag: '"feed-etag"', "content-type": "application/rss+xml" },
			}),
		);
	}) as Mock;
	mockSendStream = vi.fn();
	vi.stubGlobal("fetch", mockFetch);
	vi.stubGlobal("sendStream", mockSendStream);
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
	it("forwards the RSS path, Accept header, and streams the body", async () => {
		const event = makeEvent("12");
		const handler = await loadRoute("xml");
		const result = await handler(event as never);

		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/lists/12/feed.xml`);
		expect(fetchCalls[0].options.headers).toMatchObject({
			accept: "application/rss+xml",
			"accept-encoding": "identity",
		});
		expect(event.status).toBe(200);
		expect(event.responseHeaders.etag).toBe('"feed-etag"');
		expect(result).toBeUndefined();
		expect(mockSendStream).toHaveBeenCalledWith(event, expect.anything());
	});

	it("forwards the JSON feed path with JSON Feed Accept", async () => {
		const event = makeEvent("12");
		const handler = await loadRoute("json");
		await handler(event as never);

		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/lists/12/feed.json`);
		expect(fetchCalls[0].options.headers).toMatchObject({
			accept: "application/feed+json",
			"accept-encoding": "identity",
		});
		expect(mockSendStream).toHaveBeenCalledWith(event, expect.anything());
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
