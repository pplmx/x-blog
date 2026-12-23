import type { H3Event } from "h3";
import {
	assertBodyWithinLimit,
	buildBackendUrl,
	forwardResponseHeaders,
} from "~~/server/utils/backendProxy";
import { resolveClientIp } from "~~/server/utils/clientIp";
import { redactProxyPath, resolveRequestId } from "~~/server/utils/requestId";

// Largest legitimate proxied body is a 5MB image upload (backend MAX_SIZE)
// plus multipart framing; anything well above that is an abuse attempt. The
// proxy is the public network edge, so a body this large must be rejected HERE
// — otherwise an attacker can make the frontend buffer an arbitrarily large
// request in memory (readRawBody reads the whole stream) before the backend's
// upload cap ever sees it.
const MAX_PROXY_BODY = 6 * 1024 * 1024; // 6MB
const SLOW_PROXY_MS = 1000;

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
	const url = buildBackendUrl(`/api/${path}`, getQuery(event));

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
		assertBodyWithinLimit(event, MAX_PROXY_BODY);
		body = await readRawBody(event, false);
	}

	/** Copy backend headers while letting h3/nitro own framing + request id. */
	function forwardHeaders(event: H3Event, responseHeaders: unknown): void {
		forwardResponseHeaders(event, responseHeaders, {
			skip: [
				"content-encoding",
				"transfer-encoding",
				"connection",
				"content-length",
				"x-request-id",
			],
		});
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
