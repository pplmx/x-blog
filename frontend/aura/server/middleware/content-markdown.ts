import type { H3Event } from "h3";

/**
 * Pretty Markdown / e-book URLs for public content:
 * GET /posts/{slug}.md, /pages/{slug}.md, /series/{slug}.md and
 * /series/{slug}.epub proxy the backend's conditional export endpoints,
 * preserving ETag / 304 / Content-Disposition / Link / robots headers and the
 * inbound query string (series ?language= filter).
 */
const MARKDOWN_ROUTES = [
	{ prefix: "/posts/", kind: "posts" },
	{ prefix: "/pages/", kind: "pages" },
	{ prefix: "/series/", kind: "series" },
] as const;

function querySuffix(event: H3Event): string {
	const query = getQuery(event);
	const qs = new URLSearchParams();
	for (const [key, value] of Object.entries(query)) {
		if (typeof value === "string") qs.append(key, value);
	}
	const rendered = qs.toString();
	return rendered ? `?${rendered}` : "";
}

export default defineEventHandler(async (event) => {
	if (getMethod(event) !== "GET") return;
	const path = getRequestURL(event).pathname;
	const suffix = querySuffix(event);
	const apiUrl =
		process.env.NUXT_PROXY_TARGET || process.env.NUXT_API_URL || "http://localhost:18888";
	const ifNoneMatch = getRequestHeader(event, "if-none-match");

	// Binary EPUB export needs arrayBuffer handling; keep it ahead of the text
	// Markdown route table (both share the /series/ prefix).
	if (path.startsWith("/series/") && path.endsWith(".epub")) {
		let slug: string;
		try {
			slug = decodeURIComponent(path.slice("/series/".length, -".epub".length));
		} catch {
			return;
		}
		if (!slug || slug.includes("/") || slug.includes("\\") || slug.includes("\0")) return;
		try {
			const response = await $fetch.raw(
				`${apiUrl}/api/series/${encodeURIComponent(slug)}/epub${suffix}`,
				{
					method: "GET",
					responseType: "arrayBuffer",
					ignoreResponseError: true,
					headers: {
						accept: "application/epub+zip",
						...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
					},
				},
			);
			setResponseStatus(event, response.status);
			for (const key of [
				"etag",
				"cache-control",
				"content-type",
				"content-disposition",
				"x-redirect-to",
			]) {
				const value = response.headers.get(key);
				if (value) setResponseHeader(event, key, value);
			}
			if (response.status === 304) return null;
			if (response.status >= 400) return response._data;
			return Buffer.from(response._data as ArrayBuffer);
		} catch (error) {
			console.error("[content-markdown] backend unavailable:", error);
			throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
		}
	}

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
	try {
		const response = await $fetch.raw(
			`${apiUrl}/api/${route.kind}/${encodeURIComponent(slug)}/markdown${suffix}`,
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
		for (const key of [
			"etag",
			"cache-control",
			"content-type",
			"content-disposition",
			"link",
			"x-robots-tag",
			"x-redirect-to",
		]) {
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
