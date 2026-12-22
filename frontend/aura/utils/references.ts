/** Extract deduplicated external links from article Markdown for the reference list. */

import { marked, type Token, type Tokens } from "marked";

export interface ExternalReference {
	href: string;
	label: string;
	host: string;
}

function inlineText(tokens: Token[] | undefined, fallback: string): string {
	if (!tokens?.length) return fallback.trim();
	return tokens
		.map((token) => {
			if (token.type === "image") return (token as Tokens.Image).text || "";
			if (token.type === "br") return " ";
			if ("tokens" in token && Array.isArray(token.tokens)) {
				return inlineText(token.tokens as Token[], "text" in token ? String(token.text ?? "") : "");
			}
			if ("text" in token && typeof token.text === "string") return token.text;
			return "";
		})
		.join("")
		.trim();
}

function collectLinkTokens(tokens: Token[] | undefined, out: Tokens.Link[]): void {
	for (const token of tokens ?? []) {
		if (token.type === "link") {
			out.push(token as Tokens.Link);
			continue;
		}
		if (token.type === "list") {
			for (const item of (token as Tokens.List).items) {
				collectLinkTokens(item.tokens, out);
			}
			continue;
		}
		if (token.type === "table") {
			const table = token as Tokens.Table;
			for (const cell of [...table.header, ...table.rows.flat()]) {
				collectLinkTokens(cell.tokens, out);
			}
			continue;
		}
		if ("tokens" in token && Array.isArray(token.tokens)) {
			collectLinkTokens(token.tokens as Token[], out);
		}
	}
}

function normalizeOrigin(origin: string | undefined): string {
	if (!origin) return "";
	try {
		return new URL(origin).origin.toLowerCase();
	} catch {
		return "";
	}
}

/**
 * Collect unique external HTTP(S) destinations from Markdown, in first-seen
 * order. Code blocks, relative links, fragments, mailto links, and (when
 * `siteOrigin` is supplied) same-origin URLs are ignored. Labels are plain
 * text with inline markdown stripped so callers can render them safely.
 */
export function extractExternalReferences(
	markdown: string,
	siteOrigin?: string,
): ExternalReference[] {
	if (!markdown.trim()) return [];
	let tokens: Token[];
	try {
		tokens = marked.lexer(markdown);
	} catch {
		return [];
	}
	const links: Tokens.Link[] = [];
	collectLinkTokens(tokens, links);
	const origin = normalizeOrigin(siteOrigin);
	const seen = new Set<string>();
	const references: ExternalReference[] = [];
	for (const link of links) {
		const rawHref = (link.href ?? "").trim();
		if (!/^https?:\/\//i.test(rawHref)) continue;
		let url: URL;
		try {
			url = new URL(rawHref);
		} catch {
			continue;
		}
		if (url.protocol !== "http:" && url.protocol !== "https:") continue;
		if (origin && url.origin.toLowerCase() === origin) continue;
		const href = `${url.origin}${url.pathname}${url.search}`;
		if (seen.has(href)) continue;
		const host = url.hostname.replace(/^www\./i, "");
		if (!host) continue;
		const label = inlineText(link.tokens, link.text ?? "") || host;
		seen.add(href);
		references.push({ href, label, host });
	}
	return references;
}
