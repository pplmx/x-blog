/** Install the server-side parser allowlist sanitizer before SSR renders. */
import sanitizeHtml from "sanitize-html";

import { setHtmlSanitizer } from "~~/composables/htmlSanitizer";
import { SANITIZE_OPTIONS } from "~~/composables/sanitizeHtmlConfig";

export default defineNitroPlugin(() => {
	setHtmlSanitizer((html) => sanitizeHtml(html, SANITIZE_OPTIONS));
});
