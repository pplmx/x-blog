/**
 * Podcast RSS 2.0 route.
 * Proxies the backend's `/rss/podcast.xml` feed with conditional GET headers
 * forwarded so podcast clients can revalidate instead of re-downloading.
 */
import { proxyConditionalFeed } from "../../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/rss/podcast.xml", "application/rss+xml"),
);
