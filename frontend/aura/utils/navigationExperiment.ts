/**
 * Speculation Rules for the navigation experiment.
 *
 * Only allowlisted public content links are candidates; private/admin/auth/
 * search/preview/API paths are explicitly excluded as defense in depth.
 * Moderate eagerness prerenders after hover/intent instead of eagerly fetching
 * every visible link.
 */
export const NAVIGATION_PRERENDER_PATTERNS = [
	"/",
	"/posts/*",
	"/series/*",
	"/pages/*",
	"/archive",
	"/categories/*",
	"/tags/*",
	"/authors/*",
] as const;

export const NAVIGATION_EXCLUDED_PATTERNS = [
	"/admin",
	"/admin/*",
	"/account",
	"/account/*",
	"/login",
	"/login/*",
	"/search",
	"/search/*",
	"/preview",
	"/preview/*",
	"/api/*",
] as const;

export function buildSpeculationRules(): { prerender: Array<Record<string, unknown>> } {
	return {
		prerender: [
			{
				where: {
					and: [
						{
							or: NAVIGATION_PRERENDER_PATTERNS.map((pattern) => ({ href_matches: pattern })),
						},
						...NAVIGATION_EXCLUDED_PATTERNS.map((pattern) => ({
							not: { href_matches: pattern },
						})),
					],
				},
				eagerness: "moderate",
			},
		],
	};
}
