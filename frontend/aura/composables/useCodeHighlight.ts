/**
 * Code block syntax highlighting (lazy-loaded, client-only).
 *
 * The actual grammars live in codeHighlightLanguages.ts and are dynamically
 * imported only when a code block approaches the viewport. Unknown languages
 * fall back to escaped plain text, never raw input.
 */

import type { HLJSApi } from "highlight.js";

export type Highlighter = HLJSApi;

let highlighterPromise: Promise<Highlighter | null> | null = null;

// Static helper exported so the component's SSR/fallback rendering can escape
// plain text with the same escaping highlight.js uses on source.
export function escapeHtml(code: string): string {
	return code
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;")
		.replace(/'/g, "&#39;");
}

/** Load the grammar chunk once across all component instances. */
export async function loadHighlighter(): Promise<Highlighter | null> {
	if (!highlighterPromise) {
		highlighterPromise = import("./codeHighlightLanguages")
			.then(({ default: hljs }) => hljs)
			.catch(() => null);
	}
	return highlighterPromise;
}

/** Languages with no useful grammar — render as plain text. */
const PLAIN_LANGS: Record<string, true> = {
	"": true,
	text: true,
	plaintext: true,
	txt: true,
	plain: true,
	none: true,
};

/** Tokenize comment/preview code blocks under `root`, importing highlight.js
 * only when at least one block is actually present. */
export async function highlightElementCodeBlocks(
	root: ParentNode | null | undefined,
): Promise<void> {
	if (!root) return;
	const blocks = root.querySelectorAll<HTMLElement>(".comment-body pre code");
	if (blocks.length === 0) return;
	const h = await loadHighlighter();
	if (!h) return;
	if (root instanceof Node && !root.isConnected && !root.parentNode) return;
	for (const el of blocks) {
		const lang = (el.className.match(/language-([\w-]+)/)?.[1] ?? "").trim();
		el.innerHTML = highlightCode(h, lang, el.textContent ?? "");
	}
}

/**
 * Return safe highlight HTML for `code` in `lang`. Falls back to
 * HTML-escaped plain text for plaintext/unknown languages and for any
 * highlight.js failure. Never returns unescaped input.
 */
export function highlightCode(h: Highlighter | null, lang: string, code: string): string {
	const normalized = (lang || "text").trim().toLowerCase();
	if (!h || PLAIN_LANGS[normalized]) {
		return escapeHtml(code);
	}
	try {
		return h.highlight(code, { language: normalized, ignoreIllegals: true }).value;
	} catch {
		return escapeHtml(code);
	}
}
