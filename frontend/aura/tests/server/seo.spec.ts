/**
 * Server route tests for SEO endpoints (robots.txt, sitemap.xml, RSS, Atom).
 *
 * robots.txt proxies /robots.txt with an ETag + Cache-Control and honors
 * If-None-Match -> 304. Sitemap/feeds/llms use the shared streaming
 * `proxyConditionalFeed` helper (server/utils/proxyFeed.ts), which preserves
 * the backend conditional-GET contract and pipes bodies without buffering.
 */
import { beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

// Stub Nuxt/h3 globals before any (runtime) route-module imports.
vi.stubGlobal(
	"defineEventHandler",
	(fn: (event: never) => unknown) => fn as (event: never) => unknown,
);

// Route modules are imported dynamically inside tests (as the original spec
// did): their evaluation references stubbed Nuxt globals, which are only set
// after beforeEach runs. The paths are string literals so vite pre-transforms
// them. `defineEventHandler` is the identity here, so `.default` is the handler.
async function loadRobotsHandler() {
	const mod = await import("~/../server/routes/robots.txt");
	return mod.default as (event: never) => unknown;
}

async function loadProxyHandler(
	route:
		| "sitemap.xml"
		| "rss/feed.xml"
		| "rss/atom.xml"
		| "rss/feed.json"
		| "rss/comments.json"
		| "rss/search.xml"
		| "rss/search.json",
) {
	switch (route) {
		case "sitemap.xml":
			return (await import("~/../server/routes/sitemap.xml")).default as (event: never) => unknown;
		case "rss/feed.xml":
			return (await import("~/../server/routes/rss/feed.xml")).default as (event: never) => unknown;
		case "rss/atom.xml":
			return (await import("~/../server/routes/rss/atom.xml")).default as (event: never) => unknown;
		case "rss/feed.json":
			return (await import("~/../server/routes/rss/feed.json")).default as (
				event: never,
			) => unknown;
		case "rss/comments.json":
			return (await import("~/../server/routes/rss/comments.json")).default as (
				event: never,
			) => unknown;
		case "rss/search.xml":
			return (await import("~/../server/routes/rss/search.xml")).default as (
				event: never,
			) => unknown;
		case "rss/search.json":
			return (await import("~/../server/routes/rss/search.json")).default as (
				event: never,
			) => unknown;
	}
}

interface FetchCall {
	url: string;
	options: Record<string, unknown>;
}

let fetchCalls: FetchCall[];
let mockFetch: Mock;
let mockSendStream: Mock;
const apiUrl = "http://localhost:18888";

function makeResponse(
	status = 200,
	headers: Record<string, string> = {},
	body: BodyInit | null = "<xml>backend-content</xml>",
) {
	return new Response(body, { status, headers });
}

/** A mock H3 event that records response status/headers set by the handler. */
function makeEvent(
	requestHeaders: Record<string, string> = {},
	query: Record<string, string> = {},
) {
	return {
		headers: { ...requestHeaders },
		query,
		status: undefined as number | undefined,
		responseHeaders: {} as Record<string, string>,
	};
}

beforeEach(() => {
	fetchCalls = [];

	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl },
	}));

	vi.stubGlobal(
		"getRequestHeader",
		(event: Record<string, unknown>, name: string) =>
			((event.headers as Record<string, string>)?.[name] as string | undefined) ?? null,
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
		return Promise.resolve(makeResponse());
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

async function callRoute(handler: (event: never) => unknown) {
	const event = makeEvent() as {
		headers: Record<string, string>;
		status?: number;
		responseHeaders: Record<string, string>;
		res?: { setHeader: ReturnType<typeof vi.fn> };
	};
	event.res = { setHeader: vi.fn() };
	let result: unknown;
	try {
		result = await handler(event);
	} catch (err) {
		result = err;
	}
	return { result, event };
}

describe("robots.txt route", () => {
	it("should fetch from backend /robots.txt", async () => {
		const handler = await loadRobotsHandler();
		await callRoute(handler);
		expect(fetchCalls).toHaveLength(1);
		expect(fetchCalls[0].url).toBe(`${apiUrl}/robots.txt`);
		expect(fetchCalls[0].options.headers).toMatchObject({
			accept: "text/plain",
			"accept-encoding": "identity",
		});
	});

	it("should set text/plain content-type, ETag, and Cache-Control", async () => {
		const handler = await loadRobotsHandler();
		const { event } = await callRoute(handler);
		expect(event.responseHeaders["content-type"]).toBe("text/plain; charset=utf-8");
		expect(event.responseHeaders["cache-control"]).toBe("public, max-age=3600");
		expect(event.responseHeaders.etag).toMatch(/^"[0-9a-f]{24}"$/);
	});

	it("should return backend response", async () => {
		const { result, event } = await callRoute(await loadRobotsHandler());
		expect(result).toBe("<xml>backend-content</xml>");
		expect(event.status).toBe(200);
	});

	it("should answer 304 when If-None-Match matches the generated ETag", async () => {
		const first = await callRoute(await loadRobotsHandler());
		const etag = first.event.responseHeaders.etag;
		const event = makeEvent({ "if-none-match": etag });
		const result = await (await loadRobotsHandler())(event as never);
		expect(result).toBeNull();
		expect(event.status).toBe(304);
		expect(event.responseHeaders.etag).toBe(etag);
	});

	it("should create error when backend fails", async () => {
		mockFetch.mockRejectedValueOnce(new Error("Connection failed"));
		const { result } = await callRoute(await loadRobotsHandler());
		expect(result).toBeInstanceOf(Error);
		expect(result).toHaveProperty("message", "Failed to fetch robots.txt");
	});

	it("should prefer NUXT_PROXY_TARGET over NUXT_API_URL (compose topology)", async () => {
		const prevProxy = process.env.NUXT_PROXY_TARGET;
		const prevApi = process.env.NUXT_API_URL;
		vi.resetModules();
		process.env.NUXT_PROXY_TARGET = "http://backend:18888";
		delete process.env.NUXT_API_URL;
		try {
			const freshHandler = await loadRobotsHandler();
			await callRoute(freshHandler);
			expect(fetchCalls).toHaveLength(1);
			expect(fetchCalls[0].url).toBe("http://backend:18888/robots.txt");
		} finally {
			if (prevProxy === undefined) delete process.env.NUXT_PROXY_TARGET;
			else process.env.NUXT_PROXY_TARGET = prevProxy;
			if (prevApi === undefined) delete process.env.NUXT_API_URL;
			else process.env.NUXT_API_URL = prevApi;
		}
	});
});

// sitemap.xml / rss/feed.xml / rss/atom.xml / rss/feed.json all delegate to
// proxyConditionalFeed with a different path + Accept header, so they share
// the same contract tests.
const PROXY_ROUTES = [
	{
		name: "sitemap.xml",
		route: "sitemap.xml" as const,
		path: "/sitemap.xml",
		accept: "application/xml",
	},
	{
		name: "rss/feed.xml",
		route: "rss/feed.xml" as const,
		path: "/rss/feed.xml",
		accept: "application/rss+xml",
	},
	{
		name: "rss/atom.xml",
		route: "rss/atom.xml" as const,
		path: "/rss/atom.xml",
		accept: "application/atom+xml",
	},
	{
		name: "rss/feed.json",
		route: "rss/feed.json" as const,
		path: "/rss/feed.json",
		accept: "application/feed+json",
	},
	{
		name: "rss/comments.json",
		route: "rss/comments.json" as const,
		path: "/rss/comments.json",
		accept: "application/feed+json",
	},
	{
		name: "rss/search.xml",
		route: "rss/search.xml" as const,
		path: "/rss/search.xml",
		accept: "application/rss+xml",
	},
	{
		name: "rss/search.json",
		route: "rss/search.json" as const,
		path: "/rss/search.json",
		accept: "application/feed+json",
	},
];

describe("conditional feed/sitemap proxy routes", () => {
	for (const { name, route, path, accept } of PROXY_ROUTES) {
		describe(name, () => {
			it("should fetch the backend route with the right Accept header", async () => {
				await callRoute(await loadProxyHandler(route));
				expect(fetchCalls).toHaveLength(1);
				expect(fetchCalls[0].url).toBe(`${apiUrl}${path}`);
				expect(fetchCalls[0].options.headers).toMatchObject({
					accept,
					"accept-encoding": "identity",
				});
			});

			it("should stream the body and forward ETag/Cache-Control/Content-Type/status", async () => {
				mockFetch.mockResolvedValueOnce(
					makeResponse(
						200,
						{
							etag: '"abc123"',
							"cache-control": "public, max-age=60",
							"content-type": accept,
						},
						"<xml>backend-content</xml>",
					),
				);
				const { result, event } = await callRoute(await loadProxyHandler(route));
				expect(event.status).toBe(200);
				expect(result).toBeUndefined();
				expect(mockSendStream).toHaveBeenCalledWith(event, expect.anything());
				expect(event.responseHeaders.etag).toBe('"abc123"');
				expect(event.responseHeaders["cache-control"]).toBe("public, max-age=60");
				expect(event.responseHeaders["content-type"]).toBe(accept);
			});

			it("should return bodyless on a backend 304", async () => {
				mockFetch.mockResolvedValueOnce(
					makeResponse(304, { etag: '"abc123"', "cache-control": "public, max-age=60" }, null),
				);
				const { result, event } = await callRoute(await loadProxyHandler(route));
				expect(event.status).toBe(304);
				expect(event.responseHeaders.etag).toBe('"abc123"');
				expect(result).toBeUndefined();
				expect(mockSendStream).not.toHaveBeenCalled();
			});

			it("should forward the client If-None-Match to the backend", async () => {
				const event = makeEvent({ "if-none-match": '"abc123"' });
				await (
					await loadProxyHandler(route)
				)(event);
				// The default fetch mock records request options; asserting the
				// forwarded header proves revalidation reaches the backend.
				expect(fetchCalls[0].options.headers).toMatchObject({ "if-none-match": '"abc123"' });
			});

			it("should create a 502 error when the backend connection fails", async () => {
				mockFetch.mockRejectedValueOnce(new Error("ECONNREFUSED"));
				const { result } = await callRoute(await loadProxyHandler(route));
				expect(result).toBeInstanceOf(Error);
				expect(result).toHaveProperty("statusCode", 502);
			});

			it("should forward the WebSub Link header", async () => {
				mockFetch.mockResolvedValueOnce(
					makeResponse(
						200,
						{
							"content-type": accept,
							link: '<http://localhost:3000/rss/feed.xml>; rel="self", <https://hub.example>; rel="hub"',
						},
						"<xml/>",
					),
				);
				const { event } = await callRoute(await loadProxyHandler(route));
				expect(event.responseHeaders.link).toContain('rel="hub"');
			});
		});
	}
});

describe("feed proxy error passthrough", () => {
	it("preserves a backend 404 status, body, and Link header", async () => {
		mockFetch.mockResolvedValueOnce(
			makeResponse(
				404,
				{ "content-type": "text/plain", link: '<https://example.test/>; rel="canonical"' },
				"missing feed",
			),
		);
		const { result, event } = await callRoute(await loadProxyHandler("rss/search.xml"));
		expect(result).toBe("missing feed");
		expect(event.status).toBe(404);
		expect(event.responseHeaders.link).toContain("canonical");
	});
});

describe("scoped feed query forwarding ", () => {
	it("forwards the tag_id query so a tag-scoped feed stays scoped through the proxy", async () => {
		// tags.vue autodiscovery + subscribe emit /rss/feed.xml?tag_id={id};
		// before the fix the proxy stripped it and the reader silently got the
		// GLOBAL feed (the sibling category/series feeds use path form and
		// proxy correctly — this is the one broken scope on the Nuxt origin).
		const handler = await loadProxyHandler("rss/feed.xml");
		const event = makeEvent({}, { tag_id: "42" });
		await handler(event);
		expect(fetchCalls).toHaveLength(1);
		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/feed.xml?tag_id=42`);
	});

	it("keeps the plain global feed URL when no query is present", async () => {
		const handler = await loadProxyHandler("rss/feed.xml");
		await callRoute(handler);
		expect(fetchCalls).toHaveLength(1);
		expect(fetchCalls[0].url).toBe(`${apiUrl}/rss/feed.xml`);
	});
});
