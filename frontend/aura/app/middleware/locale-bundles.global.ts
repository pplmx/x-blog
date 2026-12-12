/**
 * Route-local locale namespaces (see composables/i18n.ts). A page that calls
 * t("account…") / t("admin…") / t("search…") must have those bundles merged
 * before its setup and template run, on SSR and on client-side navigation.
 */
import { loadLocaleBundles } from "~~/composables/i18n";
import { localeBundlesForPath } from "~~/composables/routeLocaleBundles";

export default defineNuxtRouteMiddleware(async (to) => {
	const needed = localeBundlesForPath(to.path);
	if (needed.length > 0) await loadLocaleBundles(needed);
});
