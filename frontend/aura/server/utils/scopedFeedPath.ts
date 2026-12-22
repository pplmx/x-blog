/**
 * Resolve a scoped-feed catch-all path to its proxied Accept/content type.
 *
 * Allowed shapes (blocks path traversal and arbitrary backend paths):
 * - `{category|series|authors}/{name}` (scoped post feeds)
 * - `posts/{slug}/comments.{xml|json|atom.xml}` (per-post comment feeds)
 */
const FEED_KINDS = ["category", "series", "authors"] as const;

export function scopedFeedContentType(path: string): string | null {
	const parts = path.split("/");
	const safe = parts.every(
		(part) =>
			part.length > 0 && !part.includes("..") && !part.includes("\\") && !part.includes("?"),
	);
	if (!safe) return null;
	if (parts.length === 2) {
		const kind = parts[0] ?? "";
		const name = parts[1] ?? "";
		if (!(FEED_KINDS as readonly string[]).includes(kind)) return null;
		if (name.endsWith(".json")) return "application/feed+json";
		if (name.endsWith(".xml")) return "application/rss+xml";
		return null;
	}
	if (parts.length === 3 && parts[0] === "posts") {
		const slug = parts[1] ?? "";
		const filename = parts[2] ?? "";
		if (!slug) return null;
		if (filename === "comments.xml") return "application/rss+xml";
		if (filename === "comments.json") return "application/feed+json";
		if (filename === "comments.atom.xml") return "application/atom+xml";
	}
	return null;
}

/** Whether a scoped-feed catch-all path is an allowed shape. */
export function isScopedFeedPath(path: string): boolean {
	return scopedFeedContentType(path) !== null;
}
