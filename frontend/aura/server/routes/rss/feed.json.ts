/**
 * JSON Feed 1.1 route.
 * Proxies to the backend's `/rss/feed.json` endpoint, forwarding ETag /
 * Cache-Control and honoring If-None-Match (304) for reader revalidation.
 */
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/rss/feed.json", "application/feed+json"),
);
