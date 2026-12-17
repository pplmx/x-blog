/** Proxy scoped `/rss/{category|series|authors}/...` feeds with the same conditional-GET contract as unscoped feeds. */

import { isScopedFeedPath } from "../../utils/scopedFeedPath";
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) => {
	const path = getRouterParam(event, "path") || "";
	if (!isScopedFeedPath(path)) {
		throw createError({ statusCode: 404, statusMessage: "Not found" });
	}
	return proxyConditionalFeed(event, `/rss/${path}`, "application/rss+xml");
});
