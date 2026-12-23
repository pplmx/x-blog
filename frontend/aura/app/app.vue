<script setup lang="ts">
import ServiceWorkerUpdateBanner from "~~/components/ServiceWorkerUpdateBanner.vue";
import { experimentEnabled } from "~~/utils/experiments";

const { locale, t } = useLang();
const webmentionEnabled = experimentEnabled(
	(useRuntimeConfig().public as Record<string, unknown>).webmentionEnabled,
);

// A tiny hydration marker for e2e synchronization; production behavior is unchanged.
onMounted(() => {
	document.documentElement.dataset.hydrated = "1";
});

// Keep <html lang> in sync with the active locale (reactivity via unhead fn).
useHead({ htmlAttrs: { lang: () => locale.value } });

// Feed auto-discovery: let browsers and feed readers detect the RSS/Atom/JSON
// feeds (proxied by the Nuxt server to /rss/* on the backend). Alongside
// the mixed-language global feeds, advertise the language-scoped feeds that
// match the active UI locale, with localized titles.
useHead(() => {
	const languageLabel = t(`common.feed.languages.${locale.value}`);
	return {
		link: [
			{
				rel: "alternate",
				type: "application/rss+xml",
				title: t("common.feed.rss"),
				href: "/rss/feed.xml",
			},
			{
				rel: "alternate",
				type: "application/feed+json",
				title: t("common.feed.json"),
				href: "/rss/feed.json",
			},
			{
				rel: "alternate",
				type: "application/atom+xml",
				title: t("common.feed.atom"),
				href: "/rss/atom.xml",
			},
			{
				rel: "alternate",
				type: "application/rss+xml",
				title: t("common.feed.podcast"),
				href: "/rss/podcast.xml",
			},
			{
				rel: "alternate",
				type: "application/feed+json",
				title: t("common.feed.podcastJson"),
				href: "/rss/podcast.json",
			},
			{
				rel: "alternate",
				type: "application/rss+xml",
				title: t("common.feed.podcastLanguage", { language: languageLabel }),
				href: `/rss/podcast.xml?lang=${locale.value}`,
			},
			{
				rel: "alternate",
				type: "application/feed+json",
				title: t("common.feed.podcastJsonLanguage", { language: languageLabel }),
				href: `/rss/podcast.json?lang=${locale.value}`,
			},
			{
				rel: "alternate",
				type: "application/rss+xml",
				title: t("common.feed.rssLanguage", { language: languageLabel }),
				href: `/rss/feed.xml?lang=${locale.value}`,
			},
			{
				rel: "alternate",
				type: "application/feed+json",
				title: t("common.feed.jsonLanguage", { language: languageLabel }),
				href: `/rss/feed.json?lang=${locale.value}`,
			},
			{
				rel: "alternate",
				type: "application/atom+xml",
				title: t("common.feed.atomLanguage", { language: languageLabel }),
				href: `/rss/atom.xml?lang=${locale.value}`,
			},
			...(webmentionEnabled
				? [{ rel: "webmention" as const, href: "/api/webmentions" as const }]
				: []),
		],
	};
});

// Resolve URL-dependent head tags from runtime siteUrl (nuxt.config head is
// build-time). Capture eagerly: unhead runs getters outside Nuxt context.
const siteUrl = useSiteUrl();
useHead({
	meta: [
		{ property: "og:url", content: siteUrl },
		{ property: "og:image", content: buildAbsoluteImageUrl(siteConfig.image, siteUrl) },
		{ name: "twitter:image", content: buildAbsoluteImageUrl(siteConfig.image, siteUrl) },
	],
	script: [
		{
			type: "application/ld+json",
			textContent: JSON.stringify(
				buildSiteJsonLd({
					url: siteUrl,
					siteName: siteConfig.name,
					description: siteConfig.description,
				}),
			),
		},
	],
});
</script>

<template>
	<NuxtLayout>
		<NuxtPage />
	</NuxtLayout>
	<ServiceWorkerUpdateBanner />
</template>
