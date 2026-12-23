/**
 * Search-result RSS 2.0 feed route.
 * Proxies the backend `/rss/search.xml` endpoint with conditional GET headers.
 */
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/rss/search.xml", "application/rss+xml"),
);
