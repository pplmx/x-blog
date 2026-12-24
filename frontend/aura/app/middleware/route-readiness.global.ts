/** Load route-local locale namespaces and (on rich-HTML client routes) the
 *  lazy DOMPurify sanitizer in parallel before page setup.
 *
 * Previously two global middlewares awaited their dynamic chunks serially on
 * every first navigation; combining them lets both imports overlap while
 * preserving the same readiness guarantees (bundles before template/setup,
 * sanitizer before hydration).
 */
import { loadLocaleBundles } from "~~/composables/i18n";
import { localeBundlesForPath } from "~~/composables/routeLocaleBundles";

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

async function ensureClientSanitizer(): Promise<void> {
	const { getHtmlSanitizer, setHtmlSanitizer } = await import("~~/composables/htmlSanitizer");
	if (getHtmlSanitizer()) return;
	const [{ default: DOMPurify }, { DOMPURIFY_OPTIONS }] = await Promise.all([
		import("dompurify"),
		import("~~/composables/sanitizeHtmlConfig"),
	]);
	setHtmlSanitizer((html) => DOMPurify.sanitize(html, DOMPURIFY_OPTIONS));
}

export default defineNuxtRouteMiddleware(async (to) => {
	const needed = localeBundlesForPath(to.path);
	const localePromise = needed.length > 0 ? loadLocaleBundles(needed) : Promise.resolve();
	const sanitizePromise =
		import.meta.client && needsClientSanitizer(to.path)
			? ensureClientSanitizer()
			: Promise.resolve();
	await Promise.all([localePromise, sanitizePromise]);
});
