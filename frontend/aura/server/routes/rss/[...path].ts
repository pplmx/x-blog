/** Proxy scoped post/comment feeds with the same conditional-GET contract as unscoped feeds. */

import { scopedFeedContentType } from "../../utils/scopedFeedPath";
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) => {
	const path = getRouterParam(event, "path") || "";
	const contentType = scopedFeedContentType(path);
	if (!contentType) {
		throw createError({ statusCode: 404, statusMessage: "Not found" });
	}
	return proxyConditionalFeed(event, `/rss/${path}`, contentType);
});
