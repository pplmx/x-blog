/** Proxy an explicitly public reading list's RSS feed with conditional GET. */
import { proxyConditionalFeed } from "../../../../utils/proxyFeed";

export default defineEventHandler((event) => {
	const folderId = getRouterParam(event, "folderId") || "";
	if (!/^\d+$/.test(folderId)) {
		throw createError({ statusCode: 404, statusMessage: "Not found" });
	}
	return proxyConditionalFeed(event, `/rss/lists/${folderId}/feed.xml`, "application/rss+xml");
});
