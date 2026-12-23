/** Set the per-request nonce CSP header and patch inline scripts in SSR HTML fragments. */
import { randomBytes } from "node:crypto";

import {
	addNonceToInlineScripts,
	buildCspPolicy,
	createNonceRenderState,
	securityHeadersForPath,
} from "../utils/csp";

function makeNonce(): string {
	return randomBytes(18).toString("base64url");
}

// NuxtRenderHTMLContext is a map of fragment-string arrays; any of them may
// contain inline scripts (head: importmap/theme bootstrap/JSON-LD/payload;
// body: teleported or streamed inline scripts).
const FRAGMENT_KEYS = ["head", "bodyPrepend", "body", "bodyAppend"] as const;

export default defineNitroPlugin((nitroApp) => {
	nitroApp.hooks.hook("render:html", (htmlContext, { event }) => {
		const nonce = makeNonce();
		event.context.cspNonce = nonce;

		for (const key of FRAGMENT_KEYS) {
			htmlContext[key] = htmlContext[key].map((fragment) =>
				addNonceToInlineScripts(fragment, nonce),
			);
		}

		const { public: pub } = useRuntimeConfig(event);
		setResponseHeader(
			event,
			"Content-Security-Policy",
			buildCspPolicy(nonce, { apiUrl: pub.apiUrl, dev: import.meta.dev }),
		);
		for (const [name, value] of Object.entries(securityHeadersForPath(event.path))) {
			setResponseHeader(event, name, value);
		}
	});

	// Streaming SSR: patch each chunk so inline scripts that stream down in the
	// body after the shell also carry the same nonce.
	nitroApp.hooks.hook("render:html:chunk", (chunkContext, { event }) => {
		const nonce = (event.context.cspNonce ?? makeNonce()) as string;
		event.context.cspNonce = nonce;
		const context = event.context as { cspNonceState?: ReturnType<typeof createNonceRenderState> };
		context.cspNonceState ??= createNonceRenderState();
		const text = Buffer.from(chunkContext.chunk).toString("utf8");
		const updated = addNonceToInlineScripts(text, nonce, context.cspNonceState);
		if (updated !== text) chunkContext.chunk = Buffer.from(updated);
	});
});
