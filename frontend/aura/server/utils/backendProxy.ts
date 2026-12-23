/**
 * Shared conventions for Nitro routes that proxy the FastAPI backend:
 * backend target resolution, query serialization (arrays preserved), response
 * header filtering/forwarding, and body-limit guards.
 */
import type { H3Event } from "h3";

/** Server-side backend target. NUXT_PROXY_TARGET is server-only; NUXT_API_URL
 *  is a legacy fallback (never point it at a docker-internal host). */
export function backendTarget(): string {
	return process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";
}

export function buildBackendUrl(path: string, query?: Record<string, unknown>): string {
	const qs = new URLSearchParams();
	for (const [key, value] of Object.entries(query ?? {})) {
		if (value === undefined || value === null) continue;
		if (Array.isArray(value)) {
			for (const item of value) {
				if (item !== undefined && item !== null) qs.append(key, String(item));
			}
		} else {
			qs.append(key, String(value));
		}
	}
	const rendered = qs.toString();
	return `${backendTarget()}${path}${rendered ? `?${rendered}` : ""}`;
}

/** Build a backend URL including the inbound request's query string. */
export function backendUrlForEvent(event: H3Event, path: string): string {
	return buildBackendUrl(path, getQuery(event));
}

function headerEntries(headers: unknown): Array<[string, string]> {
	if (typeof headers !== "object" || headers === null) return [];
	if ("entries" in headers && typeof headers.entries === "function") {
		const iterator = Reflect.apply(headers.entries, headers, []) as Iterable<[string, string]>;
		return Array.from(iterator, ([key, value]) => [String(key), String(value)]);
	}
	return Object.entries(headers).map(([key, value]) => [key, String(value)]);
}

/** Read one header from a Headers/Map/plain-record response headers object. */
export function responseHeaderValue(headers: unknown, name: string): string | null {
	if (typeof headers !== "object" || headers === null) return null;
	if ("get" in headers && typeof headers.get === "function") {
		const value = Reflect.apply(headers.get, headers, [name]) as unknown;
		return typeof value === "string" ? value : null;
	}
	const lower = name.toLowerCase();
	for (const [key, value] of headerEntries(headers)) {
		if (key.toLowerCase() === lower) return value;
	}
	return null;
}

const HOP_BY_HOP_HEADERS = [
	"content-encoding",
	"transfer-encoding",
	"connection",
	"content-length",
];

export interface ForwardHeaderOptions {
	/** Only forward these header names (case-insensitive). */
	only?: readonly string[];
	/** Override the hop-by-hop/blocked header list. */
	skip?: readonly string[];
}

/** Copy backend response headers onto the H3 event response. */
export function forwardResponseHeaders(
	event: H3Event,
	headers: unknown,
	options: ForwardHeaderOptions = {},
): void {
	const only = options.only ? new Set(options.only.map((key) => key.toLowerCase())) : null;
	const skip = new Set((options.skip ?? HOP_BY_HOP_HEADERS).map((key) => key.toLowerCase()));
	for (const [key, value] of headerEntries(headers)) {
		const lower = key.toLowerCase();
		if (only && !only.has(lower)) continue;
		if (skip.has(lower)) continue;
		setResponseHeader(event, key, value);
	}
}

/** Pipe a backend web ReadableStream to the client without buffering it.
 *  Response status/headers must already have been forwarded onto the event. */
export function sendStreamedResponse(event: H3Event, response: Response): Promise<void> | void {
	if (!response.body) return;
	return sendStream(event, response.body);
}

/** Reject oversized/chunked bodies before buffering them at the edge. */
export function assertBodyWithinLimit(event: H3Event, maxBytes: number): void {
	const contentLength = getRequestHeader(event, "content-length");
	if (contentLength && Number.parseInt(contentLength, 10) > maxBytes) {
		throw createError({ statusCode: 413, statusMessage: "Request body too large" });
	}
	const headerEncoding = getRequestHeader(event, "transfer-encoding");
	const nodeEncoding = event.node?.req?.headers["transfer-encoding"]?.toString();
	if (
		[headerEncoding, nodeEncoding].some(
			(value) => typeof value === "string" && value.toLowerCase().includes("chunked"),
		)
	) {
		throw createError({ statusCode: 400, statusMessage: "Chunked request bodies not supported" });
	}
}
