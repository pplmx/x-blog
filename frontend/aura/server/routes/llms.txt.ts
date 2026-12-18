/**
 * llms.txt proxy: forwards conditional headers and the backend's ETag /
 * Cache-Control so agents can revalidate the curated site index.
 */
import { proxyConditionalFeed } from "../utils/proxyFeed";

export default defineEventHandler((event) =>
	proxyConditionalFeed(event, "/llms.txt", "text/markdown"),
);
