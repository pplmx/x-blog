/** Pure i18n core (unit-testable, no Nuxt imports): locale bundles are `locales/<locale>/<namespace>.json`, merged by top-level namespace. */
export type Locale = "zh" | "en";

export interface LocaleOption {
	code: Locale;
	/** self name shown in the switcher, e.g. "中文" / "English" */
	native: string;
}

/** BCP-47 tag used by Intl/date/number formatters for an app locale. */
export function localeTag(locale: string): string {
	return locale === "zh" ? "zh-CN" : "en-US";
}

export const locales: LocaleOption[] = [
	{ code: "zh", native: "中文" },
	{ code: "en", native: "English" },
];

export const DEFAULT_LOCALE: Locale = "zh";

/** Admin namespace files, split per admin surface so an admin route loads only
 *  its own dictionary instead of every admin page's strings. */
export const ADMIN_LOCALE_NAMESPACES = [
	"admin",
	"admin.audit",
	"admin.calendar",
	"admin.categories",
	"admin.comments",
	"admin.contentHealth",
	"admin.dashboard",
	"admin.ledger",
	"admin.login",
	"admin.media",
	"admin.postEdit",
	"admin.postImport",
	"admin.postsList",
	"admin.redirects",
	"admin.series",
	"admin.tags",
	"admin.templates",
	"admin.translations",
	"admin.users",
	"admin.webmentionOutbox",
	"admin.webmentions",
] as const;

/** Route-local namespaces: loaded on demand instead of in the entry chunk. */
export const lazyLocaleNamespaces = [
	...ADMIN_LOCALE_NAMESPACES,
	"account",
	"notifications",
	"history",
	"search",
	"bookmarks",
	"liked",
	"highlights",
	"follows",
	"myComments",
	"readingLists",
	"yearReview",
	"monthReview",
] as const;

// Eagerly load the public bundles once (works in Nuxt/Vite SSR + client +
// vitest). Admin/account/page-specific namespaces stay route-local: they are
// fetched by the middleware for the page that needs them, keeping the public
// first-screen entry free of strings only an authenticated/admin route uses.
const bundles = import.meta.glob(
	[
		"../locales/*/**.json",
		"!../locales/*/admin*.json",
		"!../locales/*/account.json",
		"!../locales/*/notifications.json",
		"!../locales/*/history.json",
		"!../locales/*/search.json",
		"!../locales/*/bookmarks.json",
		"!../locales/*/liked.json",
		"!../locales/*/highlights.json",
		"!../locales/*/follows.json",
		"!../locales/*/myComments.json",
		"!../locales/*/readingLists.json",
		"!../locales/*/yearReview.json",
		"!../locales/*/monthReview.json",
	],
	{ eager: true, import: "default" },
) as Record<string, Record<string, Record<string, unknown>>>;

const lazyBundles = import.meta.glob(
	[
		"../locales/*/admin*.json",
		"../locales/*/account.json",
		"../locales/*/notifications.json",
		"../locales/*/history.json",
		"../locales/*/search.json",
		"../locales/*/bookmarks.json",
		"../locales/*/liked.json",
		"../locales/*/highlights.json",
		"../locales/*/follows.json",
		"../locales/*/myComments.json",
		"../locales/*/readingLists.json",
		"../locales/*/yearReview.json",
		"../locales/*/monthReview.json",
	],
	{ import: "default" },
) as Record<string, () => Promise<Record<string, Record<string, unknown>>>>;

const lazyLoads = new Map<string, Promise<void>>();

function lazyNamespace(path: string): string {
	return (
		path
			.split("/")
			.pop()
			?.replace(/\.json$/, "") ?? ""
	);
}

/** Load and merge the requested route-local namespaces for both locales. */
export function loadLocaleBundles(namespaces: readonly string[]): Promise<void> {
	return Promise.all(
		[...new Set(namespaces)].map((namespace) => {
			let loading = lazyLoads.get(namespace);
			if (!loading) {
				loading = (async () => {
					for (const [path, load] of Object.entries(lazyBundles)) {
						if (lazyNamespace(path) !== namespace) continue;
						const data = await load();
						const locale: Locale = path.includes("/locales/zh/") ? "zh" : "en";
						for (const [ns, content] of Object.entries(data)) {
							flatten(ns, content, table[locale]);
						}
					}
				})();
				lazyLoads.set(namespace, loading);
			}
			return loading;
		}),
	).then(() => undefined);
}

/** Test/bootstrap helper: load every admin sub-bundle plus account. Runtime
 *  routes use `routeLocaleBundles` so only the current surface is loaded. */
export function loadAdminLocaleBundles(): Promise<void> {
	return loadLocaleBundles([...ADMIN_LOCALE_NAMESPACES, "account"]);
}

function flatten(prefix: string, obj: Record<string, unknown>, out: Record<string, string>): void {
	for (const [k, v] of Object.entries(obj)) {
		const key = prefix ? `${prefix}.${k}` : k;
		if (v !== null && typeof v === "object") {
			flatten(key, v as Record<string, unknown>, out);
		} else {
			out[key] = String(v);
		}
	}
}

function resolveBundle(locale: Locale): Record<string, string> {
	const out: Record<string, string> = {};
	for (const [path, data] of Object.entries(bundles)) {
		if (!path.includes(`/locales/${locale}/`)) continue;
		for (const [ns, content] of Object.entries(data)) flatten(ns, content, out);
	}
	return out;
}

const table: Record<Locale, Record<string, string>> = {
	zh: resolveBundle("zh"),
	en: resolveBundle("en"),
};

/**
 * Pure translation lookup — interpolates `{param}` placeholders.
 *
 * A numeric `count` selects the `_one` variant when it equals 1 and the locale
 * defines one (English needs it; Chinese does not). Without a variant the base
 * key is used, so existing strings keep working.
 */
export function translate(
	locale: Locale,
	key: string,
	params?: Record<string, string | number>,
): string {
	const singular = params?.count === 1 ? table[locale]?.[`${key}_one`] : undefined;
	const val = singular ?? table[locale]?.[key];
	if (val == null) return key;
	if (!params) return val;
	return val.replace(/\{(\w+)\}/g, (m, p) => (params[p] != null ? String(params[p]) : m));
}

/** All flat keys available for a locale (parity/coverage helper). */
export function getAllKeys(locale: Locale): string[] {
	return Object.keys(table[locale] ?? {});
}

/**
 * Parity check: keys present in `locale` but missing from the other locale.
 * A non-empty result means a half-translated namespace — surfaces in tests.
 */
export function parityGap(locale: Locale): string[] {
	const other: Locale = locale === "zh" ? "en" : "zh";
	const otherIndex: Record<string, true> = Object.fromEntries(
		Object.keys(table[other] ?? {}).map((k) => [k, true]),
	);
	return getAllKeys(locale).filter((k) => !otherIndex[k]);
}

/** Map a browser language string to a supported locale, else default. */
export function detectBrowserLocale(value: string | undefined): Locale {
	if (!value) return DEFAULT_LOCALE;
	return /^zh/i.test(value) ? "zh" : "en";
}
