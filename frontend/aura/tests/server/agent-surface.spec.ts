/** Server proxies for llms.txt, /mcp, and pretty post/page Markdown URLs. */

import { beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

vi.stubGlobal(
	"defineEventHandler",
	(fn: (event: never) => unknown) => fn as (event: never) => unknown,
);

const apiUrl = "http://localhost:18888";

interface FetchCall {
	url: string;
	options: Record<string, unknown>;
}

interface TestEvent {
	path?: string;
	method?: string;
	headers: Record<string, string>;
	query?: Record<string, string>;
	status?: number;
	responseHeaders: Record<string, string>;
	res?: { setHeader: ReturnType<typeof vi.fn> };
	body?: unknown;
}

function makeEvent(overrides: Partial<TestEvent> = {}): TestEvent {
	return {
		path: "/",
		method: "GET",
		headers: {},
		responseHeaders: {},
		res: { setHeader: vi.fn() },
		...overrides,
	};
}

interface RawResponse {
	status: number;
	headers: Headers;
	_data: unknown;
}

function rawResponse(
	status = 200,
	headers: Record<string, string> = {},
	body: unknown = "",
): RawResponse {
	return { status, headers: new Headers(headers), _data: body };
}

let fetchCalls: FetchCall[];
let responseQueue: RawResponse[];
let nativeFetch: Mock;
let nativeFetchCalls: FetchCall[];
let mockSendStream: Mock;

beforeEach(() => {
	fetchCalls = [];
	responseQueue = [];
	nativeFetchCalls = [];
	nativeFetch = vi.fn((url: string, options: Record<string, unknown> = {}) => {
		nativeFetchCalls.push({ url, options });
		return Promise.resolve(new Response("", { status: 200 }));
	}) as Mock;
	mockSendStream = vi.fn();
	vi.stubGlobal("fetch", nativeFetch);
	vi.stubGlobal("sendStream", mockSendStream);
	vi.stubGlobal("getMethod", (event: TestEvent) => event.method);
	vi.stubGlobal(
		"getRequestHeader",
		(event: TestEvent, name: string) => event.headers[name.toLowerCase()] ?? null,
	);
	vi.stubGlobal("getQuery", (event: TestEvent) => event.query ?? {});
	vi.stubGlobal("getRequestURL", (event: TestEvent) => new URL(event.path ?? "/", "http://test"));
	vi.stubGlobal("readRawBody", async (event: TestEvent) => event.body);
	vi.stubGlobal("setResponseStatus", (event: TestEvent, status: number) => {
		event.status = status;
	});
	vi.stubGlobal("setResponseHeader", (event: TestEvent, key: string, value: string) => {
		event.responseHeaders[key.toLowerCase()] = value;
	});
	vi.stubGlobal("createError", (options: Record<string, unknown>) => {
		const error = new Error((options.statusMessage as string) ?? "error");
		Object.assign(error, options);
		return error;
	});
	const mockFetch = vi.fn() as Mock;
	mockFetch.raw = vi.fn((url: string, options: Record<string, unknown> = {}) => {
		fetchCalls.push({ url, options });
		return Promise.resolve(responseQueue.shift() ?? rawResponse());
	});
	vi.stubGlobal("$fetch", mockFetch);
});

async function loadLlmsHandler() {
	return (await import("~/../server/routes/llms.txt")).default as (event: never) => unknown;
}

async function loadMcpHandler() {
	return (await import("~/../server/routes/mcp")).default as (event: never) => unknown;
}

async function loadMarkdownMiddleware() {
	return (await import("~/../server/middleware/content-markdown")).default as (
		event: never,
	) => unknown;
}

describe("agent surface proxies", () => {
	it("proxies llms.txt with conditional headers and streams the body", async () => {
		nativeFetch.mockResolvedValueOnce(
			new Response("# X-Blog", {
				status: 200,
				headers: {
					etag: '"abc"',
					"cache-control": "public, max-age=60",
					"content-type": "text/markdown",
				},
			}),
		);
		const handler = await loadLlmsHandler();
		const event = makeEvent({ headers: { "if-none-match": '"abc"' } });
		await expect(Promise.resolve(handler(event as never))).resolves.toBeUndefined();
		const [llmsUrl, llmsOptions] = nativeFetch.mock.calls[0] as [
			string,
			{ headers: Record<string, string> },
		];
		expect(llmsUrl).toBe(`${apiUrl}/llms.txt`);
		expect(llmsOptions.headers).toMatchObject({
			accept: "text/markdown",
			"accept-encoding": "identity",
			"if-none-match": '"abc"',
		});
		expect(event.status).toBe(200);
		expect(event.responseHeaders.etag).toBe('"abc"');
		expect(mockSendStream).toHaveBeenCalledWith(event, expect.anything());
	});

	it("forwards MCP POST JSON-RPC requests and response headers", async () => {
		responseQueue.push(
			rawResponse(
				200,
				{
					"content-type": "application/json",
					"mcp-protocol-version": "2025-06-18",
				},
				'{"jsonrpc":"2.0","id":1,"result":{}}',
			),
		);
		const handler = await loadMcpHandler();
		const event = makeEvent({
			method: "POST",
			headers: {
				accept: "application/json, text/event-stream",
				"content-type": "application/json",
			},
			body: '{"jsonrpc":"2.0","id":1,"method":"ping"}',
		});
		await expect(Promise.resolve(handler(event as never))).resolves.toBe(
			'{"jsonrpc":"2.0","id":1,"result":{}}',
		);
		expect(fetchCalls[0]?.url).toBe(`${apiUrl}/mcp`);
		expect(fetchCalls[0]?.options).toMatchObject({
			method: "POST",
			ignoreResponseError: true,
			responseType: "text",
			headers: {
				"content-type": "application/json",
				accept: "application/json, text/event-stream",
			},
		});
		expect(event.status).toBe(200);
		expect(event.responseHeaders["content-type"]).toBe("application/json");
		expect(event.responseHeaders["mcp-protocol-version"]).toBe("2025-06-18");
	});

	it("rejects non-POST MCP requests and forwards backend errors", async () => {
		const handler = await loadMcpHandler();
		await expect(
			Promise.resolve(handler(makeEvent({ method: "GET" }) as never)),
		).rejects.toMatchObject({ statusCode: 405 });
		expect(fetchCalls).toHaveLength(0);

		responseQueue.push(rawResponse(400, { "content-type": "application/json" }, '{"error":"bad"}'));
		const event = makeEvent({ method: "POST", body: "{}" });
		await expect(Promise.resolve(handler(event as never))).resolves.toBe('{"error":"bad"}');
		expect(event.status).toBe(400);
	});

	it("proxies pretty /posts/{slug}.md URLs and preserves 304 headers", async () => {
		const middleware = await loadMarkdownMiddleware();
		responseQueue.push(
			rawResponse(
				200,
				{
					etag: '"md-etag"',
					"cache-control": "public, max-age=60",
					"content-type": "text/markdown; charset=utf-8",
					link: '<https://blog.example/posts/hello>; rel="canonical"',
					"x-robots-tag": "noindex",
				},
				"# Hello",
			),
		);
		const event = makeEvent({ path: "/posts/hello.md" });
		await expect(Promise.resolve(middleware(event as never))).resolves.toBe("# Hello");
		expect(fetchCalls[0]?.url).toBe(`${apiUrl}/api/posts/hello/markdown`);
		expect(event.responseHeaders.etag).toBe('"md-etag"');
		expect(event.responseHeaders["x-robots-tag"]).toBe("noindex");

		responseQueue.push(rawResponse(304, { etag: '"md-etag"' }));
		const notModified = makeEvent({
			path: "/posts/hello.md",
			headers: { "if-none-match": '"md-etag"' },
		});
		await expect(Promise.resolve(middleware(notModified as never))).resolves.toBeNull();
		expect(fetchCalls[1]?.options.headers).toMatchObject({ "if-none-match": '"md-etag"' });
	});

	it("proxies pretty /series/{slug}.md URLs with language query and attachment headers", async () => {
		const middleware = await loadMarkdownMiddleware();
		responseQueue.push(
			rawResponse(
				200,
				{
					etag: '"series-md"',
					"content-type": "text/markdown; charset=utf-8",
					"content-disposition": 'attachment; filename="fastapi.md"',
				},
				"# FastAPI",
			),
		);
		const event = makeEvent({ path: "/series/fastapi.md", query: { language: "en" } });
		await expect(Promise.resolve(middleware(event as never))).resolves.toBe("# FastAPI");
		expect(fetchCalls[0]?.url).toBe(`${apiUrl}/api/series/fastapi/markdown?language=en`);
		expect(event.responseHeaders["content-disposition"]).toBe('attachment; filename="fastapi.md"');
		expect(event.status).toBe(200);
	});

	it("proxies /series/{slug}.epub by streaming and preserves 304 handling", async () => {
		const middleware = await loadMarkdownMiddleware();
		nativeFetch.mockResolvedValueOnce(
			new Response("EPUB-BYTES", {
				status: 200,
				headers: {
					etag: '"series-epub"',
					"content-type": "application/epub+zip",
					"content-disposition": 'attachment; filename="fastapi.epub"',
				},
			}),
		);
		const event = makeEvent({ path: "/series/fastapi.epub", query: { language: "zh" } });
		const result = await Promise.resolve(middleware(event as never));
		const [epubUrl, epubOptions] = nativeFetch.mock.calls[0] as [
			string,
			{ headers: Record<string, string> },
		];
		expect(epubUrl).toBe(`${apiUrl}/api/series/fastapi/epub?language=zh`);
		expect(epubOptions.headers).toMatchObject({
			accept: "application/epub+zip",
			"accept-encoding": "identity",
		});
		expect(result).toBeUndefined();
		expect(mockSendStream).toHaveBeenCalledWith(event, expect.anything());
		expect(event.responseHeaders["content-type"]).toBe("application/epub+zip");
		expect(event.responseHeaders["content-disposition"]).toBe(
			'attachment; filename="fastapi.epub"',
		);

		nativeFetch.mockResolvedValueOnce(
			new Response(null, { status: 304, headers: { etag: '"series-epub"' } }),
		);
		const cached = makeEvent({
			path: "/series/fastapi.epub",
			headers: { "if-none-match": '"series-epub"' },
		});
		await expect(Promise.resolve(middleware(cached as never))).resolves.toBeNull();
		expect(cached.status).toBe(304);
	});

	it("proxies pretty /pages/{slug}.md URLs and preserves 304 headers", async () => {
		const middleware = await loadMarkdownMiddleware();
		responseQueue.push(
			rawResponse(
				200,
				{
					etag: '"page-etag"',
					"content-type": "text/markdown; charset=utf-8",
					link: '<https://blog.example/pages/privacy>; rel="canonical"',
					"x-robots-tag": "noindex",
				},
				"# Privacy",
			),
		);
		const event = makeEvent({ path: "/pages/privacy.md" });
		await expect(Promise.resolve(middleware(event as never))).resolves.toBe("# Privacy");
		expect(fetchCalls[0]?.url).toBe(`${apiUrl}/api/pages/privacy/markdown`);
		expect(event.status).toBe(200);
		expect(event.responseHeaders["x-robots-tag"]).toBe("noindex");

		responseQueue.push(rawResponse(304, { etag: '"page-etag"' }));
		const notModified = makeEvent({
			path: "/pages/privacy.md",
			headers: { "if-none-match": '"page-etag"' },
		});
		await expect(Promise.resolve(middleware(notModified as never))).resolves.toBeNull();
		expect(fetchCalls[1]?.options.headers).toMatchObject({ "if-none-match": '"page-etag"' });
	});

	it("ignores non-markdown paths and rejects traversal slugs", async () => {
		const middleware = await loadMarkdownMiddleware();
		await expect(
			Promise.resolve(middleware(makeEvent({ path: "/posts/hello" }) as never)),
		).resolves.toBeUndefined();
		await expect(
			Promise.resolve(middleware(makeEvent({ path: "/posts/a%2Fb.md" }) as never)),
		).resolves.toBeUndefined();
		await expect(
			Promise.resolve(middleware(makeEvent({ path: "/pages/a%2Fb.md" }) as never)),
		).resolves.toBeUndefined();
		await expect(
			Promise.resolve(middleware(makeEvent({ path: "/other/hello.md" }) as never)),
		).resolves.toBeUndefined();
		expect(fetchCalls).toHaveLength(0);
	});
});
