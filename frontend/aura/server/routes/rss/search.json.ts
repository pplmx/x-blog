/**
 * Search-result JSON Feed 1.1 route.
 * Proxies the backend `/rss/search.json` endpoint with conditional GET headers.
 */
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/rss/search.json", "application/feed+json"),
);
