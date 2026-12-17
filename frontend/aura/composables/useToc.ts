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

// Per-document running count so repeated heading text gets GitHub-style -1/-2
// suffixes instead of duplicate id="" anchors (invalid HTML, and every later
// TOC entry would scroll to the FIRST occurrence). Shared with useMarkdown.ts
// so the id the renderer writes into the HTML and the id extractToc derives
// stay in lockstep.
const seenHeadingIds = new Map<string, number>();
// Every id handed out so far. The counter alone is not enough: a literal
// heading "x-1" slugifies to the same id that a duplicate "x" generates
// ("x-1"), so the generated suffix must be checked against assigned ids too.
const assignedHeadingIds = new Set<string>();

/** Reset the duplicate-heading counter at the start of a document. */
export function beginHeadingIds(): void {
	seenHeadingIds.clear();
	assignedHeadingIds.clear();
}

/**
 * Unique per-document heading id for raw heading text.
 *
 * First occurrence of a slug keeps its bare form; repeats get ``-1``, ``-2``,
 * ... in document order (GitHub behavior). A purely-symbol heading that
 * slugifies to "" is left empty (as before) and never collides.
 */
export function uniqueHeadingId(text: string): string {
	const base = slugify(text);
	if (!base) return base;
	let used = seenHeadingIds.get(base) ?? 0;
	let id = used === 0 ? base : `${base}-${used}`;
	// A generated "-N" suffix can equal another heading's literal slug (for
	// example "x", "x", "x-1"). Skip any id already assigned so every heading
	// in the document keeps a unique anchor.
	while (assignedHeadingIds.has(id)) {
		used += 1;
		id = `${base}-${used}`;
	}
	seenHeadingIds.set(base, used + 1);
	assignedHeadingIds.add(id);
	return id;
}

/**
 * Extract TOC items from HTML content.
 * Returns an array of { id, level, text } for each heading found.
 */
export function extractToc(html: string): TocItem[] {
	if (!html) return [];

	// Use a simple regex to find all heading tags. Using String.replace
	// with a callback avoids both manual RegExp.exec loop state and the
	// esbuild 0.28.1 transpilation bug with exec+while patterns.
	// duplicate(-1/-2) suffixing is per-document: reset before walking so a
	// fresh page never inherits counters from the previous post.
	beginHeadingIds();
	const toc: TocItem[] = [];

	html.replace(
		/<h([1-6])[^>]*>(.*?)<\/h([1-6])>/gi,
		(_fullMatch, openLevel: string, rawText: string) => {
			const level = Number.parseInt(openLevel, 10);
			// Strip HTML tags from the heading text
			const text = rawText.replace(/<[^>]+>/g, "").trim();

			if (text) {
				const id = uniqueHeadingId(text);
				toc.push({ id, level, text });
			}
			return _fullMatch;
		},
	);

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
