/**
 * Stream backend feeds, sitemap, and llms.txt through the Nuxt origin while
 * preserving the conditional-GET contract the backend implements (strong
 * ETag, 304 on If-None-Match, Cache-Control, Link). Responses are forwarded as
 * ReadableStreams instead of buffering whole XML/JSON bodies in Nitro.
 */
import type { H3Event } from "h3";

import { backendUrlForEvent, forwardResponseHeaders, sendStreamedResponse } from "./backendProxy";

/** Proxied backend headers the client / feed readers use. */
const FORWARD_HEADERS = [
	"etag",
	"cache-control",
	"content-type",
	"link",
	"x-robots-tag",
	"content-disposition",
	"x-redirect-to",
] as const;

export async function proxyConditionalFeed(
	event: H3Event,
	apiPath: string,
	contentType: string,
): Promise<string | void> {
	const ifNoneMatch = getRequestHeader(event, "if-none-match");

	// Forward the inbound query string, mirroring the API proxy: tags.vue
	// scopes its feed as /rss/feed.xml?tag_id={id} (autodiscovery + subscribe
	// link), so dropping the query here silently served the GLOBAL feed to a
	// reader who subscribed to one tag — the sibling category/series feeds are
	// path-form and proxy correctly, making this the only broken scope on the
	// Nuxt origin. The backend keeps its strong ETag per scoped body.
	const target = backendUrlForEvent(event, apiPath);

	let response: Response;
	try {
		response = await fetch(target, {
			method: "GET",
			headers: {
				accept: contentType,
				// Avoid FastAPI gzip -> undici auto-decompress -> edge re-compress.
				"accept-encoding": "identity",
				...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
			},
		});
	} catch (error) {
		console.error(`feed proxy (${apiPath}) error:`, error);
		throw createError({ statusCode: 502, statusMessage: "Failed to fetch feed" });
	}

	setResponseStatus(event, response.status);
	forwardResponseHeaders(event, response.headers, { only: FORWARD_HEADERS });

	// 304 Not Modified arrives with an empty body; signal a bodyless reply so
	// the browser keeps its cached copy refreshed by the forwarded Cache-Control.
	if (response.status === 304 || response.status === 204) return undefined;
	if (response.status >= 400) {
		// Preserve short error bodies (e.g. 404 unknown scope) verbatim.
		return await response.text();
	}
	if (!response.body) return "";
	await sendStreamedResponse(event, response);
	return undefined;
}
