/**
 * Nonce-based CSP helper for SSR HTML: attach a per-request nonce to every
 * inline `<script>` while leaving `src`/existing-nonce tags untouched.
 */

/** Elements that never push an open element onto the nesting stack. */
const VOID_ELEMENTS = new Set([
	"area",
	"base",
	"br",
	"col",
	"embed",
	"hr",
	"img",
	"input",
	"link",
	"meta",
	"param",
	"source",
	"track",
	"wbr",
]);

/** Elements whose content is raw text; `<` inside is not markup. */
const RAW_TEXT_ELEMENTS = new Set(["script", "style", "textarea", "title"]);

/** Streaming render hook needs a stack that survives chunk boundaries. */
export interface NonceRenderState {
	stack: Array<{ name: string; userContent: boolean }>;
}

export function createNonceRenderState(): NonceRenderState {
	return { stack: [] };
}

const TAG_RE = /^<([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^'">])*)>/;
const CLOSE_TAG_RE = /^<\/([a-zA-Z][\w:-]*)\s*>/;

function hasAttribute(attrs: string, name: string): boolean {
	return new RegExp(`(?:^|\\s)${name}\\s*=`, "i").test(attrs);
}

function hasBooleanAttribute(attrs: string, name: string): boolean {
	return new RegExp(`(?:^|\\s)${name}(?:\\s|=|$)`, "i").test(attrs);
}

function findRawTextEnd(fragment: string, from: number, tag: string): number {
	const re = new RegExp(`</${tag}\\b[^>]*>`, "gi");
	re.lastIndex = from;
	const match = re.exec(fragment);
	return match ? match.index + match[0].length : fragment.length;
}

/**
 * Add `nonce="<nonce>"` to framework inline `<script>` tags in an HTML
 * fragment. Leaves external (`src`), already-nonced, and self-closing scripts
 * untouched, and — defence in depth — never nonces a script found inside an
 * element marked `data-user-content` (sanitized post/comment/search markup).
 */
export function addNonceToInlineScripts(
	fragment: string,
	nonce: string,
	state: NonceRenderState = createNonceRenderState(),
): string {
	let out = "";
	let index = 0;
	while (index < fragment.length) {
		const lt = fragment.indexOf("<", index);
		if (lt === -1) {
			out += fragment.slice(index);
			break;
		}
		out += fragment.slice(index, lt);

		if (fragment.startsWith("<!--", lt)) {
			const end = fragment.indexOf("-->", lt + 4);
			const stop = end === -1 ? fragment.length : end + 3;
			out += fragment.slice(lt, stop);
			index = stop;
			continue;
		}
		if (fragment.startsWith("<![CDATA[", lt)) {
			const end = fragment.indexOf("]]>", lt + 9);
			const stop = end === -1 ? fragment.length : end + 3;
			out += fragment.slice(lt, stop);
			index = stop;
			continue;
		}
		if (fragment.startsWith("<!", lt) || fragment.startsWith("<?", lt)) {
			const end = fragment.indexOf(">", lt + 2);
			const stop = end === -1 ? fragment.length : end + 1;
			out += fragment.slice(lt, stop);
			index = stop;
			continue;
		}

		const rest = fragment.slice(lt);
		const close = CLOSE_TAG_RE.exec(rest);
		if (close) {
			const name = (close[1] ?? "").toLowerCase();
			// Pop to the matching open tag; malformed extra closers are ignored.
			for (let i = state.stack.length - 1; i >= 0; i -= 1) {
				if (state.stack[i]?.name === name) {
					state.stack.splice(i);
					break;
				}
			}
			const tag = close[0];
			out += tag;
			index = lt + tag.length;
			continue;
		}

		const open = TAG_RE.exec(rest);
		if (!open) {
			out += "<";
			index = lt + 1;
			continue;
		}
		const name = (open[1] ?? "").toLowerCase();
		const attrs = open[2] ?? "";
		const tag = open[0];
		const selfClosing = /\/\s*$/.test(attrs);
		const insideUserContent = state.stack.some((entry) => entry.userContent);
		const isUserContent = hasBooleanAttribute(attrs, "data-user-content");

		if (name === "script") {
			const shouldNonce =
				!insideUserContent &&
				!selfClosing &&
				!hasAttribute(attrs, "src") &&
				!hasAttribute(attrs, "nonce");
			out += shouldNonce ? `${tag.slice(0, -1)} nonce="${nonce}">` : tag;
			index = lt + tag.length;
			if (!selfClosing) {
				const end = findRawTextEnd(fragment, index, "script");
				out += fragment.slice(index, end);
				index = end;
			}
			continue;
		}

		out += tag;
		index = lt + tag.length;
		if (RAW_TEXT_ELEMENTS.has(name) && !selfClosing) {
			const end = findRawTextEnd(fragment, index, name);
			out += fragment.slice(index, end);
			index = end;
			continue;
		}
		if (!VOID_ELEMENTS.has(name) && !selfClosing) {
			state.stack.push({ name, userContent: isUserContent });
		}
	}
	return out;
}

export interface CspPolicyOptions {
	/**
	 * Absolute API base URL the browser may call directly. Only needed when the
	 * client uses an absolute `NUXT_API_URL`; with the default (empty) value the
	 * app talks to the same-origin `/api` proxy, so `connect-src 'self'` covers it.
	 */
	apiUrl?: string;
	/** Relax the policy so vite dev tooling (HMR websocket, eval) keeps working. */
	dev?: boolean;
}

/**
 * Build the Content-Security-Policy value for the frontend HTML document.
 */
export function buildCspPolicy(nonce: string, options: CspPolicyOptions = {}): string {
	const scriptSources = ["'self'", `'nonce-${nonce}'`];
	const connectSources = ["'self'"];
	// Icon.vue renders from a bundled offline lucide subset (assets/icons/lucide.ts,
	// generated by scripts/generate-lucide-icons.mjs), so no iconify CDN is needed
	// at runtime and connect-src can stay locked to 'self'.

	if (options.dev) {
		// vite dev server: HMR over websocket + dynamic import/eval for dev-only code.
		scriptSources.push("'unsafe-inline'", "'unsafe-eval'");
		connectSources.push("ws://localhost:*", "http://localhost:*");
	}

	if (options.apiUrl) {
		try {
			const { origin } = new URL(options.apiUrl);
			if (origin && origin !== "null") connectSources.push(origin);
		} catch {
			// Malformed apiUrl — fall back to the proxied /api path ('self').
		}
	}

	return [
		"default-src 'self'",
		`script-src ${scriptSources.join(" ")}`,
		"style-src 'self' 'unsafe-inline'",
		"img-src 'self' data: blob: https:",
		"font-src 'self' data:",
		`connect-src ${connectSources.join(" ")}`,
		"object-src 'none'",
		"base-uri 'self'",
		"frame-ancestors 'none'",
		"form-action 'self'",
	].join("; ");
}

/** Other security headers applied to the frontend HTML response (parity with the API). */
export const HTML_SECURITY_HEADERS: Record<string, string> = {
	"X-Content-Type-Options": "nosniff",
	"X-Frame-Options": "DENY",
	// X-XSS-Protection is deliberately omitted; modern browsers removed the
	// legacy auditor and OWASP/MDN recommend not sending the header.
	"Referrer-Policy": "strict-origin-when-cross-origin",
	"Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
	"Cross-Origin-Opener-Policy": "same-origin",
	"Strict-Transport-Security": "max-age=31536000; includeSubDomains",
};

/**
 * HTML security headers for one request path. Preview URLs carry a bearer-like
 * token in the path, so they must never leak it through a same-origin Referer
 * (the global policy is origin-only cross-origin but full-path same-origin).
 */
export function securityHeadersForPath(pathname: string): Record<string, string> {
	const path = pathname.split("?", 1)[0] ?? "";
	if (path === "/preview" || path.startsWith("/preview/")) {
		return { ...HTML_SECURITY_HEADERS, "Referrer-Policy": "no-referrer" };
	}
	return HTML_SECURITY_HEADERS;
}
