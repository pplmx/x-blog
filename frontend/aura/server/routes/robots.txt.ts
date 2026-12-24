/**
 * robots.txt route.
 * Proxies the backend's `/robots.txt` endpoint and adds an ETag + Cache-Control
 * so repeat crawler fetches can revalidate with a bodyless 304.
 */
import { createHash } from "node:crypto";

import { backendTarget } from "~~/server/utils/backendProxy";

function etagMatches(ifNoneMatch: string | null, etag: string): boolean {
	if (!ifNoneMatch) return false;
	const normalize = (value: string) => value.trim().replace(/^W\//, "");
	const target = normalize(etag);
	return ifNoneMatch.split(",").some((candidate) => {
		const value = candidate.trim();
		return value === "*" || normalize(value) === target;
	});
}

export default defineEventHandler(async (event) => {
	// Absolute backend URL from backendTarget(): a relative fallback would make
	// fetch recurse into the app's own handlers and hang.
	const apiUrl = backendTarget();

	try {
		const response = await fetch(`${apiUrl}/robots.txt`, {
			method: "GET",
			headers: { accept: "text/plain", "accept-encoding": "identity" },
		});
		if (!response.ok) {
			throw new Error(`backend robots.txt returned ${response.status}`);
		}
		const robots = await response.text();
		const etag = `"${createHash("sha256").update(robots).digest("hex").slice(0, 24)}"`;
		setResponseHeader(event, "Content-Type", "text/plain; charset=utf-8");
		setResponseHeader(
			event,
			"Cache-Control",
			response.headers.get("cache-control") ?? "public, max-age=3600",
		);
		setResponseHeader(event, "ETag", etag);
		if (etagMatches(getRequestHeader(event, "if-none-match") ?? null, etag)) {
			setResponseStatus(event, 304);
			return null;
		}
		setResponseStatus(event, 200);
		return robots;
	} catch (error) {
		console.error("robots.txt proxy error:", error);
		throw createError({
			statusCode: 502,
			statusMessage: "Failed to fetch robots.txt",
		});
	}
});
