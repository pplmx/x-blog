/**
 * robots.txt route.
 * Proxies to the backend's `/robots.txt` endpoint.
 */
import { backendTarget } from "~~/server/utils/backendProxy";

export default defineEventHandler(async (event) => {
	// Absolute backend URL from backendTarget(): a relative fallback would make
	// $fetch recurse into the app's own handlers (localFetch) and hang.
	const apiUrl = backendTarget();

	try {
		const robots = await $fetch<string>(`${apiUrl}/robots.txt`, {
			method: "GET",
			headers: { Accept: "text/plain" },
		});

		event.res.setHeader("Content-Type", "text/plain; charset=utf-8");
		return robots;
	} catch (error) {
		console.error("robots.txt proxy error:", error);
		throw createError({
			statusCode: 502,
			statusMessage: "Failed to fetch robots.txt",
		});
	}
});
