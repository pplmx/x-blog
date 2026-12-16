/**
 * Markdown content processing composable for Nuxt.
 *
 * Converts any remaining Markdown (headings, lists, tables, bold, etc.) to HTML
 * using the `marked` library before splitting into segments, so that Markdown
 * content stored by the backend renders correctly. Code blocks, images, math,
 * and mermaid blocks are extracted as segments before Markdown conversion so
 * their internal syntax is not affected by the Markdown-to-HTML step.
 *
 * Segments look like:
 *   { type: 'html',   html: '<p>...</p>' }
 *   { type: 'code',   lang: 'ts', code: '...' }
 *   { type: 'mermaid', code: '...' }
 *   { type: 'math',   formula: '...', displayMode: true }
 *   { type: 'image',  src: '...', alt: '...' }
 *
 * Usage:
 *   const { segments } = useMarkdown(postContent);
 */

import type { TokenizerAndRendererExtension, Tokens } from "marked";
import { marked } from "marked";

import { beginHeadingIds, uniqueHeadingId } from "./useToc";

export type Segment =
	| { type: "html"; html: string; key: string }
	| { type: "code"; lang: string; code: string; key: string }
	| { type: "mermaid"; code: string; key: string }
	| { type: "math"; formula: string; displayMode: boolean; key: string }
	| { type: "image"; src: string; alt: string; key: string; width?: number; height?: number };

export interface UseMarkdownResult {
	segments: Segment[];
}

// --- URL Sanitisation (kept inline for SSR friendliness) ---

const ALLOWED_SCHEMES = ["https:", "http:", "mailto:"];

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
		// If the string doesn't look absolute, treat as relative.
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

// --- Placeholder counters (stable across calls for a single content) ---

function makeKey(prefix: string, counter: { v: number }): string {
	counter.v += 1;
	return `${prefix}-${counter.v}`;
}

// --- Regex helpers ---

/** Extracts ```mermaid ... ``` blocks as segments, replacing with placeholder comments. */
function extractMermaid(
	content: string,
	keygen: { v: number },
): { segments: Segment[]; processed: string } {
	const segments: Segment[] = [];
	const processed = content.replace(/```mermaid\s*\n([\s\S]*?)```/g, (_match, code: string) => {
		const key = makeKey("mermaid", keygen);
		segments.push({ type: "mermaid", code: code.trim(), key });
		return `<!--mermaid:${key}-->`;
	});
	return { segments, processed };
}

/**
 * Extracts math formulas ($$...$$ for display mode, $...$ for inline) as segments,
 * replacing with placeholder comments. Must run AFTER code block extraction
 * so that $ characters inside code blocks are not matched as math.
 *
 * The display-mode regex uses [\s\S] instead of . so that $$...$$ spanning
 * multiple lines is correctly matched (.* does not match newlines).
 */
function extractMath(
	content: string,
	keygen: { v: number },
): { segments: Segment[]; processed: string } {
	const segments: Segment[] = [];
	const processed = content.replace(
		/\$\$(\s*[\s\S]*?\s*)\$\$|\$(.*?)\$/g,
		(_match, displayFormula: string | undefined, inlineFormula: string | undefined) => {
			// Keep the raw inline capture: its leading/trailing whitespace is the
			// corruption telltale ("$5 to $" pairs two unrelated dollars across a
			// space), and .trim() below would scrub it away.
			const rawInline = inlineFormula ?? "";
			const formula = (displayFormula ?? inlineFormula ?? "").trim();
			if (!formula) return _match;
			// Guard against prose with dollar signs (prices, shell vars):
			// "原价 $5，现价 $10" must not become math "5，现价", and backtick
			// code/English prose like "`$PATH $HOME`" or "costs $5 to $10" must
			// not become "PATH " / "5 to " (the regex pairs the first two `$`s
			// it finds). First signal: the raw capture is bounded by whitespace
			// — the two `$` were never meant to pair. Second: a real formula
			// starts and ends with a letter, digit, backslash (LaTeX command
			// opener) or a closing brace, so fragments like "5–" (a price
			// range) are not math either.
			if (inlineFormula !== undefined) {
				if (/^\s|\s$/.test(rawInline)) return _match;
				if (!/^[A-Za-z0-9\\]/.test(formula) || !/[A-Za-z0-9\\}]$/.test(formula)) {
					return _match;
				}
				// Reject inline formulas that contain CJK characters outside
				// \text{...} groups (legitimate formulas use \text{中文}).
				const withoutTextGroup = formula.replace(/\\text\{[^}]*\}/g, "");
				// CJK range: 一-鿿 (common) + 㐀-䶿 (extended)
				if (/[一-鿿㐀-䶿]/.test(withoutTextGroup)) return _match;
			}
			const key = makeKey("math", keygen);
			segments.push({
				type: "math",
				formula,
				displayMode: displayFormula !== undefined,
				key,
			});
			return `<!--math:${key}-->`;
		},
	);
	return { segments, processed };
}

/** Extracts generic fenced code blocks (non-mermaid) as segments. */
function extractCodeBlocks(
	content: string,
	keygen: { v: number },
): { segments: Segment[]; processed: string } {
	const segments: Segment[] = [];
	const processed = content.replace(
		/```([^\s`]*)\s*\n([\s\S]*?)```/g,
		(_match, lang: string, code: string) => {
			const key = makeKey("code", keygen);
			segments.push({
				type: "code",
				lang: lang || "text",
				code: code.trim(),
				key,
			});
			return `<!--code:${key}-->`;
		},
	);
	return { segments, processed };
}

/**
 * Extracts images as segments (enables lazy + lightbox rendering):
 * BOTH markdown syntax (`![alt](src)` — how posts are authored) and raw HTML
 * `<img ...>` tags (posts whose content arrives pre-rendered). Markdown images
 * are pre-empted with placeholder comments before `marked` runs, exactly like
 * code fences/math — otherwise marked turns them into an `<img>` inside an
 * HTML chunk where they escape lazy-loading AND the lightbox.
 */
function _dimension(raw: string | null | undefined): number | undefined {
	if (!raw) return undefined;
	const value = Number(raw);
	if (!Number.isFinite(value) || value <= 0 || value > 10_000) return undefined;
	return Math.round(value);
}

/** Parse explicit dimensions from an image URL query (w/h or width/height). */
function imageUrlDimensions(src: string): { width?: number; height?: number } {
	try {
		const url = new URL(src, "https://x-blog.invalid");
		return {
			width: _dimension(url.searchParams.get("w") ?? url.searchParams.get("width")),
			height: _dimension(url.searchParams.get("h") ?? url.searchParams.get("height")),
		};
	} catch {
		return {};
	}
}

// --- Responsive local uploads ---

/**
 * Source sizes for the article reading column (Tailwind max-w-4xl = 896px),
 * leaving a 1rem gutter on each side of narrow viewports.
 */
export const RESPONSIVE_IMAGE_SIZES = "(max-width: 896px) calc(100vw - 2rem), 896px";

const LOCAL_UPLOAD_PATH_RE = /^\/static\/uploads\/\d{4}\/\d{2}\/[0-9a-f-]{36}\.[a-z]+$/;

export interface ImageDerivative {
	url: string;
	format: string;
	width: number;
	height?: number | null;
	size?: number;
}

export interface ImageMetadata {
	url?: string;
	width?: number | null;
	height?: number | null;
	derivatives?: ImageDerivative[] | null;
}

export type ImageMetadataMap = Record<string, ImageMetadata>;

export interface ResponsiveImageSource {
	type: "image/avif" | "image/webp";
	srcset: string;
	sizes: string;
}

export interface ResolvedImage {
	width?: number;
	height?: number;
	sources: ResponsiveImageSource[];
}

function positiveDimension(value: unknown): number | undefined {
	if (value === null || value === undefined || value === "") return undefined;
	const parsed = Number(value);
	if (!Number.isFinite(parsed) || parsed <= 0) return undefined;
	return Math.round(parsed);
}

/** Canonical local upload path (query/hash stripped), or null for anything else. */
export function localUploadPath(src: string): string | null {
	const path = (src.split(/[?#]/, 1)[0] ?? "").trim();
	return LOCAL_UPLOAD_PATH_RE.test(path) ? path : null;
}

/**
 * Map one image segment to responsive sources using backend metadata.
 *
 * External images and local images without metadata return no sources, so the
 * caller keeps the original `<img>` unchanged. Derivatives flagged wider than
 * the original are dropped defensively (uploads should never emit them), and
 * dimensions fall back from authored/URL values to metadata.
 */
export function resolveResponsiveImage(
	src: string,
	dimensions: { width?: number; height?: number } = {},
	metadata?: ImageMetadataMap | null,
): ResolvedImage {
	const explicitWidth = positiveDimension(dimensions.width);
	const explicitHeight = positiveDimension(dimensions.height);
	const path = localUploadPath(src);
	const meta = path && metadata ? (metadata[path] ?? metadata[src]) : undefined;
	const metadataWidth = positiveDimension(meta?.width);
	const metadataHeight = positiveDimension(meta?.height);
	const width = explicitWidth ?? metadataWidth;
	const height = explicitHeight ?? metadataHeight;
	if (!path || !meta?.derivatives?.length) return { width, height, sources: [] };

	const originalWidth = metadataWidth ?? explicitWidth;
	const byFormat = new Map<"avif" | "webp", Map<number, string>>();
	for (const derivative of meta.derivatives) {
		const format = derivative.format?.toLowerCase();
		if (format !== "avif" && format !== "webp") continue;
		const derivativeWidth = positiveDimension(derivative.width);
		if (!derivativeWidth) continue;
		if (originalWidth !== undefined && derivativeWidth > originalWidth) continue;
		const url = sanitizeUrl(derivative.url);
		if (url === "#" || !url.startsWith("/static/uploads/")) continue;
		const formats = byFormat.get(format) ?? new Map<number, string>();
		if (!formats.has(derivativeWidth)) formats.set(derivativeWidth, url);
		byFormat.set(format, formats);
	}

	const sources: ResponsiveImageSource[] = [];
	for (const format of ["avif", "webp"] as const) {
		const entries = [...(byFormat.get(format) ?? new Map<number, string>()).entries()].sort(
			(a, b) => a[0] - b[0],
		);
		if (entries.length === 0) continue;
		sources.push({
			type: `image/${format}`,
			srcset: entries.map(([entryWidth, url]) => `${url} ${entryWidth}w`).join(", "),
			sizes: RESPONSIVE_IMAGE_SIZES,
		});
	}
	return { width, height, sources };
}

function extractImages(
	content: string,
	keygen: { v: number },
): { segments: Segment[]; processed: string } {
	// A <figure> wraps its <img> WITH a <figcaption>: extracting just the <img>
	// would leave an empty box + a detached image + an orphaned caption. Keep
	// figure blocks intact so the image renders inside its caption (plain img,
	// no lazy-load, but correctly associated). Stash + restore via unbreakable
	// markers so their inner <img> also never trips the segment extraction.
	const figures: string[] = [];
	const stashed = content.replace(/<figure\b[^>]*>[\s\S]*?<\/figure>/gi, (fig) => {
		figures.push(fig);
		return `<!--figure:${figures.length - 1}-->`;
	});

	const segments: Segment[] = [];
	// Inline code spans (`` `code` ``) are stashed so a post documenting
	// markdown — `` `![a](/x.png)` `` inside backticks — is never hijacked
	// into a real image. Same rationale as mermaid/code/math running first (a
	// later pass must not mangle their syntax). Restored at the end, before
	// marked runs, so backtick code still renders as code.
	const inlineCodes: string[] = [];
	const codeStashed = stashed.replace(/`+[^`\n]*`+/g, (code) => {
		inlineCodes.push(code);
		return `<!--ic:${inlineCodes.length - 1}-->`;
	});

	// Markdown `![alt](src)` images. LINEAR-time scanning: the alternation
	// either matches a complete image or consumes the `![` prefix via the
	// `[^\]]*` fallback, so a run of unterminated `![` is scanned once rather
	// than once per start position (a quadratic regex on an unbounded post
	// body hangs SSR — this runs on every post render). Balanced inner parens
	// are kept in the src (`path_(x).png`); an optional `(src "title")` is
	// dropped from the URL; a backslash-escaped `\!` stays literal.
	const processed = codeStashed
		.replace(
			/(?<!\\)!\[(?:[^\]]*\]\(((?:[^()\s]|\([^()]*\))*)(?:\s+[^)]*)?\)|[^\]]*)/g,
			(_match, src: string | undefined) => {
				if (src === undefined) return _match; // plain `![` fragment — not an image
				const altStart = _match.indexOf("[") + 1;
				const alt = _match.slice(altStart, _match.indexOf("]", altStart));
				const key = makeKey("image", keygen);
				segments.push({ type: "image", src, alt: alt.trim(), key, ...imageUrlDimensions(src) });
				return `<!--image:${key}-->`;
			},
		)
		.replace(/<img\s+([^>]*?)>/gi, (_match, attrs: string) => {
			const srcMatch = attrs.match(/src\s*=\s*"([^"]*)"/);
			const altMatch = attrs.match(/alt\s*=\s*"([^"]*)"/);
			if (!srcMatch) return _match; // leave intact if no src
			const src = srcMatch[1] ?? "";
			const alt = altMatch ? (altMatch[1] ?? "") : "";
			const widthMatch = attrs.match(/width\s*=\s*"([^"]*)"/);
			const heightMatch = attrs.match(/height\s*=\s*"([^"]*)"/);
			const urlDimensions = imageUrlDimensions(src);
			const key = makeKey("image", keygen);
			segments.push({
				type: "image",
				src,
				alt,
				key,
				...urlDimensions,
				width: _dimension(widthMatch?.[1]) ?? urlDimensions.width,
				height: _dimension(heightMatch?.[1]) ?? urlDimensions.height,
			});
			return `<!--image:${key}-->`;
		})
		.replace(/<!--ic:(\d+)-->/g, (_m, i: string) => inlineCodes[Number(i)] ?? _m)
		.replace(/<!--figure:(\d+)-->/g, (_m, i: string) => figures[Number(i)] ?? "");
	return { segments, processed };
}

// --- DOMPurify (lazy-loaded so SSR doesn't break) ---

let purify: ((html: string) => string) | null = null;

/** URL-typed attribute schemes no sanitizer may ever pass through. */
const UNSAFE_URL_SCHEMES = /^(javascript|vbscript|data):/i;

/**
 * Decode the character references an HTML parser would decode before a
 * browser reads an attribute value. Numeric references can spell any ASCII
 * letter (``&#106;avascript:``), and ``&colon;``/``&Tab;``/``&NewLine;``
 * cover the separators URL parsing ignores. Full named-entity coverage is
 * unnecessary here: only references that can produce a scheme character or
 * scheme-ignored control matter, and numeric references reach all of them.
 */
function decodeUrlCharRefs(value: string): string {
	const decodeCodePoint = (codePoint: number): string => {
		// The HTML parser maps invalid references to U+FFFD; String.fromCodePoint
		// would throw on an out-of-range or surrogate value and make sanitising
		// attacker-controlled markup a crash surface.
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
	// URL parsing trims leading C0 controls and spaces. A loop avoids a
	// control-character regex while matching that behaviour exactly.
	let start = 0;
	while (start < decoded.length && decoded.charCodeAt(start) <= 0x20) start += 1;
	return decoded.slice(start);
}

/** Whether a browser would parse this value as a scriptable URL scheme. */
function isUnsafeUrl(value: string): boolean {
	return UNSAFE_URL_SCHEMES.test(normalizeUrlForScheme(value));
}

/**
 * Empty out href/src/action/xlink:href attributes whose value starts with an
 * unsafe scheme (``javascript:``, ``vbscript:``, ``data:``). Runs ALWAYS (even
 * after DOMPurify) because some DOM harnesses fail to enforce DOMPurify's URI
 * whitelist — a ``[x](javascript:...)`` comment must never become a clickable
 * script link in any renderer.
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

/**
 * Minimal synchronous sanitizer used until DOMPurify finishes loading (and as
 * the permanent fallback in environments where DOMPurify cannot run).
 *
 * Strips script/style/iframe/object/embed/form elements, all on* event-handler
 * attributes, and nulls href/src/action attributes with an unsafe scheme (via
 * the always-on ``stripUnsafeUrlAttrs``). Still NOT as strong as DOMPurify
 * (e.g. SVG payloads), so DOMPurify is always preferred — but the fallback
 * must never be identity.
 */
export function regexSanitize(html: string): string {
	return stripUnsafeUrlAttrs(
		html
			.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, "")
			.replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, "")
			.replace(/\son\w+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, "")
			.replace(/<(script|style|iframe|object|embed|form)[^>]*>.*?<\/\1>/gi, ""),
	);
}

/** Load DOMPurify (client-side) and verify it actually strips XSS payloads. */
export async function loadPurify(): Promise<void> {
	if (purify) return;
	try {
		const mod = await import("dompurify");
		const DomPurify = mod.default || mod;
		// Verify DOMPurify actually sanitizes by testing with a known XSS payload.
		// In environments like happy-dom (test runner), isSupported may be true
		// but sanitize silently fails to strip <script> tags.
		if (typeof DomPurify?.sanitize === "function") {
			const testResult = DomPurify.sanitize("<script>alert(1)</script>");
			if (typeof testResult === "string" && !testResult.includes("<script>")) {
				// Chain stripUnsafeUrlAttrs even after DOMPurify: some DOM
				// harnesses pass DOMPurify's script/element checks but fail to
				// enforce its URI whitelist, leaving a live javascript: href.
				purify = (html: string) => stripUnsafeUrlAttrs(DomPurify.sanitize(html));
				return;
			}
		}
	} catch {
		// DOMPurify unavailable (SSR / no DOM) — the regex fallback stays active.
	}
	purify = regexSanitize;
}

// --- Link/image attribute hardening (runs AFTER sanitization) ---

/** Read a quoted attribute value (double or single quotes) from a tag's attrs. */
function attrValue(attrs: string, name: string): string | null {
	const m = attrs.match(new RegExp(`\\b${name}\\s*=\\s*("([^"]*)"|'([^']*)')`, "i"));
	return m ? (m[2] ?? m[3] ?? "") : null;
}

/**
 * Harden links/images in sanitized HTML without touching their URLs.
 *
 * Sanitization strips dangerous content but leaves authored markup as-is, so a
 * post/comment link out to the web opens in the SAME tab and raw `<img>` tags
 * can render with no alt text. This serialized pass — no DOM, so it
 * works under SSR and on the regex-fallback path alike — upgrades the output:
 *
 *   - absolute http(s) ``<a>`` links get ``target="_blank"`` and
 *     ``rel="noopener noreferrer"`` (merging with, and deduping against, any
 *     existing rel) so external links open in a fresh tab without granting the
 *     destination a ``window.opener`` (tabnabbing);
 *   - relative/internal/``mailto:`` links, href-less anchors, and any link
 *     where the author already set a target are left untouched;
 *   - ``<img>`` with no alt attribute gets ``alt=""`` (decorative), matching
 *     how MarkdownContent marks its extracted image segments.
 *
 * It only ADDS attributes and never rewrites a URL, so it cannot reintroduce a
 * scheme the sanitizer already nulled.
 */
export function addSafeLinkAttrs(html: string): string {
	return html
		.replace(/<a\b([^>]*)>/gi, (match, attrs: string) => {
			const href = attrValue(attrs, "href");
			if (!href || !/^https?:\/\//i.test(href)) return match;
			if (/\btarget\s*=/i.test(attrs)) return match;
			const tokens = new Set((attrValue(attrs, "rel") ?? "").split(/\s+/).filter(Boolean));
			const extra: string[] = [];
			if (!tokens.has("noopener")) extra.push("noopener");
			if (!tokens.has("noreferrer")) extra.push("noreferrer");
			if (extra.length === 0) return `<a${attrs} target="_blank">`;
			return `<a${attrs} target="_blank" rel="${[...tokens, ...extra].join(" ")}">`;
		})
		.replace(/<img\b([^>]*)>/gi, (match, attrs: string) => {
			if (/\balt\s*=/i.test(attrs)) return match;
			return `<img${attrs} alt="">`;
		});
}

/**
 * Synchronous sanitization: DOMPurify when loaded, otherwise the always-active
 * regex fallback. Never identity — v-html consumers rely on this guarantee.
 * Sanitized output then gets the link/image hardening pass.
 */
export function sanitizeHtml(html: string): string {
	try {
		return purify ? addSafeLinkAttrs(purify(html)) : addSafeLinkAttrs(regexSanitize(html));
	} catch {
		return addSafeLinkAttrs(regexSanitize(html));
	}
}

// --- Markdown-to-HTML conversion (marked) ---

// Markdown heading renderer: emit the same id that useToc.extractToc computes
// (with GitHub-style -1/-2 disambiguation for repeated heading text), so TOC
// anchor links resolve to real, unique heading elements.
const headingRenderer = new marked.Renderer();
headingRenderer.heading = function (token: { tokens: unknown[]; depth: number }) {
	const html = String(this.parser.parseInline(token.tokens as never));
	const text = html.replace(/<[^>]+>/g, "").trim();
	return `<h${token.depth} id="${uniqueHeadingId(text)}">${html}</h${token.depth}>`;
};

// --- GFM inline footnotes ---
//
// marked v16 has no footnote support, so an author's `[^1]`/`[^1]: ...`
// citation markers rendered as LITERAL text in the post body, print route,
// admin preview and (backend) RSS feeds. Two extensions fix every surface at
// once: an inline tokenizer emits a `<sup>` reference that jumps down to the
// definition list; a block tokenizer collects the `[^label]: source` lines and
// renders them as a backlinked ordered list. Registered before any reference
// syntax is resolved so `[^1]: ` is consumed as a footnote definition rather
// than a markdown link-reference (the GFM footnote == link-ref ambiguity).
//
// The definition body is passed back through marked (parseInline) so common
// inline markdown (bold, links) keeps working inside a footnote. Labels can be
// any non-whitespace `\S+` string like GFM (numeric 1/2/3 or word labels).
const FOOTNOTE_CONTAINER_CLASS = "footnotes";

interface FootnoteDefinition {
	label: string;
	text: string;
}

const inlineFootnoteExtension: TokenizerAndRendererExtension = {
	name: "xblogFootnoteRef",
	level: "inline",
	// NOTE: no `start` hint here. marked's inline loop tries every extension
	// tokenizer at each position BEFORE the text rule, so the anchored
	// /^\[\^/ tokenizer below is reached exactly when the marker appears. A
	// `start` that scans with src.indexOf would be called on the WHOLE
	// remaining source at every loop position — O(n²) on a 40KB run that
	// contains no `[^` (the "scans unterminated ![" linearity test catches
	// exactly this hang).
	tokenizer(src: string): { type: string; raw: string; label: string } | undefined {
		const match = /^\[\^([^\]]+)\]/.exec(src);
		if (!match) return undefined;
		// A fully-anchored regex with required groups: when exec succeeds the
		// whole match (index 0) and the label group (index 1) cannot be
		// undefined — the nullish fallbacks only satisfy the index-access types.
		const [raw, label] = match;
		return { type: "xblogFootnoteRef", raw: raw ?? "", label: label ?? "" };
	},
	renderer(token: Tokens.Generic): string {
		const label = String(token.label);
		return `<sup><a href="#fn:${label}" id="fnref:${label}" class="footnote-ref">${label}</a></sup>`;
	},
};

const blockFootnoteExtension: TokenizerAndRendererExtension = {
	name: "xblogFootnoteDefs",
	level: "block",
	start(src: string): number {
		// Only engage at the start of a definition line (`[^label]:`).
		return /^\[\^\S+\]:/.test(src) ? 0 : -1;
	},
	tokenizer(src: string): { type: string; raw: string; defs: FootnoteDefinition[] } | undefined {
		// Collect one or more consecutive `[^label]: text` lines. Definitions
		// share the paragraph block; a real markdown definition leaves the
		// rest of the source untouched for subsequent block tokens.
		const lines = src.split(/\n+/);
		const defs: FootnoteDefinition[] = [];
		let consumed = 0;
		for (const line of lines) {
			const match = /^\[\^(\S+)\]:\s*(.*)$/.exec(line);
			if (!match) break;
			// Same reasoning as the inline tokenizer: both capture groups are
			// required by the fully-anchored pattern, so the nullish fallbacks
			// are type-only (the regex can never match with an empty group).
			const [, label, text] = match;
			defs.push({ label: label ?? "", text: text ?? "" });
			consumed += 1;
		}
		if (defs.length === 0) return undefined;
		return {
			type: "xblogFootnoteDefs",
			raw: `${lines.slice(0, consumed).join("\n")}\n`,
			defs,
		};
	},
	renderer(token: Tokens.Generic): string {
		// Re-parsing the definition body through marked.parseInline lets common
		// inline markdown (bold, links, code) keep working inside a footnote.
		// (this.parser.parseInline expects token arrays, not the raw text —
		// the module-level parseInline takes a string and re-lexes.)
		const items = ((token.defs as FootnoteDefinition[] | undefined) ?? [])
			.map((def: FootnoteDefinition) => {
				const body = String(marked.parseInline(def.text || ""));
				return (
					`<li id="fn:${def.label}"><p>${body}&nbsp;` +
					`<a href="#fnref:${def.label}" class="footnote-backref">↩</a></p></li>`
				);
			})
			.join("\n");
		return `<div class="${FOOTNOTE_CONTAINER_CLASS}"><hr /><ol>\n${items}\n</ol></div>`;
	},
};

marked.use({
	renderer: headingRenderer,
	extensions: [inlineFootnoteExtension, blockFootnoteExtension],
});

/**
 * Convert remaining Markdown (headings, lists, tables, bold, etc.) to HTML.
 * Uses `marked` which is imported statically (available for synchronous use).
 *
 * HTML comments pass through marked verbatim (inline and as blocks) — confirmed
 * by test ("preserves HTML comments through the markdown pipeline"). The old
 * "wrap comments in a placeholder so marked doesn't touch them" wrapper was
 * dead for years: its placeholder constant was an empty string, so both
 * replaces were no-ops. Removed rather than resurrected, since a NUL-wrap would
 * have shoved comments inside <p> instead of letting them stay block-level.
 *
 * NOTE: this helper does NOT reset the duplicate-heading counter — ownership
 * lives with the document-level caller. `useMarkdown` resets once per post so
 * ids stay globally unique ACROSS its html segments (else the same heading text
 * in two segments collides on duplicated DOM ids and TOC anchors); the
 * standalone `markdownToHtml` resets at its own entry. (TOC-anchor bug)
 */
function convertMarkdownToHtml(md: string): string {
	try {
		return wrapTables(String(marked.parse(md)));
	} catch {
		return md;
	}
}

/**
 * Wrap GFM tables in a horizontally scrollable container.
 *
 * A wide table (6+ columns, long identifiers) cannot shrink below its content
 * width, so un-wrapped it either squashes cells to unreadable or spills past
 * the article column on phones. The wrapper gives the browser a scroll port
 * scoped to the table instead of the page. Wrapping happens here, in the
 * pipeline, so SSR output is already wrapped and there is no layout flash on
 * hydration. The pattern is a single non-nested replace: marked never emits
 * nested tables, and a raw-HTML table arrives as an `html` segment that this
 * function does not see.
 */
function wrapTables(html: string): string {
	if (!html.includes("<table")) return html;
	return html
		.replace(/<table(\s[^>]*)?>/g, '<div class="md-table-scroll">$&')
		.replace(/<\/table>/g, "$&</div>");
}

/**
 * Convert whole Markdown to HTML using the same heading renderer that
 * `useMarkdown` uses, so rendered headings carry the exact `id` values
 * `extractToc` computes. Feed this HTML to `extractToc` (or render it) so TOC
 * anchors resolve to real heading elements.
 */
export function markdownToHtml(md: string): string {
	// Standalone whole-document conversion: reset the shared heading counter so
	// the emitted ids are unique across the entire document (previous document's
	// counters can't leak in either).
	beginHeadingIds();
	return convertMarkdownToHtml(md);
}

/**
 * Render comment content as sanitized HTML.
 *
 * Comments reuse the post pipeline (marked) with ``breaks: true`` so single
 * newlines become ``<br>`` (comment prose is line-broken like the old
 * ``whitespace-pre-wrap`` text, unlike post prose). The result is ALWAYS piped
 * through ``sanitizeHtml`` — DOMPurify once loaded, the always-on regex
 * fallback beforehand — so a ``<script>``/event-handler comment can never
 * execute regardless of render timing.
 */
// Comment bodies are rendered from the template on every reactive update of
// the list (opening the lightbox, toggling a reply form, ...), and marked +
// the sanitizer are the expensive part. A bounded LRU keeps the last 256
// rendered bodies; the key includes the sanitizer generation because the
// regex fallback and DOMPurify produce different (but both safe) HTML.
const COMMENT_HTML_CACHE_LIMIT = 256;
const commentHtmlCache = new Map<string, string>();

function commentCacheKey(md: string): string {
	return `${purify ? "purify" : "regex"}\u0000${md}`;
}

export function commentMarkdownToHtml(md: string): string {
	const key = commentCacheKey(md);
	const cached = commentHtmlCache.get(key);
	if (cached !== undefined) {
		// Refresh LRU position.
		commentHtmlCache.delete(key);
		commentHtmlCache.set(key, cached);
		return cached;
	}
	beginHeadingIds(); // per-document duplicate-heading counter (see convertMarkdownToHtml)
	let html: string;
	try {
		html = sanitizeHtml(wrapTables(String(marked.parse(md || "", { breaks: true }))));
	} catch {
		html = sanitizeHtml(md || "");
	}
	commentHtmlCache.set(key, html);
	if (commentHtmlCache.size > COMMENT_HTML_CACHE_LIMIT) {
		const oldest = commentHtmlCache.keys().next().value;
		if (oldest !== undefined) commentHtmlCache.delete(oldest);
	}
	return html;
}

// --- Main composable ---

export function useMarkdown(content: string): UseMarkdownResult {
	if (!content) return { segments: [] };

	// Per-document reset of the duplicate-heading counter BEFORE segmenting:
	// the same heading text appearing before and after an extracted
	// mermaid/math/code/image block sits in two different html segments, and
	// each segment is rendered independently — a per-segment reset would give
	// both occurrences the SAME bare id (duplicate DOM ids, and the TOC's
	// `-1`-suffixed anchor would point at nothing). Resetting once per document
	// keeps the ids globally unique and in lockstep with extractToc.
	beginHeadingIds();

	const keygen = { v: 0 };

	// 1. Extract Mermaid blocks (first, so ```mermaid fences aren't treated as code blocks)
	const { segments: mermaidSegs, processed: afterMermaid } = extractMermaid(content, keygen);

	// 2. Extract code blocks (before math so $ inside code is preserved)
	const { segments: codeSegs, processed: afterCode } = extractCodeBlocks(afterMermaid, keygen);

	// 3. Extract math formulas ($$...$$ and $...$) — after code blocks so $ in code is preserved
	const { segments: mathSegs, processed: afterMath } = extractMath(afterCode, keygen);

	// 4. Extract images
	const { segments: imageSegs, processed: afterImages } = extractImages(afterMath, keygen);

	// 5. Build the ordered segment list. Placeholders are `<!--type:key-->` comments.
	//    We walk the processed string and split on these markers.
	const allExtracted = new Map<string, Segment>();
	for (const s of [...mermaidSegs, ...mathSegs, ...codeSegs, ...imageSegs]) {
		allExtracted.set(s.key, s);
	}

	const segments: Segment[] = [];
	// Build the ordered segment list by walking placeholders (`<!--type:key-->`)
	// and emitting HTML chunks between them. Using `String.replace` with a
	// callback avoids manual `RegExp.exec` loop state, which is more robust
	// across transpiler versions.
	const placeholderRegex = /<!--(mermaid|code|image|math):(.+?)-->/g;
	let last = 0;

	afterImages.replace(placeholderRegex, (fullMatch, _type: string, key: string, offset: number) => {
		if (offset > last) {
			const htmlChunk = afterImages.slice(last, offset);
			if (htmlChunk.trim()) {
				segments.push({
					type: "html",
					html: convertMarkdownToHtml(htmlChunk),
					key: makeKey("html", keygen),
				});
			}
		}
		// The key already includes the prefix (e.g., 'code-1'), so look it up directly.
		const seg = allExtracted.get(key);
		if (seg) {
			segments.push(seg);
		}
		last = offset + fullMatch.length;
		return fullMatch;
	});

	// Trailing HTML after the last placeholder
	if (last < afterImages.length) {
		const htmlChunk = afterImages.slice(last);
		if (htmlChunk.trim()) {
			segments.push({
				type: "html",
				html: convertMarkdownToHtml(htmlChunk),
				key: makeKey("html", keygen),
			});
		}
	}

	return { segments };
}

/** Asynchronously sanitise all HTML segments. Call in onBeforeMount for SSR safety. */
export async function useMarkdownSanitised(content: string): Promise<UseMarkdownResult> {
	const result = useMarkdown(content);
	await loadPurify();
	const segments = result.segments.map((s) =>
		s.type === "html" ? { ...s, html: sanitizeHtml(s.html) } : s,
	);
	return { segments };
}
