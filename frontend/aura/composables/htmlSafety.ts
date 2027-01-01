/** Parser-allowlist HTML sanitization and URL guards shared by SSR and client.
 *
 * Kept free of `marked` / DOMPurify so non-Markdown surfaces (search results,
 * comments, feed previews) do not pull the Markdown renderer into their chunk.
 * The actual runtime sanitizer is installed once by the Nitro plugin (SSR) or
 * the client sanitizer plugin (`sanitize-html` / DOMPurify respectively).
 */

import { getHtmlSanitizer } from "./htmlSanitizer";

const ALLOWED_SCHEMES = ["https:", "http:", "mailto:"];

/** URL-typed attribute schemes no sanitizer may ever pass through. */
const UNSAFE_URL_SCHEMES = /^(javascript|vbscript|data):/i;

/**
 * Decode the character references an HTML parser would decode before a
 * browser reads an attribute value. Numeric references can spell any ASCII
 * letter (``&#106;avascript:``), and ``&colon;``/``&Tab;``/``&NewLine;``
 * cover the separators URL parsing ignores.
 */
function decodeUrlCharRefs(value: string): string {
	const decodeCodePoint = (codePoint: number): string => {
		if (!Number.isFinite(codePoint) || codePoint <= 0 || codePoint > 0x10ffff) return "\ufffd";
		if (codePoint >= 0xd800 && codePoint <= 0xdfff) return "\ufffd";
		return String.fromCodePoint(codePoint);
	};
	return value.replace(
		/&(?:#(\d+)|#x([0-9a-f]+)|(colon|tab|newline|nbsp));?/gi,
		(_match, decimal: string | undefined, hex: string | undefined, named: string | undefined) => {
			if (decimal !== undefined) return decodeCodePoint(Number(decimal));
			if (hex !== undefined) return decodeCodePoint(Number.parseInt(hex, 16));
			switch (named?.toLowerCase()) {
				case "colon":
					return ":";
				case "tab":
					return "\t";
				case "newline":
					return "\n";
				case "nbsp":
					return "\u00a0";
				default:
					return _match;
			}
		},
	);
}

/**
 * URL parsing strips ASCII tab/newline anywhere and leading control/space
 * characters before reading the scheme. Apply the same normalisation before
 * testing, so ``java&#9;script:`` cannot slip past as a "relative" URL.
 */
function normalizeUrlForScheme(value: string): string {
	const decoded = decodeUrlCharRefs(value).replace(/[\t\n\r]/g, "");
	let start = 0;
	while (start < decoded.length && decoded.charCodeAt(start) <= 0x20) start += 1;
	return decoded.slice(start);
}

/** Whether a browser would parse this value as a scriptable URL scheme. */
function isUnsafeUrl(value: string): boolean {
	return UNSAFE_URL_SCHEMES.test(normalizeUrlForScheme(value));
}

export function sanitizeUrl(href: string, hostname = ""): string {
	if (!href) return "#";
	// An entity-encoded or control-split scheme is decoded by the HTML parser
	// before the browser reads it, so reject it before treating the value as a
	// relative URL. This closes ``java&#9;script:`` and ``&#106;avascript:``.
	if (isUnsafeUrl(href)) return "#";
	const decoded = normalizeUrlForScheme(href);
	// Relative URLs without a scheme are passed through (same-origin).
	// Absolute URLs are whitelisted by scheme and hostname.
	try {
		if (!decoded.match(/^[a-z][a-z0-9+.-]*:/i)) {
			return href;
		}
		const url = new URL(decoded);
		if (!ALLOWED_SCHEMES.includes(url.protocol)) return "#";
		if (hostname && url.hostname !== hostname) return "#";
		return url.href;
	} catch {
		return "#";
	}
}

/**
 * Empty out href/src/action/xlink:href attributes whose value starts with an
 * unsafe scheme (``javascript:``, ``vbscript:``, ``data:``). Runs ALWAYS as a
 * second line of defence after the parser allowlist.
 */
export function stripUnsafeUrlAttrs(html: string): string {
	return html.replace(
		/\s(href|src|action|xlink:href)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi,
		(match, attr: string, value: string) => {
			const raw = value.replace(/^["']|["']$/g, "").trim();
			return isUnsafeUrl(raw) ? ` ${attr}=""` : match;
		},
	);
}

/** Read a quoted attribute value (double or single quotes) from a tag's attrs. */
function attrValue(attrs: string, name: string): string | null {
	const m = attrs.match(new RegExp(`\\b${name}\\s*=\\s*("([^"]*)"|'([^']*)')`, "i"));
	return m ? (m[2] ?? m[3] ?? "") : null;
}

/** Add safe external-link attributes and empty `alt` on images; never rewrites URLs. */
export function addSafeLinkAttrs(html: string): string {
	return html
		.replace(/<a\b([^>]*)>/gi, (match, attrs: string) => {
			const href = attrValue(attrs, "href");
			if (!href || !/^https?:\/\//i.test(href)) return match;
			const target = attrValue(attrs, "target");
			// Explicit non-blank targets stay untouched; missing or _blank links
			// open in a new tab and must never leak the opener/referrer.
			if (target !== null && !/^\s*_blank\s*$/i.test(target)) return match;
			const tokens = new Set((attrValue(attrs, "rel") ?? "").split(/\s+/).filter(Boolean));
			tokens.add("noopener");
			tokens.add("noreferrer");
			const needsTarget = target === null;
			const strippedAttrs = /\brel\s*=/i.test(attrs)
				? attrs.replace(/\s*\brel\s*=\s*("[^"]*"|'[^']*')/i, "")
				: attrs;
			const targetAttr = needsTarget ? ' target="_blank"' : "";
			return `<a${strippedAttrs}${targetAttr} rel="${[...tokens].join(" ")}">`;
		})
		.replace(/<img\b([^>]*)>/gi, (match, attrs: string) => {
			if (/\balt\s*=/i.test(attrs)) return match;
			return `<img${attrs} alt="">`;
		});
}

/**
 * Allowlist sanitizer for BOTH SSR (installed by the Nitro plugin using
 * sanitize-html) and the client (installed by the client sanitizer plugin
 * using DOMPurify). The HTML is parsed and re-serialized from the allowlist, so
 * malformed end tags, SVG/MathML tricks, event handlers, unsafe URL schemes and
 * script/style content cannot survive. Fail closed if no runtime sanitizer is
 * installed.
 */
export function sanitizeHtml(html: string): string {
	const sanitizer = getHtmlSanitizer();
	if (!sanitizer) return "";
	let cleaned = "";
	try {
		cleaned = sanitizer(html);
	} catch {
		return "";
	}
	return addSafeLinkAttrs(stripUnsafeUrlAttrs(cleaned));
}
