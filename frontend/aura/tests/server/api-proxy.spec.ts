/**
 * API proxy server route tests.
 *
 * The /api/[...path] route proxies frontend API calls to the backend. These
 * tests verify the URL is built correctly INCLUDING the query string — a
 * regression test for the bug where ?page=2&q=... was silently dropped,
 * breaking pagination/search/filters for every client using the proxy.
 */

import { beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

// Stub Nuxt globals before any route imports
vi.stubGlobal("defineEventHandler", (fn: (event: any) => any) => fn);

let mockFetchRaw: Mock;
let mockSetResponseStatus: Mock;
let mockSetResponseHeader: Mock;
const backendUrl = "http://localhost:18888";

beforeEach(() => {
	mockFetchRaw = vi.fn().mockResolvedValue({
		status: 200,
		headers: { "content-type": "application/json" },
		_data: { ok: true },
	}) as Mock;

	vi.stubGlobal("$fetch", { raw: mockFetchRaw });

	mockSetResponseStatus = vi.fn();
	mockSetResponseHeader = vi.fn();
	vi.stubGlobal("setResponseStatus", mockSetResponseStatus);
	vi.stubGlobal("setResponseHeader", mockSetResponseHeader);

	vi.stubGlobal("getRouterParam", (_event: any, param: string) => {
		if (param === "path") return "posts";
		return "";
	});
	vi.stubGlobal("getMethod", () => "GET");
	vi.stubGlobal("getQuery", () => ({}));
	vi.stubGlobal("getHeaders", () => ({ host: "localhost" }));
	vi.stubGlobal("readRawBody", vi.fn().mockResolvedValue("raw-body"));
	// Header lookup: h3's signature is getRequestHeader(event, name) — the
	// FIRST argument is the event object, so stubs must key on the second
	// argument or the route always sees the fallback (h3 globals avoid an
	// import indirection here because vitest resolves the bare server-utils
	// names to these globals). XFF-specific override is set per-test; the
	// default returns the JSON content type so body-handling tests keep
	// working.
	vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
		name === "x-forwarded-for" ? undefined : "application/json",
	);
	vi.stubGlobal("getRequestIP", () => "203.0.113.9");
	vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "");

	vi.stubGlobal("createError", (opts: Record<string, unknown>) => {
		const err = new Error(opts.statusMessage as string);
		Object.assign(err, opts);
		return err;
	});
	vi.stubGlobal("sendStream", vi.fn());
});

// Load the route handler after globals are stubbed
const { loadHandler } = vi.hoisted(() => ({
	loadHandler: () => {
		vi.stubGlobal("defineEventHandler", (fn: (event: any) => any) => fn);
		vi.stubGlobal("getRouterParam", (_event: any, param: string) => {
			if (param === "path") return "posts";
			return "";
		});
		vi.stubGlobal("getMethod", () => "GET");
		vi.stubGlobal("getQuery", () => ({}));
		vi.stubGlobal("getHeaders", () => ({ host: "localhost" }));
		vi.stubGlobal("getRequestIP", () => "203.0.113.9");
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-forwarded-for" ? undefined : "application/json",
		);
		vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "");
		// Dynamic import (not require): the route now imports clientIp.ts, whose
		// Vite alias the CJS require() cannot resolve (module-not-found under
		// vitest). import() is transformed by Vite so aliases/TS resolve.
		return import("~~/server/routes/api/[...path].ts").then((m) => m.default);
	},
}));

describe("API proxy", () => {
	it("rejects .. traversal that would escape the /api/ prefix", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRouterParam", (_event: unknown, param: string) =>
			param === "path" ? "../../admin/security" : "",
		);
		await expect(handler({})).rejects.toThrow(/Invalid API path/);
		expect(mockFetchRaw).not.toHaveBeenCalled();
	});

	it("rejects backslash traversal in the API path", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRouterParam", (_event: unknown, param: string) =>
			param === "path" ? "..\\..\\admin" : "",
		);
		await expect(handler({})).rejects.toThrow(/Invalid API path/);
		expect(mockFetchRaw).not.toHaveBeenCalled();
	});

	it("rejects raw %2e%2e, double-encoded, NUL and scheme paths", async () => {
		for (const payload of [
			"%2e%2e/admin/security",
			"%252e%252e%252fadmin",
			"posts%00/x",
			"posts%3Ffoo=bar",
			"http%3A%2F%2Fevil.example/x",
			"..%2F..%2Fadmin",
		]) {
			const handler = await loadHandler();
			vi.stubGlobal("getRouterParam", (_event: unknown, param: string) =>
				param === "path" ? payload : "",
			);
			await expect(handler({}), payload).rejects.toThrow(/Invalid API path/);
		}
		expect(mockFetchRaw).not.toHaveBeenCalled();
	});

	it("forwards requests to the backend with correct URL", async () => {
		const handler = await loadHandler();
		await handler({});

		expect(mockFetchRaw).toHaveBeenCalledTimes(1);
		const [url] = mockFetchRaw.mock.calls[0] as [string];
		expect(url).toBe(`${backendUrl}/api/posts`);
	});

	it("forwards the query string to the backend", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getQuery", () => ({ page: "2", limit: "2", q: "hello world" }));
		await handler({});

		const [url] = mockFetchRaw.mock.calls[0] as [string];
		expect(url).toBe(`${backendUrl}/api/posts?page=2&limit=2&q=hello+world`);
	});

	it("returns the backend response data", async () => {
		const handler = await loadHandler();
		const result = await handler({});

		expect(result).toEqual({ ok: true });
	});

	it("forwards the real client IP to the backend (x-real-ip / x-forwarded-for)", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRequestIP", () => "198.51.100.7");
		await handler({});

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-real-ip"]).toBe("198.51.100.7");
		expect(options.headers["x-forwarded-for"]).toBe("198.51.100.7");
	});

	it("overwrites a client-forged X-Forwarded-For with the edge peer IP", async () => {
		const handler = await loadHandler();
		// A client claims a spoofed IP in its request headers; the proxy must
		// discard it and set the value from the trusted socket peer so a caller
		// cannot mint a fresh rate-limit bucket.
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-forwarded-for" ? "1.2.3.4" : "application/json",
		);
		vi.stubGlobal("getRequestIP", () => "203.0.113.9");
		await handler({});

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-forwarded-for"]).toBe("203.0.113.9");
		expect(options.headers["x-real-ip"]).toBe("203.0.113.9");
	});

	it("forwards the REAL client through a trusted proxy (reverse-proxy topology)", async () => {
		// The proxy in infra/caddy/Caddyfile forwards the rest to the Nuxt
		// container, so the socket peer is the proxy (loopback) and the original
		// client rides in X-Forwarded-For. Forwarding only the peer would
		// collapse every user into that one loopback IP and the backend's per-IP
		// rate-limit buckets all shared one slot. With the peer listed as a
		// trusted proxy (FRONTEND_TRUSTED_PROXIES, same trust model as the
		// frontend's own limiters), the proxy must forward the leftmost
		// XFF entry — the REAL client — not the proxy peer.
		vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "127.0.0.1");
		// loadHandler re-stubs FRONTEND_TRUSTED_PROXIES to "" — set the trust
		// var AFTER loading so it isn't wiped.
		const handler = await loadHandler();
		vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "127.0.0.1");
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-forwarded-for" ? "203.0.113.9, 127.0.0.1" : "application/json",
		);
		vi.stubGlobal("getRequestIP", () => "127.0.0.1");
		await handler({});

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-forwarded-for"]).toBe("203.0.113.9");
		expect(options.headers["x-real-ip"]).toBe("203.0.113.9");
	});

	it("does not trust XFF from an untrusted peer (bare compose topology)", async () => {
		// Browser → Nuxt directly, no proxy in between: the peer is the true
		// client and any client-supplied XFF is a spoof — it must be discarded
		// even though a FRONTEND_TRUSTED_PROXIES value is configured for a
		// different deployment, because the peer itself is NOT the trusted one.
		vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "198.51.100.10");
		const handler = await loadHandler();
		vi.stubEnv("FRONTEND_TRUSTED_PROXIES", "198.51.100.10");
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-forwarded-for" ? "1.2.3.4" : "application/json",
		);
		vi.stubGlobal("getRequestIP", () => "203.0.113.9");
		await handler({});

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-forwarded-for"]).toBe("203.0.113.9");
		expect(options.headers["x-real-ip"]).toBe("203.0.113.9");
	});

	it("forwards the backend response status", async () => {
		mockFetchRaw.mockResolvedValue({
			status: 201,
			headers: {},
			_data: { id: 1 },
		});

		const handler = await loadHandler();
		await handler({});

		expect(mockSetResponseStatus).toHaveBeenCalledWith({}, 201);
	});

	it("passes through backend error responses", async () => {
		mockFetchRaw.mockRejectedValue({
			response: { status: 422, _data: { error: "validation failed" } },
		});

		const handler = await loadHandler();
		const result = await handler({});

		expect(mockSetResponseStatus).toHaveBeenCalledWith({}, 422);
		expect(result).toEqual({ error: "validation failed" });
	});

	it("forwards backend headers on error responses (X-Redirect-To)", async () => {
		// A re-slugged entity 404s with its canonical target on X-Redirect-To;
		// dropping it at the proxy edge would orphan the old URL (no 301). The
		// error body passes through AND the header must reach the browser.
		mockFetchRaw.mockRejectedValue({
			response: {
				status: 404,
				headers: { "x-redirect-to": "/posts/canonical-post" },
				_data: { error: { code: "NOT_FOUND" } },
			},
		});

		const handler = await loadHandler();
		const result = await handler({});

		expect(mockSetResponseStatus).toHaveBeenCalledWith({}, 404);
		expect(mockSetResponseHeader).toHaveBeenCalledWith(
			{},
			"x-redirect-to",
			"/posts/canonical-post",
		);
		expect(result).toEqual({ error: { code: "NOT_FOUND" } });
	});

	it("returns 502 when the backend is unreachable", async () => {
		mockFetchRaw.mockRejectedValue(new Error("ECONNREFUSED"));

		const handler = await loadHandler();
		await expect(handler({})).rejects.toThrow("Backend unavailable");
	});

	it("reuses a valid incoming request ID and forwards it to the backend", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-request-id" ? "edge-req-12345" : "application/json",
		);
		const event = { context: {} };
		await handler(event);

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-request-id"]).toBe("edge-req-12345");
		expect(mockSetResponseHeader).toHaveBeenCalledWith(event, "X-Request-ID", "edge-req-12345");
		expect(mockSetResponseHeader).not.toHaveBeenCalledWith(
			event,
			expect.stringMatching("x-request-id"),
			"application/json",
		);
	});

	it("prefers the edge middleware context ID over a client header", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-request-id" ? "client-forged-id" : "application/json",
		);
		const event = { context: { requestId: "middleware-id-1" } };
		await handler(event);

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { headers: Record<string, string> }];
		expect(options.headers["x-request-id"]).toBe("middleware-id-1");
		expect(mockSetResponseHeader).toHaveBeenCalledWith(event, "X-Request-ID", "middleware-id-1");
	});

	it("logs slow proxy calls with the request ID and redacted preview path", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getRouterParam", (_event: any, param: string) =>
			param === "path" ? "preview/posts/secret-token" : "",
		);
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-request-id" ? "slow-req-12345" : undefined,
		);
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		const now = vi.spyOn(performance, "now").mockReturnValueOnce(1000).mockReturnValueOnce(2050);
		try {
			await handler({ context: {} });
			expect(warn).toHaveBeenCalledTimes(1);
			const [label, payload] = warn.mock.calls[0] as [string, string];
			expect(label).toBe("[api-proxy] slow request");
			expect(JSON.parse(payload)).toEqual({
				requestId: "slow-req-12345",
				method: "GET",
				path: "preview/posts/<redacted>",
				status: 200,
				durationMs: 1050,
			});
		} finally {
			now.mockRestore();
			warn.mockRestore();
		}
	});

	it("does not log fast proxy calls", async () => {
		const handler = await loadHandler();
		const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
		try {
			await handler({ context: {} });
			expect(warn).not.toHaveBeenCalled();
		} finally {
			warn.mockRestore();
		}
	});

	it("includes the request ID in backend-unavailable error logs", async () => {
		mockFetchRaw.mockRejectedValue(new Error("ECONNREFUSED"));
		const handler = await loadHandler();
		vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
			name === "x-request-id" ? "err-req-12345" : "application/json",
		);
		const errorLog = vi.spyOn(console, "error").mockImplementation(() => {});
		try {
			await expect(handler({ context: {} })).rejects.toThrow("Backend unavailable");
			const [, payload] = errorLog.mock.calls[0] as [string, string];
			expect(JSON.parse(payload)).toMatchObject({
				requestId: "err-req-12345",
				method: "GET",
				path: "posts",
				error: "ECONNREFUSED",
			});
		} finally {
			errorLog.mockRestore();
		}
	});
});

describe("API proxy streaming downloads", () => {
	async function loadStreamHandler(path: string, method = "GET") {
		const handler = await loadHandler();
		vi.stubGlobal("getRouterParam", (_event: any, param: string) => (param === "path" ? path : ""));
		vi.stubGlobal("getMethod", () => method);
		return handler;
	}

	it("streams CSV exports byte-for-byte without buffering through $fetch", async () => {
		const response = new Response("ID,Title\r\n1,Hello\r\n", {
			status: 200,
			headers: {
				"content-type": "text/csv; charset=utf-8",
				"content-disposition": 'attachment; filename="posts.csv"',
				"x-content-type-options": "nosniff",
				"content-length": "18",
				"content-encoding": "identity",
			},
		});
		const fetchMock = vi.fn().mockResolvedValue(response);
		const sendStream = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		vi.stubGlobal("sendStream", sendStream);
		const handler = await loadStreamHandler("export/posts.csv");
		vi.stubGlobal("getQuery", () => ({ status: "draft" }));

		const result = await handler({});

		expect(mockFetchRaw).not.toHaveBeenCalled();
		expect(fetchMock).toHaveBeenCalledWith(
			`${backendUrl}/api/export/posts.csv?status=draft`,
			expect.objectContaining({
				method: "GET",
				headers: expect.objectContaining({
					"x-forwarded-for": "203.0.113.9",
					"x-real-ip": "203.0.113.9",
					"x-request-id": expect.stringMatching(/^[0-9a-f-]+$/),
				}),
			}),
		);
		expect(mockSetResponseStatus).toHaveBeenCalledWith({}, 200);
		expect(mockSetResponseHeader).toHaveBeenCalledWith(
			{},
			"content-type",
			"text/csv; charset=utf-8",
		);
		expect(mockSetResponseHeader).toHaveBeenCalledWith(
			{},
			"content-disposition",
			'attachment; filename="posts.csv"',
		);
		// Node fetch exposes the body as a decoded stream; the compressed
		// content-length must not be forwarded alongside it (content-encoding
		// is stripped below; here encoding=identity is still truthy and skipped).
		expect(sendStream).toHaveBeenCalledWith({}, response.body);
		expect(result).toBeUndefined();
	});

	it("streams media ZIP archives and forwards content-length", async () => {
		const response = new Response(new Uint8Array([1, 2, 3, 4]), {
			status: 200,
			headers: {
				"content-type": "application/zip",
				"content-disposition": 'attachment; filename="x-blog-media.zip"',
				"content-length": "4",
			},
		});
		const fetchMock = vi.fn().mockResolvedValue(response);
		const sendStream = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		vi.stubGlobal("sendStream", sendStream);
		const handler = await loadStreamHandler("admin/backup/media");

		await handler({});

		expect(mockFetchRaw).not.toHaveBeenCalled();
		expect(mockSetResponseHeader).toHaveBeenCalledWith({}, "content-type", "application/zip");
		expect(mockSetResponseHeader).toHaveBeenCalledWith({}, "content-length", "4");
		expect(sendStream).toHaveBeenCalledWith({}, response.body);
	});

	it("drops content-length when the backend response was encoded", async () => {
		const response = new Response("decoded", {
			status: 200,
			headers: {
				"content-type": "text/csv",
				"content-encoding": "gzip",
				"content-length": "10",
			},
		});
		const fetchMock = vi.fn().mockResolvedValue(response);
		vi.stubGlobal("fetch", fetchMock);
		vi.stubGlobal("sendStream", vi.fn());
		const handler = await loadStreamHandler("export/comments.csv");

		await handler({});

		const names = mockSetResponseHeader.mock.calls.map((call: any[]) => call[1]);
		expect(names).not.toContain("content-encoding");
		expect(names).not.toContain("content-length");
	});

	it("handles a bodyless 304 without invoking the stream helper", async () => {
		const response = new Response(null, {
			status: 304,
			headers: { etag: '"export-v1"', "cache-control": "public, max-age=60" },
		});
		const fetchMock = vi.fn().mockResolvedValue(response);
		const sendStream = vi.fn();
		vi.stubGlobal("fetch", fetchMock);
		vi.stubGlobal("sendStream", sendStream);
		const handler = await loadStreamHandler("export/newsletter.csv");

		const result = await handler({});

		expect(mockSetResponseStatus).toHaveBeenCalledWith({}, 304);
		expect(mockSetResponseHeader).toHaveBeenCalledWith({}, "etag", '"export-v1"');
		expect(sendStream).not.toHaveBeenCalled();
		expect(result).toBeUndefined();
	});

	it("returns 502 when the streaming backend request fails", async () => {
		const errorLog = vi.spyOn(console, "error").mockImplementation(() => {});
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("ECONNREFUSED")));
		const handler = await loadStreamHandler("admin/backup/media");
		try {
			await expect(handler({})).rejects.toThrow("Backend unavailable");
			expect(errorLog).toHaveBeenCalled();
		} finally {
			errorLog.mockRestore();
		}
	});
});

describe("API proxy request bodies", () => {
	it("passes form-urlencoded bodies through raw (regression: null-prototype objects)", async () => {
		const handler = await loadHandler();
		// loadHandler re-stubs the route params; override after loading
		vi.stubGlobal("getRouterParam", (_event: any, param: string) =>
			param === "path" ? "admin/login" : "",
		);
		vi.stubGlobal("getMethod", () => "POST");
		vi.stubGlobal("getRequestHeader", () => "application/x-www-form-urlencoded");
		vi.stubGlobal("readRawBody", vi.fn().mockResolvedValue("username=admin&password=admin123"));
		await handler({});

		const [url, options] = mockFetchRaw.mock.calls[0] as [string, { body: unknown }];
		expect(url).toBe(`${backendUrl}/api/admin/login`);
		// The raw string is forwarded verbatim, not parsed+re-encoded (h3's
		// parsed form bodies are null-prototype objects that ofetch cannot
		// serialize, which 502'd every form POST).
		expect(options.body).toBe("username=admin&password=admin123");
	});

	it("does not read a body for GET requests", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getMethod", () => "GET");
		const readRawBodyMock = vi.fn();
		vi.stubGlobal("readRawBody", readRawBodyMock);
		await handler({});

		expect(readRawBodyMock).not.toHaveBeenCalled();
	});

	it("rejects oversized request bodies with 413 before reading them", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getMethod", () => "POST");
		// content-length > MAX_PROXY_BODY (6MB), as a browser would send for a
		// huge upload; the proxy must refuse without buffering the body.
		vi.stubGlobal("getRequestHeader", () => "7000000");
		const readRawBodyMock = vi.fn();
		vi.stubGlobal("readRawBody", readRawBodyMock);

		await expect(handler({})).rejects.toThrow("Request body too large");
		expect(readRawBodyMock).not.toHaveBeenCalled();
		expect(mockFetchRaw).not.toHaveBeenCalled();
	});

	it("allows large backup restore and preview JSON bodies beyond 6MB", async () => {
		const handler = await loadHandler();
		for (const path of ["admin/backup/restore", "admin/backup/preview"]) {
			vi.stubGlobal("getRouterParam", (_event: any, param: string) =>
				param === "path" ? path : "",
			);
			vi.stubGlobal("getMethod", () => "POST");
			vi.stubGlobal("getRequestHeader", (_event: any, name: string) =>
				name === "content-length" ? "7000000" : "application/json",
			);
			vi.stubGlobal("readRawBody", vi.fn().mockResolvedValue(`{"snapshot":"${path}"}`));

			await handler({});
			const [url, options] = mockFetchRaw.mock.calls.at(-1) as [string, { body: unknown }];
			expect(url).toBe(`${backendUrl}/api/${path}`);
			expect(options.body).toBe(`{"snapshot":"${path}"}`);
		}
	});

	it("allows a ≤6MB upload body through to the backend", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getMethod", () => "POST");
		// multipart upload under the cap: content-length ~3MB, content-type
		// multipart/form-data
		vi.stubGlobal("getRequestHeader", () => "3145728");
		vi.stubGlobal("readRawBody", vi.fn().mockResolvedValue("multipart-body"));

		await handler({});

		const [, options] = mockFetchRaw.mock.calls[0] as [string, { body: unknown }];
		expect(options.body).toBe("multipart-body");
	});

	it("rejects chunked request bodies without content-length", async () => {
		const handler = await loadHandler();
		vi.stubGlobal("getMethod", () => "POST");
		vi.stubGlobal("getRequestHeader", () => "application/octet-stream");
		const readRawBodyMock = vi.fn();
		vi.stubGlobal("readRawBody", readRawBodyMock);

		// Simulate an incoming request with transfer-encoding: chunked (no
		// content-length) by giving the handler an event with node.req.headers.
		const chunkedEvent = {
			node: { req: { headers: { "transfer-encoding": "chunked" } } },
		};
		await expect(handler(chunkedEvent)).rejects.toThrow("Chunked request bodies not supported");
		expect(readRawBodyMock).not.toHaveBeenCalled();
		expect(mockFetchRaw).not.toHaveBeenCalled();
	});
});
