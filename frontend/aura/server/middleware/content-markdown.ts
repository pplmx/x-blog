import {
	backendUrlForEvent,
	forwardResponseHeaders,
	sendStreamedResponse,
} from "~~/server/utils/backendProxy";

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

export default defineEventHandler(async (event) => {
	if (getMethod(event) !== "GET") return;
	const path = getRequestURL(event).pathname;
	const ifNoneMatch = getRequestHeader(event, "if-none-match");

	// Binary EPUB export is streamed straight through; keep it ahead of the text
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
			const response = await fetch(
				backendUrlForEvent(event, `/api/series/${encodeURIComponent(slug)}/epub`),
				{
					method: "GET",
					headers: {
						accept: "application/epub+zip",
						"accept-encoding": "identity",
						...(ifNoneMatch ? { "if-none-match": ifNoneMatch } : {}),
					},
				},
			);
			setResponseStatus(event, response.status);
			forwardResponseHeaders(event, response.headers, {
				only: ["etag", "cache-control", "content-type", "content-disposition", "x-redirect-to"],
			});
			if (response.status === 304 || response.status === 204) return null;
			if (response.status >= 400) return await response.text();
			if (!response.body) return null;
			await sendStreamedResponse(event, response);
			return undefined;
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
			backendUrlForEvent(event, `/api/${route.kind}/${encodeURIComponent(slug)}/markdown`),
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
		forwardResponseHeaders(event, response.headers, {
			only: [
				"etag",
				"cache-control",
				"content-type",
				"content-disposition",
				"link",
				"x-robots-tag",
				"x-redirect-to",
			],
		});
		if (response.status === 304) return null;
		return response._data as string;
	} catch (error) {
		console.error("[content-markdown] backend unavailable:", error);
		throw createError({ statusCode: 502, statusMessage: "Backend unavailable" });
	}
});
