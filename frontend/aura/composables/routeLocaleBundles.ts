/**
 * Which route-local locale namespaces a page needs before it renders.
 *
 * Patterns match specifically:
 * - plain paths match exactly (`/admin/posts` never matches `/admin/posts/5`)
 * - `*` suffix matches the path and everything below it (`/admin/*`)
 * - `:param` matches one path segment (`/admin/posts/:id`)
 *
 * Every namespace in `lazyLocaleNamespaces` must be reachable from one of
 * these entries or it would never load in production.
 */
export const routeLocaleBundles: ReadonlyArray<readonly [string, readonly string[]]> = [
	["/admin", ["admin", "admin.dashboard"]],
	["/admin/*", ["admin"]],
	["/admin/login", ["admin.login"]],
	["/admin/content-health", ["admin.contentHealth"]],
	["/admin/posts", ["admin.postsList"]],
	["/admin/posts/:id", ["admin.postEdit"]],
	["/admin/import", ["admin.postImport"]],
	["/admin/translations", ["admin.translations"]],
	["/admin/calendar", ["admin.calendar"]],
	["/admin/comments", ["admin.comments"]],
	["/admin/webmentions", ["admin.webmentions"]],
	["/admin/webmention-outbox", ["admin.webmentionOutbox"]],
	["/admin/categories", ["admin.categories"]],
	["/admin/tags", ["admin.tags"]],
	["/admin/series", ["admin.series"]],
	["/admin/ledger", ["admin.ledger"]],
	["/admin/audit", ["admin.audit"]],
	["/admin/media", ["admin.media"]],
	["/admin/templates", ["admin.templates"]],
	["/admin/users", ["admin.users"]],
	["/admin/redirects", ["admin.redirects"]],
	["/admin/security", ["account"]],
	["/preview/posts/:id", ["admin"]],
	["/account", ["account"]],
	["/account/*", ["account"]],
	["/notifications", ["notifications"]],
	["/history", ["history"]],
	["/search", ["search"]],
	["/bookmarks", ["bookmarks"]],
	["/liked", ["liked"]],
	["/highlights", ["highlights"]],
	["/highlights/:id", ["highlights"]],
	["/follows", ["follows"]],
	["/comments", ["myComments"]],
	["/comments/*", ["myComments"]],
	["/lists", ["readingLists"]],
	["/lists/:id", ["readingLists"]],
	["/year-review", ["yearReview"]],
	["/month-review", ["monthReview"]],
];

function matchesPattern(pattern: string, path: string): boolean {
	if (pattern.endsWith("/*")) {
		const base = pattern.slice(0, -2);
		return path.startsWith(`${base}/`);
	}
	const patternSegments = pattern.split("/").filter(Boolean);
	const pathSegments = path.split("/").filter(Boolean);
	if (patternSegments.length !== pathSegments.length) return false;
	return patternSegments.every(
		(segment, index) => segment.startsWith(":") || segment === pathSegments[index],
	);
}

export function localeBundlesForPath(path: string): string[] {
	const namespaces = routeLocaleBundles
		.filter(([pattern]) => matchesPattern(pattern, path))
		.flatMap(([, namespaces]) => namespaces);
	return [...new Set(namespaces)];
}
