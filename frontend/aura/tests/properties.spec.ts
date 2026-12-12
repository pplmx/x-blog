/**
 * Seeded property tests for pure frontend helpers whose invariants were
 * established by past fixes: heading ids stay unique and URL-safe, URL
 * sanitisation rejects scriptable schemes, and the regex sanitizer never
 * leaves an active script/handler behind.
 *
 * No new fuzzing dependency: a deterministic PRNG gives reproducible inputs,
 * and every assertion is a general property rather than a copied example.
 */

import { describe, expect, it } from "vite-plus/test";

import { escapeHtml } from "~~/composables/useCodeHighlight";
import { regexSanitize, sanitizeUrl, stripUnsafeUrlAttrs } from "~~/composables/useMarkdown";
import { beginHeadingIds, slugify, uniqueHeadingId } from "~~/composables/useToc";

function mulberry32(seed: number): () => number {
	let state = seed >>> 0;
	return () => {
		state = (state + 0x6d2b79f5) >>> 0;
		let t = state;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

const ALPHABET = "abcXYZ 中文标题_-.,!?%#&<>\"'/:;()[]{}=";

function randomText(rand: () => number, maxLength = 40): string {
	const length = Math.floor(rand() * (maxLength + 1));
	let out = "";
	for (let index = 0; index < length; index += 1) {
		out += ALPHABET[Math.floor(rand() * ALPHABET.length)];
	}
	return out;
}

describe("slugify / heading ids (property)", () => {
	it("is idempotent and never emits a leading/trailing or doubled hyphen", () => {
		const rand = mulberry32(0x51a6);
		for (let index = 0; index < 600; index += 1) {
			const text = randomText(rand);
			const slug = slugify(text);
			expect(slugify(slug)).toBe(slug);
			expect(slug).not.toMatch(/^-|-$|--/);
			expect(slug).toMatch(/^[\p{L}\p{N}-]*$/u);
		}
	});

	it("gives every heading in one document a distinct id", () => {
		const rand = mulberry32(0x1d0c);
		beginHeadingIds();
		const ids = new Set<string>();
		for (let index = 0; index < 300; index += 1) {
			const text = randomText(rand, 12);
			const id = uniqueHeadingId(text);
			if (!id) continue;
			expect(id.startsWith(slugify(text))).toBe(true);
			expect(ids.has(id)).toBe(false);
			ids.add(id);
		}
		expect(ids.size).toBeGreaterThan(0);
	});

	it("keeps a literal suffix-shaped slug distinct from a generated suffix", () => {
		// The old counter mapped only base slugs: x, x, x-1 produced x, x-1,
		// then a literal "x-1" heading collided with the generated one.
		beginHeadingIds();
		expect(uniqueHeadingId("x")).toBe("x");
		expect(uniqueHeadingId("x")).toBe("x-1");
		expect(uniqueHeadingId("x-1")).not.toBe("x-1");
	});

	it("never reuses an id across repeated bases and suffix-shaped headings", () => {
		const rand = mulberry32(0x5eed);
		beginHeadingIds();
		const ids = new Set<string>();
		for (let index = 0; index < 800; index += 1) {
			const base = `h${Math.floor(rand() * 5)}`;
			const text = rand() < 0.5 ? base : `${base}-${1 + Math.floor(rand() * 5)}`;
			const id = uniqueHeadingId(text);
			expect(ids.has(id)).toBe(false);
			ids.add(id);
		}
	});
});

function parsedProtocol(html: string): string {
	const host = document.createElement("div");
	host.innerHTML = html;
	const link = host.querySelector("a");
	return link?.protocol ?? "";
}

describe("URL and HTML sanitisation (property)", () => {
	it("rejects schemes split by controls or hidden in character references", () => {
		// Each value is decoded by an HTML parser before the browser reads the
		// attribute; URL parsing then drops tabs/newlines and leading controls.
		const payloads = [
			"java\tscript:alert(1)",
			"java\nscript:alert(1)",
			"java\rscript:alert(1)",
			"java&#9;script:alert(1)",
			"java&#x09;script:alert(1)",
			"java&#10;script:alert(1)",
			"&#106;avascript:alert(1)",
			"&#x6a;avascript:alert(1)",
			"javascript&colon;alert(1)",
			"vbscript&#58;msgbox(1)",
			"data&#58;text/html,<script>alert(1)</script>",
			"\u0000javascript:alert(1)",
			"\u0001javascript:alert(1)",
		];
		for (const payload of payloads) {
			expect(sanitizeUrl(payload)).toBe("#");
			const cleaned = stripUnsafeUrlAttrs(`<a href="${payload}">x</a>`);
			expect(parsedProtocol(cleaned)).not.toBe("javascript:");
			expect(parsedProtocol(cleaned)).not.toBe("vbscript:");
			expect(parsedProtocol(cleaned)).not.toBe("data:");
		}
	});

	it("rejects every leading control character before a scheme", () => {
		for (let code = 0; code <= 0x20; code += 1) {
			const payload = `${String.fromCharCode(code)}javascript:alert(1)`;
			expect(sanitizeUrl(payload)).toBe("#");
			const cleaned = stripUnsafeUrlAttrs(`<a href="${payload}">x</a>`);
			expect(parsedProtocol(cleaned)).not.toBe("javascript:");
		}
	});

	it("rejects a numeric reference for every scheme letter", () => {
		const scheme = "javascript";
		for (let index = 0; index < scheme.length; index += 1) {
			const code = scheme.charCodeAt(index);
			for (const reference of [`&#${code};`, `&#x${code.toString(16)};`]) {
				const payload = `${scheme.slice(0, index)}${reference}${scheme.slice(index + 1)}:alert(1)`;
				expect(sanitizeUrl(payload)).toBe("#");
				const cleaned = stripUnsafeUrlAttrs(`<a href="${payload}">x</a>`);
				expect(parsedProtocol(cleaned)).not.toBe("javascript:");
			}
		}
	});

	it("never lets a generated scheme-separator mutation through", () => {
		const rand = mulberry32(0x51a7);
		const separators = ["\t", "\n", "\r", "&#9;", "&#x0a;", "&Tab;", "&NewLine;", "&colon;"];
		for (let index = 0; index < 400; index += 1) {
			const scheme = ["javascript", "vbscript", "data"][index % 3] ?? "javascript";
			const separator = separators[Math.floor(rand() * separators.length)] ?? "\t";
			const at = 1 + Math.floor(rand() * scheme.length);
			const payload = `${scheme.slice(0, at)}${separator}${scheme.slice(at)}:alert(1)`;
			expect(sanitizeUrl(payload)).toBe("#");
			const cleaned = stripUnsafeUrlAttrs(`<a href="${payload}">x</a>`);
			expect(parsedProtocol(cleaned)).not.toBe("javascript:");
			expect(parsedProtocol(cleaned)).not.toBe("vbscript:");
			expect(parsedProtocol(cleaned)).not.toBe("data:");
		}
	});

	it("does not throw on out-of-range numeric references", () => {
		expect(() => sanitizeUrl("&#999999999999;https://example.com")).not.toThrow();
		expect(sanitizeUrl("https://example.com/?a=1&#x110000;b=2")).not.toBe("#");
	});
	it("rejects every scriptable scheme and keeps allowed/relative URLs", () => {
		const rand = mulberry32(0xc0de);
		for (let index = 0; index < 400; index += 1) {
			const payload = `${["javascript", "data", "vbscript"][index % 3]}:${randomText(rand)}`;
			expect(sanitizeUrl(payload)).toBe("#");
		}
		for (const url of [
			"https://example.com/x?q=1",
			"http://example.com",
			"mailto:a@b.c",
			"/posts/x",
			"#top",
		]) {
			expect(sanitizeUrl(url)).not.toBe("#");
		}
	});

	it("never leaves a script element, event handler or scriptable URL attribute", () => {
		const rand = mulberry32(0xbad);
		for (let index = 0; index < 300; index += 1) {
			const payload = randomText(rand, 80);
			const html = regexSanitize(payload);
			expect(html.toLowerCase()).not.toContain("<script");
			expect(html).not.toMatch(/\son\w+\s*=/i);
			expect(html).not.toMatch(
				/\s(href|src|action|xlink:href)\s*=\s*["']?\s*(javascript|data|vbscript):/i,
			);
		}
	});

	it("escapeHtml leaves no raw markup delimiters", () => {
		const rand = mulberry32(0x9e37);
		for (let index = 0; index < 400; index += 1) {
			const code = randomText(rand, 60);
			const escaped = escapeHtml(code);
			expect(escaped).not.toMatch(/[<>"']/);
			const decoded = escaped
				.replace(/&lt;/g, "<")
				.replace(/&gt;/g, ">")
				.replace(/&quot;/g, '"')
				.replace(/&#39;/g, "'")
				.replace(/&amp;/g, "&");
			expect(decoded).toBe(code);
		}
	});
});
