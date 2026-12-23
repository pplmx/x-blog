/** Install the client DOMPurify sanitizer only on routes that render rich HTML.
 *
 * Keeping DOMPurify out of the global client entry preserves the home bundle
 * budget; rich-HTML routes wait for the lazy chunk before rendering so the
 * first hydration pass already uses the allowlist sanitizer. The server
 * equivalent is installed by `server/plugins/sanitize.ts`.
 */
function needsClientSanitizer(path: string): boolean {
	return (
		path === "/search" ||
		path.startsWith("/search/") ||
		path.startsWith("/posts/") ||
		path.startsWith("/pages/") ||
		path.startsWith("/preview/") ||
		path.startsWith("/admin/posts/")
	);
}

export default defineNuxtRouteMiddleware(async (to) => {
	if (!import.meta.client || !needsClientSanitizer(to.path)) return;
	const { getHtmlSanitizer, setHtmlSanitizer } = await import("~~/composables/htmlSanitizer");
	if (getHtmlSanitizer()) return;
	const [{ default: DOMPurify }, { DOMPURIFY_OPTIONS }] = await Promise.all([
		import("dompurify"),
		import("~~/composables/sanitizeHtmlConfig"),
	]);
	setHtmlSanitizer((html) => DOMPurify.sanitize(html, DOMPURIFY_OPTIONS));
});
