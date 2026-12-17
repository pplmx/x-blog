/** Require exactly two safe segments for `/rss/{category|series|authors}/{name}`; blocks path traversal. */

const FEED_KINDS = ["category", "series", "authors"] as const;

/** Whether a scoped-feed catch-all path is an allowed shape: exactly two safe
 *  segments (`<kind>/<name>`, e.g. `category/技术.xml`). */
export function isScopedFeedPath(path: string): boolean {
	const parts = path.split("/");
	if (parts.length !== 2) return false;
	const [kind, name] = parts;
	if (!kind || !name) return false;
	if (kind.includes("..") || name.includes("..") || kind.includes("\\") || name.includes("\\"))
		return false;
	return (FEED_KINDS as readonly string[]).includes(kind);
}
