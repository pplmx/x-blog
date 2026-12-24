/**
 * Static file proxy server route.
 *
 * Proxies /static/* requests to the backend, enabling uploaded images
 * (e.g. /static/uploads/2024/07/image.jpg) to resolve through the Nuxt
 * frontend without CORS issues.
 *
 * Security: the path is validated to stay inside /static/ (no `..` segments,
 * no absolute URLs), and only cache-related headers are forwarded — the admin
 * Authorization header must never leak to this unauthenticated proxy.
 */

import {
	buildBackendUrl,
	forwardResponseHeaders,
	responseHeaderValue,
	sendStreamedResponse,
} from "~~/server/utils/backendProxy";
import { assertSafeProxyPath } from "~~/server/utils/proxyPath";

// Headers that are safe to forward to the backend's static file handler
const FORWARD_HEADERS = new Set([
	"accept",
	"cache-control",
	"if-modified-since",
	"if-none-match",
	"range",
]);

export default defineEventHandler(async (event) => {
	const path = assertSafeProxyPath(
		getRouterParam(event, "path") || "",
		"/static/",
		"Invalid static path",
	);

	const url = buildBackendUrl(`/static/${path}`);

	// Forward only cache-related headers (no cookies, no authorization)
	const headers: Record<string, string> = {};
	for (const [key, value] of Object.entries(getHeaders(event))) {
		if (FORWARD_HEADERS.has(key.toLowerCase())) {
			headers[key] = value as string;
		}
	}
	// Ask for an identity body; the stream is forwarded untouched (avoiding
	// decompress-then-recompress at this hop).
	headers["accept-encoding"] = "identity";

	try {
		const response = await fetch(url, {
			method: "GET",
			headers,
		});

		setResponseStatus(event, response.status);
		const encoded = responseHeaderValue(response.headers, "content-encoding") !== null;
		forwardResponseHeaders(event, response.headers, {
			skip: [
				"content-encoding",
				"transfer-encoding",
				"connection",
				...(encoded ? ["content-length"] : []),
			],
		});
		if (response.status === 204 || response.status === 304 || !response.body) return;
		// Stream the file (and 206 Range slices) straight through instead of
		// buffering a potentially multi-megabyte image in the Nuxt process.
		return sendStreamedResponse(event, response);
	} catch {
		throw createError({ statusCode: 502, message: "Backend unavailable" });
	}
});
