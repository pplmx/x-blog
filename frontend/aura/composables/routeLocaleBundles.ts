/**
 * Which route-local locale namespaces a page needs before it renders.
 *
 * Paths are matched on segment boundaries (`/accounting` is not `/account`),
 * and every namespace in `lazyLocaleNamespaces` must be reachable from one of
 * these entries or it would never load in production.
 */
export const routeLocaleBundles: ReadonlyArray<readonly [string, readonly string[]]> = [
	["/admin", ["admin", "account"]],
	["/account", ["account"]],
	["/notifications", ["notifications"]],
	["/history", ["history"]],
	["/search", ["search"]],
	["/bookmarks", ["bookmarks"]],
	["/liked", ["liked"]],
	["/highlights", ["highlights"]],
	["/follows", ["follows"]],
	["/comments", ["myComments"]],
	["/lists", ["readingLists"]],
	["/year-review", ["yearReview"]],
	["/month-review", ["monthReview"]],
];

export function localeBundlesForPath(path: string): string[] {
	return routeLocaleBundles
		.filter(([prefix]) => path === prefix || path.startsWith(`${prefix}/`))
		.flatMap(([, namespaces]) => namespaces);
}
