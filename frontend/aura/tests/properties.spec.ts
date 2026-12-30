/**
 * Seeded property tests for pure frontend helpers whose invariants were
 * established by past fixes: heading ids stay unique and URL-safe, URL
 * sanitisation rejects scriptable schemes, and the parser sanitizer never
 * leaves an active script/handler behind.
 *
 * No new fuzzing dependency: a deterministic PRNG gives reproducible inputs,
 * and every assertion is a general property rather than a copied example.
 */

import { describe, expect, it } from "vite-plus/test";

import { withQuery } from "~~/api/transport";
import { parseApiDate, toIsoUtc } from "~~/composables/apiDate";
import { escapeHtml } from "~~/composables/useCodeHighlight";
import { lazyLocaleNamespaces } from "~~/composables/i18n";
import { sanitizeHtml, sanitizeUrl, stripUnsafeUrlAttrs } from "~~/composables/htmlSafety";
import { readingMinutes } from "~~/composables/useReadingTime";
import { localeBundlesForPath, routeLocaleBundles } from "~~/composables/routeLocaleBundles";
import { createHeadingIdAllocator, slugify } from "~~/composables/useToc";
import { isScopedFeedPath } from "~~/server/utils/scopedFeedPath";
import { commentAuthorName } from "~~/utils/commentAuthorName";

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
		const allocator = createHeadingIdAllocator();
		const ids = new Set<string>();
		for (let index = 0; index < 300; index += 1) {
			const text = randomText(rand, 12);
			const id = allocator.forText(text);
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
		const allocator = createHeadingIdAllocator();
		expect(allocator.forText("x")).toBe("x");
		expect(allocator.forText("x")).toBe("x-1");
		expect(allocator.forText("x-1")).not.toBe("x-1");
	});

	it("never reuses an id across repeated bases and suffix-shaped headings", () => {
		const rand = mulberry32(0x5eed);
		const allocator = createHeadingIdAllocator();
		const ids = new Set<string>();
		for (let index = 0; index < 800; index += 1) {
			const base = `h${Math.floor(rand() * 5)}`;
			const text = rand() < 0.5 ? base : `${base}-${1 + Math.floor(rand() * 5)}`;
			const id = allocator.forText(text);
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

describe("date, query, reading and identity helpers (property)", () => {
	it("parses every naive timestamp as UTC and keeps explicit zones", () => {
		const rand = mulberry32(0xd00d);
		for (let index = 0; index < 300; index += 1) {
			const month = 1 + Math.floor(rand() * 12);
			const day = 1 + Math.floor(rand() * 28);
			const hour = Math.floor(rand() * 24);
			const minute = Math.floor(rand() * 60);
			const second = Math.floor(rand() * 60);
			const naive = `2024-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:${String(second).padStart(2, "0")}`;
			expect(parseApiDate(naive)?.toISOString()).toBe(new Date(`${naive}Z`).toISOString());
			const aware = `${naive}+08:00`;
			expect(parseApiDate(aware)?.toISOString()).toBe(new Date(aware).toISOString());
			expect(toIsoUtc(naive)).toBe(`${naive}Z`);
			expect(toIsoUtc(aware)).toBe(aware);
			expect(toIsoUtc("")).toBeUndefined();
		}
		expect(parseApiDate("not-a-date")).toBeNull();
	});

	it("drops empty query values and round-trips the rest", () => {
		const rand = mulberry32(0x0f0f);
		const keys = ["page", "q", "tag_id", "topic name", "a&b"];
		const values = ["", "0", "false", "中文", "a b", "x&y", null, undefined, 0, false, 7];
		for (let index = 0; index < 300; index += 1) {
			const params: Record<string, string | number | boolean | null | undefined> = {};
			for (const key of keys) {
				if (rand() < 0.5) params[key] = values[Math.floor(rand() * values.length)];
			}
			const url = withQuery("/api/x", params);
			const expected = Object.entries(params).filter(
				([, value]) => value !== undefined && value !== null && value !== "",
			);
			if (expected.length === 0) {
				expect(url).toBe("/api/x");
				continue;
			}
			expect(url.startsWith("/api/x?")).toBe(true);
			const parsed = new URL(url, "https://example.com").searchParams;
			expect(parsed.size).toBe(expected.length);
			for (const [key, value] of expected) expect(parsed.get(key)).toBe(String(value));
		}
	});

	it("never accepts a scoped-feed path that can escape its two segments", () => {
		const rand = mulberry32(0xfeed);
		const kinds = ["category", "series", "authors", "admin", "", "..", "category/.."];
		const names = ["技术.xml", "a..b.xml", "..", "x\\y.xml", "a/b", ""];
		for (const kind of kinds) {
			for (const name of names) {
				if (isScopedFeedPath(`${kind}/${name}`)) {
					expect(["category", "series", "authors"]).toContain(kind);
					expect(kind).not.toContain("..");
					expect(name).not.toContain("..");
					expect(name).not.toContain("\\");
					expect(name).not.toContain("/");
				}
			}
		}
		for (let index = 0; index < 300; index += 1) {
			const path = Array.from({ length: 1 + Math.floor(rand() * 4) }, () =>
				randomText(rand, 8),
			).join("/");
			if (!isScopedFeedPath(path)) continue;
			const parts = path.split("/");
			expect([2, 3]).toContain(parts.length);
			expect(path).not.toContain("..");
			expect(path).not.toContain("\\");
			if (parts.length === 3) {
				expect(parts[0]).toBe("posts");
				expect(parts[1]).not.toBe("");
				expect(parts[2]).toMatch(/^comments\.(xml|json|atom\.xml)$/);
			}
		}
	});

	it("never falls back to a verified reader's nickname when they have no display name", () => {
		const rand = mulberry32(0xca11);
		for (let index = 0; index < 400; index += 1) {
			const nickname = `nick-${randomText(rand, 20)}`;
			const display = rand() < 0.5 ? randomText(rand, 20) : null;
			const hasReader = rand() < 0.5;
			const name = commentAuthorName(
				{ reader: hasReader ? { display_name: display } : null, nickname },
				"匿名读者",
			);
			if (!hasReader) expect(name).toBe(nickname);
			else if (display) expect(name).toBe(display);
			else {
				expect(name).toBe("匿名读者");
				expect(name).not.toBe(nickname);
			}
		}
	});

	it("keeps reading time whole and positive, including dense CJK", () => {
		const rand = mulberry32(0xbead);
		for (let index = 0; index < 300; index += 1) {
			const minutes = readingMinutes(randomText(rand, 120));
			expect(Number.isInteger(minutes)).toBe(true);
			expect(minutes).toBeGreaterThanOrEqual(1);
		}
		for (let count = 0; count <= 1_000; count += 1) {
			expect(readingMinutes("中".repeat(count))).toBe(Math.max(1, Math.round(count / 200)));
		}
	});
});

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
			const html = sanitizeHtml(payload);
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

describe("route-local locale bundles (property)", () => {
	it("maps every lazy namespace to at least one route", () => {
		const mapped = new Set(routeLocaleBundles.flatMap(([, namespaces]) => namespaces));
		expect(mapped).toEqual(new Set(lazyLocaleNamespaces));
	});

	it("matches paths only on segment boundaries", () => {
		expect(localeBundlesForPath("/account")).toEqual(["account"]);
		expect(localeBundlesForPath("/account/security")).toEqual(["account"]);
		expect(localeBundlesForPath("/accounting")).toEqual([]);
		expect(localeBundlesForPath("/admin")).toEqual(["admin", "admin.dashboard"]);
		expect(localeBundlesForPath("/admin/login")).toEqual(["admin", "admin.login"]);
		expect(localeBundlesForPath("/admin/posts")).toEqual(["admin", "admin.postsList"]);
		expect(localeBundlesForPath("/admin/posts/5")).toEqual(["admin", "admin.postEdit"]);
		expect(localeBundlesForPath("/admin/security")).toEqual(["admin", "account"]);
		expect(localeBundlesForPath("/admin/audit")).toEqual(["admin", "admin.audit"]);
		expect(localeBundlesForPath("/preview/posts/5")).toEqual(["admin"]);
		expect(localeBundlesForPath("/administrator")).toEqual([]);
		expect(localeBundlesForPath("/comments/42")).toEqual(["myComments"]);
		expect(localeBundlesForPath("/comment-manage")).toEqual([]);
		expect(localeBundlesForPath("/year-review")).toEqual(["yearReview"]);
		expect(localeBundlesForPath("/month-review")).toEqual(["monthReview"]);
		expect(localeBundlesForPath("/year-review-archive")).toEqual([]);
	});

	it("never returns a namespace that is not route-local", () => {
		const lazy = new Set<string>(lazyLocaleNamespaces);
		for (const [, namespaces] of routeLocaleBundles) {
			for (const namespace of namespaces) expect(lazy.has(namespace)).toBe(true);
		}
	});
});
