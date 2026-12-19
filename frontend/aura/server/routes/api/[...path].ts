import type { H3Event } from "h3";
import { resolveClientIp } from "~~/server/utils/clientIp";
import { redactProxyPath, resolveRequestId } from "~~/server/utils/requestId";

// Server-side backend target. NUXT_PROXY_TARGET is the server-only variable;
// NUXT_API_URL is kept as a fallback but is ALSO injected into the client
// bundle (runtimeConfig.public.apiUrl), so it must never point at a
// docker-internal hostname (e.g. http://backend:18888) — browsers cannot
// resolve those, and every search/API call would hit a wrong URL.
const BACKEND_URL =
	process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";

// Largest legitimate proxied body is a 5MB image upload (backend MAX_SIZE)
// plus multipart framing; anything well above that is an abuse attempt. The
// proxy is the public network edge, so a body this large must be rejected HERE
// — otherwise an attacker can make the frontend buffer an arbitrarily large
// request in memory (readRawBody reads the whole stream) before the backend's
// upload cap ever sees it.
const MAX_PROXY_BODY = 6 * 1024 * 1024; // 6MB
const SLOW_PROXY_MS = 1000;

/** Reject requests whose body exceeds MAX_PROXY_BODY with 413 (before buffering). */
function assertBodyWithinLimit(event: H3Event): void {
	const contentLength = getRequestHeader(event, "content-length");
	if (contentLength && Number.parseInt(contentLength, 10) > MAX_PROXY_BODY) {
		throw createError({ statusCode: 413, statusMessage: "Request body too large" });
	}
	// Chunked bodies carry no content-length. The backend also caps bodies, but
	// rejecting here avoids draining an unbounded request stream into memory.
	const declared = event.node?.req?.headers["transfer-encoding"];
	if (declared?.toString().toLowerCase().includes("chunked")) {
		throw createError({ statusCode: 400, statusMessage: "Chunked request bodies not supported" });
	}
}

export default defineEventHandler(async (event) => {
	const path = getRouterParam(event, "path") || "";
	const contextRequestId = (event.context as { requestId?: string } | undefined)?.requestId;
	const headerRequestId = getRequestHeader(event, "x-request-id");
	const requestId = resolveRequestId(
		contextRequestId ?? (typeof headerRequestId === "string" ? headerRequestId : undefined),
	);
	const startedAt = performance.now();
	setResponseHeader(event, "X-Request-ID", requestId);
	// Defense-in-depth (same class as the scoped-feed proxy): the path is
	// concatenated into `${BACKEND_URL}/api/${path}`, and the HTTP client
	// resolves `..`/dot-segments when it parses the constructed URL. A crafted
	// `..`/backslash here would escape the `/api/` prefix. Legitimate proxied
	// paths (`reader/me/history`, `admin/posts`) only ever contain `/`, never
	// `..`, `\`, or NUL, so rejecting those changes nothing valid.
	if (path.includes("..") || path.includes("\\") || path.includes("\0")) {
		throw createError({ statusCode: 400, message: "Invalid API path" });
	}
	const method = getMethod(event).toLowerCase();
	// Forward the incoming query string — without it, ?page=2&q=... never
	// reached the backend, silently breaking pagination/search/filters for
	// every client using the proxy (apiUrl unset).
	const query = getQuery(event);
	const qs = new URLSearchParams();
	for (const [key, value] of Object.entries(query)) {
		if (value === undefined) continue;
		if (Array.isArray(value)) {
			for (const v of value) qs.append(key, String(v));
		} else {
			qs.set(key, String(value));
		}
	}
	const queryString = qs.toString();
	const url = `${BACKEND_URL}/api/${path}${queryString ? `?${queryString}` : ""}`;

	const headers: Record<string, string> = {};
	for (const [key, value] of Object.entries(getHeaders(event))) {
		if (["host", "connection", "content-length"].includes(key)) continue;
		headers[key] = value as string;
	}
	// Overwrite XFF/X-Real-IP with the trust-aware edge IP so clients cannot
	// forge a bucket; the backend re-validates against its own TRUSTED_PROXIES.
	const edgeIp = resolveClientIp(
		getRequestIP(event, { xForwardedFor: false }) || "unknown",
		getRequestHeader(event, "x-forwarded-for"),
		process.env.FRONTEND_TRUSTED_PROXIES,
	);
	headers["x-forwarded-for"] = edgeIp;
	headers["x-real-ip"] = edgeIp;
	for (const key of Object.keys(headers)) {
		if (key.toLowerCase() === "x-request-id") delete headers[key];
	}
	headers["x-request-id"] = requestId;

	// Pass bodies through as raw Buffers: h3's readBody breaks form POSTs and
	// string-decodes corrupt binary uploads.
	let body: Buffer | undefined;
	if (method !== "get" && method !== "head" && getRequestHeader(event, "content-type") !== null) {
		assertBodyWithinLimit(event);
		body = await readRawBody(event, false);
	}

	/** Framing headers h3/nitro owns; anything else must reach the browser. */
	const HOP_BY_HOP_HEADERS = [
		"content-encoding",
		"transfer-encoding",
		"connection",
		"content-length",
	];

	/**
	 * Copy a backend response's headers onto the origin response. ofetch exposes
	 * Headers-like (iterable) headers; iterate entries rather than Object.entries
	 * (which sees nothing) so backend headers — conditional ETag/Cache-Control
	 *, rate-limit, and error-path headers like X-Redirect-To (round
	 * 350) — actually reach the browser.
	 */
	function forwardHeaders(event: H3Event, responseHeaders: Headers | Record<string, string>): void {
		if (!responseHeaders) return;
		const entries =
			typeof responseHeaders.entries === "function"
				? [...responseHeaders.entries()]
				: Object.entries(responseHeaders);
		for (const [key, value] of entries) {
			// Let h3/nitro own framing: content-length must not be forwarded
			// (re-encoded bodies and bodyless 304s would conflict with it);
			// the edge owns X-Request-ID so the fallback header survives 502s.
			if (key.toLowerCase() === "x-request-id") continue;
			if (HOP_BY_HOP_HEADERS.includes(key.toLowerCase())) {
				continue;
			}
			setResponseHeader(event, key, String(value));
		}
	}

	function logSlowProxyRequest(status: number): void {
		const durationMs = Math.round(performance.now() - startedAt);
		if (durationMs < SLOW_PROXY_MS) return;
		console.warn(
			"[api-proxy] slow request",
			JSON.stringify({
				requestId,
				method: method.toUpperCase(),
				path: redactProxyPath(path),
				status,
				durationMs,
			}),
		);
	}

	try {
		const response = await $fetch.raw(url, {
			method: method as any,
			headers,
			body,
		});

		setResponseStatus(event, response.status);
		forwardHeaders(event, response.headers);
		logSlowProxyRequest(response.status);

		// Bodyless 304: forward the cache headers above, return no body.
		if (response.status === 304) return;
		return response._data;
	} catch (err: any) {
		if (err.response) {
			setResponseStatus(event, err.response.status);
			forwardHeaders(event, err.response.headers);
			logSlowProxyRequest(err.response.status);
			return err.response._data;
		}
		console.error(
			"[api-proxy] backend unavailable:",
			JSON.stringify({
				requestId,
				method: method.toUpperCase(),
				path: redactProxyPath(path),
				durationMs: Math.round(performance.now() - startedAt),
				error: err?.cause?.message || err?.message,
			}),
		);
		throw createError({ statusCode: 502, message: "Backend unavailable" });
	}
});
