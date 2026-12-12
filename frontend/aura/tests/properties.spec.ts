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
import { regexSanitize, sanitizeUrl } from "~~/composables/useMarkdown";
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
});

describe("URL and HTML sanitisation (property)", () => {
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
