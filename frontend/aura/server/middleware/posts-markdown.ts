/**
 * Pretty per-post Markdown URLs: GET /posts/{slug}.md proxies the backend's
 * conditional Markdown endpoint, preserving ETag / 304 / Link headers.
 */
export default defineEventHandler(async (event) => {
	if (getMethod(event) !== "GET") return;
	const path = getRequestURL(event).pathname;
	if (!path.startsWith("/posts/") || !path.endsWith(".md")) return;
	let slug: string;
	try {
		slug = decodeURIComponent(path.slice("/posts/".length, -".md".length));
	} catch {
		return;
	}
	if (!slug || slug.includes("/") || slug.includes("\\") || slug.includes("\0")) return;

	const apiUrl =
		process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";
	const ifNoneMatch = getRequestHeader(event, "if-none-match");
	try {
		const response = await $fetch.raw(`${apiUrl}/api/posts/${encodeURIComponent(slug)}/markdown`, {
			method: "GET",
			responseType: "text",
			ignoreResponseError: true,
			headers: {
				accept: "text/markdown",
				...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
			},
		});
		setResponseStatus(event, response.status);
		for (const key of ["etag", "cache-control", "content-type", "link", "x-robots-tag"]) {
			const value = response.headers.get(key);
			if (value) setResponseHeader(event, key, value);
		}
		if (response.status === 304) return null;
		return response._data as string;
	} catch (error) {
		console.error("[posts-markdown] backend unavailable:", error);
		throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
	}
});
