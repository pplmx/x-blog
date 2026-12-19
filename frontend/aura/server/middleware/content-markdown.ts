/**
 * Pretty Markdown URLs for public content: GET /posts/{slug}.md and
 * GET /pages/{slug}.md proxy the backend's conditional Markdown endpoints,
 * preserving ETag / 304 / Link / robots headers.
 */
const MARKDOWN_ROUTES = [
	{ prefix: "/posts/", kind: "posts" },
	{ prefix: "/pages/", kind: "pages" },
] as const;

export default defineEventHandler(async (event) => {
	if (getMethod(event) !== "GET") return;
	const path = getRequestURL(event).pathname;
	const route = MARKDOWN_ROUTES.find(
		({ prefix }) => path.startsWith(prefix) && path.endsWith(".md"),
	);
	if (!route) return;
	let slug: string;
	try {
		slug = decodeURIComponent(path.slice(route.prefix.length, -".md".length));
	} catch {
		return;
	}
	if (!slug || slug.includes("/") || slug.includes("\\") || slug.includes("\0")) return;

	const apiUrl =
		process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";
	const ifNoneMatch = getRequestHeader(event, "if-none-match");
	try {
		const response = await $fetch.raw(
			`${apiUrl}/api/${route.kind}/${encodeURIComponent(slug)}/markdown`,
			{
				method: "GET",
				responseType: "text",
				ignoreResponseError: true,
				headers: {
					accept: "text/markdown",
					...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
				},
			},
		);
		setResponseStatus(event, response.status);
		for (const key of ["etag", "cache-control", "content-type", "link", "x-robots-tag"]) {
			const value = response.headers.get(key);
			if (value) setResponseHeader(event, key, value);
		}
		if (response.status === 304) return null;
		return response._data as string;
	} catch (error) {
		console.error("[content-markdown] backend unavailable:", error);
		throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
	}
});
