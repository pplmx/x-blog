/**
 * Proxy a backend feed/sitemap endpoint to the client while preserving the
 * conditional-GET contract the backend already implements (strong ETag, 304 on
 * If-None-Match, Cache-Control — rss.py routers/conditional.py
 *). The earlier `$fetch<string>` proxies dropped those headers, so
 * feed readers hitting the Nuxt edge could never revalidate and re-downloaded
 * the body on every poll; this restores 200 -> 304 through the Nuxt origin.
 */
import type { H3Event } from "h3";

import { backendUrlForEvent, forwardResponseHeaders } from "./backendProxy";

/** Proxied backend headers the client / feed readers use. */
const FORWARD_HEADERS = ["etag", "cache-control", "content-type", "link", "x-robots-tag"] as const;

interface FeedResponse {
	status: number;
	headers: unknown;
	_data?: string;
}

function responseFromFetchError(error: unknown): FeedResponse | undefined {
	if (typeof error !== "object" || error === null || !("response" in error)) return undefined;
	const response = error.response;
	if (
		typeof response !== "object" ||
		response === null ||
		!("status" in response) ||
		!("headers" in response) ||
		typeof response.status !== "number"
	) {
		return undefined;
	}
	const data =
		"_data" in response && typeof response._data === "string" ? response._data : undefined;
	return { status: response.status, headers: response.headers, _data: data };
}

export async function proxyConditionalFeed(
	event: H3Event,
	apiPath: string,
	contentType: string,
): Promise<string | undefined> {
	const ifNoneMatch = getRequestHeader(event, "if-none-match");

	// Forward the inbound query string, mirroring the API proxy: tags.vue
	// scopes its feed as /rss/feed.xml?tag_id={id} (autodiscovery + subscribe
	// link), so dropping the query here silently served the GLOBAL feed to a
	// reader who subscribed to one tag — the sibling category/series feeds are
	// path-form and proxy correctly, making this the only broken scope on the
	// Nuxt origin. The backend keeps its strong ETag per
	// scoped body, so 304 revalidation stays correct across scopes.
	const target = backendUrlForEvent(event, apiPath);

	// $fetch here is the nitro auto-import (a free global; the vitest spec
	// stubs it). Only status/headers/_data are consumed below.
	let response: FeedResponse;
	try {
		response = await $fetch.raw(target, {
			method: "GET",
			responseType: "text",
			headers: {
				accept: contentType,
				...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
			},
		});
	} catch (error: unknown) {
		const backendResponse = responseFromFetchError(error);
		if (backendResponse) {
			// Backend returned a non-2xx response (e.g. 404 for an unknown
			// scope): surface its status/headers/body unchanged rather than
			// masking a client error as a gateway failure.
			response = backendResponse;
		} else {
			console.error(`feed proxy (${apiPath}) error:`, error);
			throw createError({ statusCode: 502, statusMessage: "Failed to fetch feed" });
		}
	}

	setResponseStatus(event, response.status);
	forwardResponseHeaders(event, response.headers, { only: FORWARD_HEADERS });

	// 304 Not Modified arrives with an empty body; signal a bodyless reply so
	// the browser keeps its cached copy refreshed by the forwarded Cache-Control.
	if (response.status === 304) return;
	return response._data;
}
