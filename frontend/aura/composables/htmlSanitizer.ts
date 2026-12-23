/** Global per-runtime sanitizer installed by the Nitro or client entry. */

export type HtmlSanitizer = (html: string) => string;

const SANITIZER_KEY = "__xblogHtmlSanitizer";
type SanitizerGlobal = typeof globalThis & { [SANITIZER_KEY]?: HtmlSanitizer };

export function setHtmlSanitizer(sanitizer: HtmlSanitizer): void {
	(globalThis as SanitizerGlobal)[SANITIZER_KEY] = sanitizer;
}

export function getHtmlSanitizer(): HtmlSanitizer | null {
	return (globalThis as SanitizerGlobal)[SANITIZER_KEY] ?? null;
}
