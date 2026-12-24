import type { H3Event } from "h3";
import {
	assertBodyWithinLimit,
	buildBackendUrl,
	forwardResponseHeaders,
	responseHeaderValue,
	sendStreamedResponse,
} from "~~/server/utils/backendProxy";
import { resolveClientIp } from "~~/server/utils/clientIp";
import { assertSafeProxyPath } from "~~/server/utils/proxyPath";
import { redactProxyPath, resolveRequestId } from "~~/server/utils/requestId";

// Largest legitimate proxied body is a 5MB image upload (backend MAX_SIZE)
// plus multipart framing; anything well above that is an abuse attempt. The
// proxy is the public network edge, so a body this large must be rejected HERE
// — otherwise an attacker can make the frontend buffer an arbitrarily large
// request in memory (readRawBody reads the whole stream) before the backend's
// upload cap ever sees it.
const MAX_PROXY_BODY = 6 * 1024 * 1024; // 6MB
const MEDIA_RESTORE_PATH = "admin/backup/media/restore";
const MAX_MEDIA_ARCHIVE_BODY = 130 * 1024 * 1024; // matches backend 128 MiB + framing
const SLOW_PROXY_MS = 1000;
// Admin downloads whose backend responses can be large (ZIP/CSV streams) are
// proxied byte-for-byte instead of buffering through $fetch.raw. Keep this in
// sync with backend streaming/file download routes.
const STREAMING_API_PATHS = new Set([
	"export/posts.csv",
	"export/newsletter.csv",
	"export/comments.csv",
	"admin/backup",
	"admin/backup/media",
]);

export default defineEventHandler(async (event) => {
	const path = assertSafeProxyPath(
		getRouterParam(event, "path") || "",
		"/api/",
		"Invalid API path",
	);
	const contextRequestId = (event.context as { requestId?: string } | undefined)?.requestId;
	const headerRequestId = getRequestHeader(event, "x-request-id");
	const requestId = resolveRequestId(
		contextRequestId ?? (typeof headerRequestId === "string" ? headerRequestId : undefined),
	);
	const startedAt = performance.now();
	setResponseHeader(event, "X-Request-ID", requestId);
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
	// Identity upstream: backend gzip for proxied responses would only be
	// decompressed by fetch and re-compressed (or left uncompressed) at the edge.
	for (const key of Object.keys(headers)) {
		if (key.toLowerCase() === "accept-encoding") delete headers[key];
	}
	headers["accept-encoding"] = "identity";

	/** Copy backend headers while letting h3/nitro own framing + request id.
	 *  Streamed downloads keep content-length unless the body was encoded. */
	function forwardHeaders(
		event: H3Event,
		responseHeaders: unknown,
		options: { streaming?: boolean } = {},
	): void {
		const skip = ["content-encoding", "transfer-encoding", "connection", "x-request-id"];
		const encoded = responseHeaderValue(responseHeaders, "content-encoding") !== null;
		if (!options.streaming || encoded) skip.push("content-length");
		forwardResponseHeaders(event, responseHeaders, { skip });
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

	if (STREAMING_API_PATHS.has(path) && (method === "get" || method === "head")) {
		try {
			const response = await fetch(url, {
				method: method.toUpperCase(),
				headers,
			});
			setResponseStatus(event, response.status);
			forwardHeaders(event, response.headers, { streaming: true });
			logSlowProxyRequest(response.status);
			if (
				method === "head" ||
				response.status === 204 ||
				response.status === 304 ||
				!response.body
			) {
				return;
			}
			return sendStreamedResponse(event, response);
		} catch (err: any) {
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
	}

	// Pass bodies through as raw Buffers: h3's readBody breaks form POSTs and
	// string-decodes corrupt binary uploads.
	let body: Buffer | undefined;
	if (method !== "get" && method !== "head" && getRequestHeader(event, "content-type") !== null) {
		const maxBody = path === MEDIA_RESTORE_PATH ? MAX_MEDIA_ARCHIVE_BODY : MAX_PROXY_BODY;
		assertBodyWithinLimit(event, maxBody);
		body = await readRawBody(event, false);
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
