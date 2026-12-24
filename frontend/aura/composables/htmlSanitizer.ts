/** Global per-runtime sanitizer installed by the Nitro or client entry. */

export type HtmlSanitizer = (html: string) => string;

const SANITIZER_KEY = "__xblogHtmlSanitizer";
type SanitizerGlobal = typeof globalThis & { [SANITIZER_KEY]?: HtmlSanitizer };

// Monotonic identity for the installed sanitizer: caches that key on sanitized
// output (comment Markdown) include this so a runtime sanitizer swap cannot
// serve HTML produced by the previous allowlist.
let sanitizerGeneration = 0;

export function setHtmlSanitizer(sanitizer: HtmlSanitizer): void {
	(globalThis as SanitizerGlobal)[SANITIZER_KEY] = sanitizer;
	sanitizerGeneration += 1;
}

export function getHtmlSanitizer(): HtmlSanitizer | null {
	return (globalThis as SanitizerGlobal)[SANITIZER_KEY] ?? null;
}

export function getHtmlSanitizerGeneration(): number {
	return sanitizerGeneration;
}
