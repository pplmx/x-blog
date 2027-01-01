import { computed } from "vue";

/** Extract a heading TOC from rendered HTML; heading ids match `slugify`. */

export interface TocItem {
	id: string;
	level: number;
	text: string;
}

/** URL-safe heading id shared with `useMarkdown.ts`; preserves CJK/accented letters. */
export function slugify(text: string): string {
	return (
		text
			.toLowerCase()
			.trim()
			.replace(/[\s_]+/g, "-")
			// Keep any Unicode letter/number (incl. CJK) plus hyphen; drop
			// symbols/punctuation (`,.?!#%` etc). The `u` flag enables
			// \p{L}/\p{N}. Trailing.replace yields "" only for pure-symbol text.
			.replace(/[^\p{L}\p{N}-]+/gu, "")
			.replace(/-+/g, "-")
			.replace(/^-|-$/g, "") || ""
	);
}

/**
 * Per-document heading id allocator. Held by each conversion call so two
 * MarkdownContent instances (the bilingual view) never share counters, and
 * SSR requests cannot race on module-global state.
 */
export interface HeadingIdAllocator {
	/** Document namespace shared by headings and footnotes. */
	prefix: string;
	/** Unique id for a heading's text (slugified, with `-1`/`-2` repeats). */
	forText(text: string): string;
	/** Preserve an explicit id, suffixing only on an actual collision. */
	claim(explicitId: string): string;
}

export function createHeadingIdAllocator(prefix = ""): HeadingIdAllocator {
	const used = new Set<string>();
	function unique(base: string): string {
		let candidate = base;
		let suffix = 1;
		while (used.has(candidate)) {
			candidate = `${base}-${suffix}`;
			suffix += 1;
		}
		used.add(candidate);
		return candidate;
	}
	return {
		prefix,
		forText(text: string): string {
			const base = slugify(text);
			if (!base) return "";
			return unique(`${prefix}${base}`);
		},
		claim(explicitId: string): string {
			const trimmed = explicitId.trim();
			if (!trimmed) return "";
			return unique(`${prefix}${trimmed}`);
		},
	};
}

const HEADING_RE = /<h([1-6])\b([^>]*)>([\s\S]*?)<\/h\1\s*>/gi;
const ID_ATTR_RE = /\bid\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/i;

function decodeHtmlEntities(value: string): string {
	const named: Record<string, string> = {
		amp: "&",
		lt: "<",
		gt: ">",
		quot: '"',
		apos: "'",
	};
	return value
		.replace(/&#(x?)([0-9a-f]+);/gi, (_m, hex: string, code: string) => {
			const point = Number.parseInt(code, hex ? 16 : 10);
			try {
				return String.fromCodePoint(point);
			} catch {
				return _m;
			}
		})
		.replace(/&([a-z]+);/gi, (match, name: string) => named[name.toLowerCase()] ?? match);
}

function headingText(inner: string): string {
	return decodeHtmlEntities(inner.replace(/<[^>]*>/g, "")).trim();
}

function explicitHeadingId(attrs: string): string | null {
	const match = ID_ATTR_RE.exec(attrs);
	if (!match) return null;
	return match[1] ?? match[2] ?? match[3] ?? "";
}

function escapeAttr(value: string): string {
	return value
		.replace(/&/g, "&amp;")
		.replace(/"/g, "&quot;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;");
}

function setHeadingId(attrs: string, id: string): string {
	const escaped = escapeAttr(id);
	if (ID_ATTR_RE.test(attrs)) {
		return attrs.replace(ID_ATTR_RE, `id="${escaped}"`);
	}
	return `${attrs} id="${escaped}"`;
}

/**
 * Assign ids to every heading in an HTML fragment using the document's
 * allocator. Covers both Markdown-rendered headings and raw HTML headings;
 * explicit ids are preserved (and namespaced only by the allocator prefix).
 */
export function normalizeHeadingIds(html: string, allocator: HeadingIdAllocator): string {
	if (!/<h[1-6]\b/i.test(html)) return html;
	return html.replace(HEADING_RE, (match, level: string, attrs: string, inner: string) => {
		const text = headingText(inner);
		if (!text) return match;
		const existing = explicitHeadingId(attrs);
		const id = existing ? allocator.claim(existing) : allocator.forText(text);
		if (!id) return match;
		return `<h${level}${setHeadingId(attrs, id)}>${inner}</h${level}>`;
	});
}

/**
 * Extract TOC items from HTML content.
 * Returns an array of { id, level, text } for each heading found.
 *
 * Uses each heading's already-emitted id when present (raw HTML headings,
 * Markdown renderer output) and only derives one for bare headings, so TOC
 * links always target a real element id.
 */
export function extractToc(html: string): TocItem[] {
	if (!html) return [];

	const allocator = createHeadingIdAllocator();
	const toc: TocItem[] = [];

	html.replace(HEADING_RE, (_fullMatch, openLevel: string, attrs: string, rawText: string) => {
		const level = Number.parseInt(openLevel, 10);
		// Strip HTML tags from the heading text
		const text = headingText(rawText);

		if (text) {
			const existing = explicitHeadingId(attrs);
			const id = existing ? allocator.claim(existing) : allocator.forText(text);
			if (id) toc.push({ id, level, text });
		}
		return _fullMatch;
	});

	return toc;
}

/**
 * Composable that returns TOC items for the given HTML content.
 * @param html The HTML content string (reactive ref or plain string)
 *
 * The ref is read INSIDE the computed, not captured at call time: post content
 * usually arrives via useFetch after setup, and a snapshot (`html.value` read
 * once) would freeze the TOC on the initial empty value forever.
 */
export function useToc(html: string | { value: string }) {
	const toc = computed(() => extractToc(typeof html === "string" ? html : html.value));
	return { toc };
}
