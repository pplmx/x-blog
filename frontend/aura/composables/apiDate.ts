import { localeTag } from "./i18n";

/** The browser's IANA timezone id when available (for local calendar buckets). */
export function browserTimezone(): string | undefined {
	try {
		const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
		return tz && tz !== "systemdefault" ? tz : undefined;
	} catch {
		return undefined;
	}
}

/** Parse API timestamps; zone-less values are UTC (append `Z` before `Date`). */
export function parseApiDate(value: string | number | Date | null | undefined): Date | null {
	if (value === null || value === undefined || value === "") return null;
	if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
	if (typeof value === "number") {
		// Epoch milliseconds (some callers/tests feed Date.UTC(...) directly).
		const d = new Date(value);
		return Number.isNaN(d.getTime()) ? null : d;
	}
	const normalized = /(Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`;
	const d = new Date(normalized);
	return Number.isNaN(d.getTime()) ? null : d;
}

/** Effective publish timestamp: `publish_at` or `created_at`. */
export function effectivePublishTs(post: {
	publish_at?: string | null;
	created_at?: string | null;
}): string {
	return post.publish_at ?? post.created_at ?? "";
}

/** Normalize a naive-UTC wire timestamp to explicit UTC ISO 8601 for machine consumers (JSON-LD/OG). */
export function toIsoUtc(value: string | undefined | null): string | undefined {
	if (!value) return undefined;
	return /(Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`;
}

/**
 * The site's canonical full-date format:
 * `September 22, 2026` / `2026年9月22日` — NOT the bare locale default
 * ("9/22/2026"), which is ambiguous (m/d vs d/m) and differs from the rich
 * form PostCard / the article page / bookmarks already used, so the same post
 * read like a different date depending on the page. Accepts the app locale
 * code ("zh" | "en") like the callers already pass to toLocaleDateString.
 */
export function formatPostDate(
	value: string | number | Date | null | undefined,
	locale: string,
): string {
	return (
		parseApiDate(value)?.toLocaleDateString(localeTag(locale), {
			year: "numeric",
			month: "long",
			day: "numeric",
		}) ?? ""
	);
}

/** Compact date display (`Sep 22, 2026` / `2026年9月22日`); empty/invalid values use the caller's fallback. */
export function formatShortDate(
	value: string | number | Date | null | undefined,
	locale: string,
	fallback = "—",
): string {
	const parsed = parseApiDate(value);
	if (!parsed) return fallback;
	return parsed.toLocaleDateString(localeTag(locale), {
		year: "numeric",
		month: "short",
		day: "numeric",
	});
}

/** Admin timestamp display; empty/invalid values render as an em dash. */
export function formatDateTime(
	value: string | number | Date | null | undefined,
	locale: string,
	options: { seconds?: boolean; month?: "short" | "long"; fallback?: string } = {},
): string {
	const parsed = parseApiDate(value);
	if (!parsed) return options.fallback ?? "—";
	return parsed.toLocaleString(localeTag(locale), {
		year: "numeric",
		month: options.month ?? "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
		...(options.seconds ? { second: "2-digit" } : {}),
	});
}
