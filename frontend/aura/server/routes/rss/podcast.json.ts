/**
 * Podcast JSON Feed 1.1 route.
 * Proxies the backend `/rss/podcast.json` feed with conditional GET headers
 * so feed readers can revalidate instead of re-downloading.
 */
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/rss/podcast.json", "application/feed+json"),
);
