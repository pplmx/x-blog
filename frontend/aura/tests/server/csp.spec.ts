/**
 * Unit tests for the nonce-based CSP helpers.
 * The nitro plugin wiring itself is exercised by the e2e CSP journey.
 */

import { describe, expect, it } from "vite-plus/test";

import { sanitizeHtml } from "~~/composables/htmlSafety";
import { commentMarkdownToHtml, markdownToHtml } from "~~/composables/useMarkdown";
import {
	addNonceToInlineScripts,
	buildCspPolicy,
	createNonceRenderState,
	HTML_SECURITY_HEADERS,
	securityHeadersForPath,
} from "~~/server/utils/csp";

describe("addNonceToInlineScripts", () => {
	const NONCE = "abc-123_final==";

	it("nonces a plain inline script", () => {
		expect(addNonceToInlineScripts("<script>(function(){})()</script>", NONCE)).toBe(
			`<script nonce="${NONCE}">(function(){})()</script>`,
		);
	});

	it("nonces typed inline scripts (JSON-LD, importmap, payload)", () => {
		const fragment =
			'<script type="application/ld+json">{"@type":"WebSite"}</script>' +
			'<script type="importmap">{"imports":{}}</script>' +
			'<script type="application/json" data-nuxt-data id="__NUXT_DATA__">[]</script>';
		const out = addNonceToInlineScripts(fragment, NONCE);
		expect(out).toBe(
			`<script type="application/ld+json" nonce="${NONCE}">{"@type":"WebSite"}</script>` +
				`<script type="importmap" nonce="${NONCE}">{"imports":{}}</script>` +
				`<script type="application/json" data-nuxt-data id="__NUXT_DATA__" nonce="${NONCE}">[]</script>`,
		);
	});

	it("leaves external scripts (src=) untouched — allowed by script-src 'self'", () => {
		const tag = '<script type="module" src="/_nuxt/entry.js" crossorigin>';
		expect(addNonceToInlineScripts(tag, NONCE)).toBe(tag);
	});

	it("leaves an already-nonced script untouched", () => {
		const tag = `<script nonce="${NONCE}">code()</script>`;
		expect(addNonceToInlineScripts(tag, "different-nonce")).toBe(tag);
	});

	it("never adds a nonce to scripts inside user-rendered v-html content", () => {
		const fragment =
			"<div data-user-content><p>hi</p><script>alert(1)</script ></div>" +
			'<div><div data-user-content><script type="text/javascript">evil()</script></div></div>' +
			"<script>framework()</script>";
		const out = addNonceToInlineScripts(fragment, NONCE);
		expect(out).toContain("<script>alert(1)</script >");
		expect(out).toContain('<script type="text/javascript">evil()</script>');
		expect(out).not.toMatch(/<script[^>]*nonce="[^"]*"[^>]*>alert\(1\)/);
		expect(out).not.toMatch(/<script[^>]*nonce="[^"]*"[^>]*>evil\(\)/);
		expect(out).toContain(`<script nonce="${NONCE}">framework()</script>`);
	});

	it("keeps user-content state across streaming chunks", () => {
		const state = createNonceRenderState();
		const first = addNonceToInlineScripts(
			"<div data-user-content><script>evil()</script>",
			NONCE,
			state,
		);
		const second = addNonceToInlineScripts("</div><script>framework()</script>", NONCE, state);
		expect(first).not.toContain("nonce=");
		expect(second).toContain(
			"<script>framework()</script>".replace("<script>", `<script nonce="${NONCE}">`),
		);
	});

	it("handles a whole document fragment with mixed tags", () => {
		const out = addNonceToInlineScripts(
			"<head><script>a()</script><script src='/x.js'></script></head><body><script type=module>b()</script></body>",
			NONCE,
		);
		expect(out).not.toContain(`<script>a()</script>`);
		expect(out).toContain(`<script nonce="${NONCE}">a()</script>`);
		expect(out).toContain("<script src='/x.js'></script>");
		// A module-less inline script without explicit quotes keeps its attrs.
		expect(out).toContain(`<script type=module nonce="${NONCE}">b()</script>`);
	});

	it("leaves self-closing tags untouched", () => {
		const tag = "<script src='/x.js'/>";
		expect(addNonceToInlineScripts(tag, NONCE)).toBe(tag);
	});

	it("does not mistake data-src/data-nonce for the real attributes", () => {
		const tag = '<script data-src="/x" data-nonce="n">run()</script>';
		expect(addNonceToInlineScripts(tag, NONCE)).toBe(
			`<script data-src="/x" data-nonce="n" nonce="${NONCE}">run()</script>`,
		);
	});

	it("never leaves a production policy with unsafe script sources", () => {
		for (const options of [{}, { apiUrl: "https://api.example.com" }, { apiUrl: "not a url" }]) {
			const csp = buildCspPolicy("production-nonce", options);
			expect(csp).toContain("script-src 'self' 'nonce-production-nonce'");
			expect(csp).not.toContain("'unsafe-eval'");
			expect(csp.match(/'unsafe-inline'/g)?.length).toBe(1); // style-src only
			expect(csp).toContain("object-src 'none'");
			expect(csp).toContain("base-uri 'self'");
			expect(csp).toContain("frame-ancestors 'none'");
		}
	});
});

describe("buildCspPolicy", () => {
	it("bases everything on 'self' and pins the nonce into script-src", () => {
		const csp = buildCspPolicy("n1", {});
		expect(csp).toContain("default-src 'self'");
		expect(csp).toContain("script-src 'self' 'nonce-n1'");
	});

	it("does NOT allow unsafe-inline in production script-src", () => {
		const csp = buildCspPolicy("n1", {});
		const scriptSrc = csp.match(/script-src ([^;]+)/)?.[1] ?? "";
		expect(scriptSrc).not.toContain("'unsafe-inline'");
		expect(scriptSrc).not.toContain("'unsafe-eval'");
	});

	it("keeps style-src permissive for KaTeX/Mermaid runtime injection", () => {
		expect(buildCspPolicy("n1", {})).toContain("style-src 'self' 'unsafe-inline'");
	});

	it("does not need the iconify icon-CDN hosts — icons are bundled offline", () => {
		const csp = buildCspPolicy("n1", {});
		// Icon.vue renders the bundled lucide subset, so connect-src stays 'self'
		// with no third-party iconify CDN (api.iconify.design / unisvg / simplesvg).
		expect(csp).toContain("connect-src 'self'");
		expect(csp).not.toContain("api.iconify.design");
		expect(csp).not.toContain("api.unisvg.com");
		expect(csp).not.toContain("api.simplesvg.com");
	});

	it("adds the API origin to connect-src when an absolute apiUrl is set", () => {
		const csp = buildCspPolicy("n1", { apiUrl: "https://api.example.com" });
		expect(csp).toContain("connect-src 'self'");
		expect(csp).toContain("https://api.example.com");
	});

	it("does not repeat the same origin when apiUrl is same-origin-shaped", () => {
		const csp = buildCspPolicy("n1", { apiUrl: "http://localhost:34567" });
		expect(csp).toContain("connect-src 'self'");
		expect(csp).toContain("http://localhost:34567");
	});

	it("ignores a malformed apiUrl", () => {
		const csp = buildCspPolicy("n1", { apiUrl: "not a url" });
		expect(csp).toContain("connect-src 'self'");
		expect(csp).not.toContain("not a url");
	});

	it("relaxes script-src and connect-src in dev for vite HMR", () => {
		const csp = buildCspPolicy("n1", { dev: true });
		expect(csp).toContain("'unsafe-inline'");
		expect(csp).toContain("'unsafe-eval'");
		expect(csp).toContain("ws://localhost:*");
	});

	it("locks down objects, base, framing and forms", () => {
		const csp = buildCspPolicy("n1", {});
		expect(csp).toContain("object-src 'none'");
		expect(csp).toContain("base-uri 'self'");
		expect(csp).toContain("frame-ancestors 'none'");
		expect(csp).toContain("form-action 'self'");
	});
});

describe("SSR markdown + nonce pipeline", () => {
	it("no nonce-bearing attacker script can survive into SSR HTML", () => {
		const payloads = [
			"<script>alert(1)</script >",
			'<SCRIPT type="text/javascript">alert(1)</SCRIPT>',
			"<script><img src=x onerror=alert(1)></script>",
			"<style>.x{}<img src=x onerror=alert(1)></style>",
			'<a href="javascript:alert(1)">click</a>',
			'<img src="data:text/html,<script>alert(1)</script>">',
		];
		for (const payload of payloads) {
			const post = sanitizeHtml(markdownToHtml(`# Title\n\n${payload}`));
			const comment = commentMarkdownToHtml(payload);
			for (const body of [post, comment]) {
				const ssr = addNonceToInlineScripts(
					`<div data-user-content>${body}</div>`,
					"attacker-nonce-check",
				);
				expect(ssr, payload).not.toMatch(/<script[^>]*nonce=/i);
				expect(ssr, payload).not.toMatch(/<script\b/i);
				expect(ssr, payload).not.toMatch(/onerror\s*=/i);
				expect(ssr, payload).not.toMatch(/javascript:/i);
			}
		}
	});
});

describe("HTML_SECURITY_HEADERS", () => {
	it("covers the baseline hardening set on the frontend HTML", () => {
		expect(HTML_SECURITY_HEADERS["X-Content-Type-Options"]).toBe("nosniff");
		expect(HTML_SECURITY_HEADERS["X-Frame-Options"]).toBe("DENY");
		expect(HTML_SECURITY_HEADERS["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
		expect(HTML_SECURITY_HEADERS["Permissions-Policy"]).toContain("geolocation=()");
		expect(HTML_SECURITY_HEADERS["Cross-Origin-Opener-Policy"]).toBe("same-origin");
		expect(HTML_SECURITY_HEADERS["X-XSS-Protection"]).toBeUndefined();
	});

	it("uses no-referrer for preview pages and the global policy elsewhere", () => {
		expect(securityHeadersForPath("/preview/token")["Referrer-Policy"]).toBe("no-referrer");
		expect(securityHeadersForPath("/preview/posts/1?x=1")["Referrer-Policy"]).toBe("no-referrer");
		expect(securityHeadersForPath("/posts/hello")["Referrer-Policy"]).toBe(
			"strict-origin-when-cross-origin",
		);
	});
});
