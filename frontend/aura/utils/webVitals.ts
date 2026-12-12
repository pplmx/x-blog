/** Core Web Vitals thresholds and beacon payload helpers. */
export type WebVitalName = "LCP" | "INP" | "CLS" | "TTFB";
export type WebVitalRating = "good" | "needs-improvement" | "poor";
export type WebVitalRoute = "home" | "post" | "search" | "admin" | "reader" | "content" | "other";

export interface WebVitalPayload {
	name: WebVitalName;
	value: number;
	rating: WebVitalRating;
	route: WebVitalRoute;
}

/**
 * Bucket a pathname into a small fixed vocabulary. Full URLs and dynamic ids
 * are deliberately excluded so the Prometheus label cardinality stays bounded
 * and no reader-controlled path is retained.
 */
export function webVitalRoute(pathname: string): WebVitalRoute {
	if (pathname === "/") return "home";
	if (pathname.startsWith("/posts/") || pathname.startsWith("/preview/posts/")) return "post";
	if (pathname === "/search" || pathname.startsWith("/search/")) return "search";
	if (pathname === "/admin" || pathname.startsWith("/admin/")) return "admin";
	if (
		[
			"/account",
			"/bookmarks",
			"/history",
			"/notifications",
			"/liked",
			"/highlights",
			"/follows",
			"/comments",
			"/readers",
		].some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))
	)
		return "reader";
	if (
		["/series", "/categories", "/tags", "/authors", "/archive", "/about", "/pages"].some(
			(prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
		)
	)
		return "content";
	return "other";
}

export interface ClsSession {
	value: number;
	session: number;
	first: number;
	last: number;
}

/**
 * Apply one layout shift using the CLS session-window rule (1 s window,
 * 5 s gap), not a sum over the whole page lifetime. ``hadRecentInput`` shifts
 * are excluded by the caller before this is called.
 */
export function updateCls(state: ClsSession, startTime: number, value: number): ClsSession {
	let { session, first, last } = state;
	if (session === 0 || startTime - first > 1_000 || startTime - last > 5_000) {
		session = 0;
		first = startTime;
	}
	session += value;
	last = startTime;
	return { value: Math.max(state.value, session), session, first, last };
}

/**
 * Map a measured value to the standard Core Web Vitals rating.
 *
 * LCP/INP/TTFB are milliseconds; CLS is the unitless layout-shift score.
 */
export function webVitalRating(name: WebVitalName, value: number): WebVitalRating {
	const [good, poor] =
		name === "CLS"
			? [0.1, 0.25]
			: name === "INP"
				? [200, 500]
				: name === "TTFB"
					? [800, 1800]
					: [2500, 4000];
	if (value <= good) return "good";
	if (value <= poor) return "needs-improvement";
	return "poor";
}

export function webVitalPayload(
	name: WebVitalName,
	value: number,
	route: WebVitalRoute = "other",
): WebVitalPayload {
	const safe = Number.isFinite(value) && value >= 0 ? value : 0;
	return { name, value: Math.round(safe * 100) / 100, rating: webVitalRating(name, safe), route };
}
