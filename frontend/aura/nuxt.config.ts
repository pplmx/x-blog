// https://nuxt.com/docs/api/configuration/nuxt-config

import { resolve } from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

import { SITE_META } from "./config/siteMeta";

const rootDir = fileURLToPath(new URL(".", import.meta.url));

// Site-wide constants live in config/siteMeta.ts (shared with useSeo.ts and
// the OG/cover renderer). NOTE: they are build-time constants (fine in a
// static head), but the URL-dependent tags (og:url / og:image / twitter:image
// / WebSite JSON-LD url) are applied at RUNTIME in app.vue via useSiteUrl():
// this config is evaluated at image BUILD time, where NUXT_SITE_URL is unset
// (docker-compose sets it at runtime only) — baking the fallback here baked
// "http://localhost:3000" into every deployed page's share metadata. Keep the
// default for runtimeConfig.public.siteUrl below; the head reads it per
// request.

// NUXT_API_URL leaks into the browser bundle (runtimeConfig.public.apiUrl) and
// makes the browser call the backend cross-origin, bypassing the same-origin
// /api proxy (server/routes/api/[...path].ts). That only works from the exact
// localhost origins in the backend's ALLOWED_ORIGINS — accessing the site via a
// machine IP fails every API call with "Failed to fetch" (CORS preflight). Warn
// at build/dev time so misconfiguration is caught instead of failing at runtime.
if (process.env.NUXT_API_URL && /^https?:\/\//.test(process.env.NUXT_API_URL)) {
	console.warn(
		"[nuxt] NUXT_API_URL is injected into the client bundle and forces cross-origin " +
			"browser→backend calls (CORS). Leave it unset to use the same-origin /api proxy " +
			"(default target http://localhost:18888); for a remote backend set NUXT_PROXY_TARGET " +
			"(server-only) instead. See docs/deployment.md.",
	);
}

export default defineNuxtConfig({
	compatibilityDate: "2025-07-15",
	experimental: { defaults: { nuxtLink: { prefetch: false } } },
	devtools: { enabled: true },
	hooks: {
		// Nuxt 4.7.1's Vite builder still emits the deprecated
		// `css.devSourcemap` option; translate it to Vite 8's replacement so
		// builds stay warning-free until the builder migrates upstream.
		"vite:extendConfig"(config) {
			const legacy = config.css?.devSourcemap;
			if (legacy === undefined) {
				return;
			}
			delete config.css?.devSourcemap;
			const dev = config.dev ?? {};
			if (dev.sourcemap === undefined) {
				dev.sourcemap = { css: Boolean(legacy) };
			} else if (typeof dev.sourcemap === "object") {
				dev.sourcemap.css ??= Boolean(legacy);
			}
			if (!config.dev) {
				Object.assign(config, { dev });
			}
		},
	},
	modules: [],
	// Private/auth-scoped surfaces read localStorage-backed auth/preferences in
	// setup, so render them client-only instead of SSR-ing a guest shell that
	// mismatches the signed-in client hydration. Public pages stay SSR/SEO.
	// Client-only route setup cannot inject a <meta name="robots"> into the
	// SSR shell, so send X-Robots-Tag from the server for every private route.
	routeRules: {
		"/admin/**": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/preview/posts/**": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/account": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/notifications": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/bookmarks": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/history": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/comments": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/liked": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/follows": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/highlights": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/email-change": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/year-review": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/month-review": { ssr: false, headers: { "X-Robots-Tag": "noindex, nofollow" } },
		// Token-bearing / auth-entry routes stay SSR-rendered (their forms and
		// status states are meaningful in the SSR shell) but must never rank.
		"/comment-manage": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/comment-reply-unsubscribe": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/comment-subscribe/**": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		// Public page preview is a token-bearing SSR route (it sets no-store and
		// 404 status server-side); keep the header-only rule so SSR stays on.
		"/preview/pages/**": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/newsletter/confirm": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/newsletter/unsubscribe": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/reset-password": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/forgot-password": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/login": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
		"/offline": { headers: { "X-Robots-Tag": "noindex, nofollow" } },
	},
	nitro: {
		preset: "node-server",
		// Serve pre-compressed JS/CSS/HTML when the proxy does not. Caddy
		// already encodes zstd/gzip in production; this keeps the Node server
		// (and Lighthouse against it) on the same transfer budget.
		compressPublicAssets: { gzip: true, brotli: true },
	},
	// KaTeX (module + stylesheet) is dynamically imported by MarkdownContent
	// only when a formula is actually rendered, so home/search/non-math posts
	// never load the stylesheet or webfonts. Keep the global entry CSS minimal.
	css: ["~~/assets/css/main.css"],
	app: {
		head: {
			charset: "utf-8",
			viewport: "width=device-width, initial-scale=1",
			title: SITE_META.title,
			link: [
				// PWA installability (manifest.webmanifest served from public/):
				// lets a reader "Add to Home Screen" a standalone app shell.
				{ rel: "manifest", href: "/manifest.webmanifest" },
				{ rel: "apple-touch-icon", href: "/icons/icon-192.png" },
				// Print chrome is a non-blocking sheet; keeping it out of the
				// critical entry CSS removes rules no screen ever matches.
				{ rel: "stylesheet", href: "/print.css", media: "print" },
			],
			meta: [
				// PWA installability: the browser theme-color bar matches the
				// app's standalone shell. Keep in sync with the
				// manifest.theme_color (violet brand accent).
				{ name: "theme-color", content: "#7c3aed" },
				{ name: "apple-mobile-web-app-capable", content: "yes" },
				{ name: "apple-mobile-web-app-status-bar-style", content: "default" },
				{
					name: "description",
					content: SITE_META.description,
				},
				{
					name: "keywords",
					content: SITE_META.keywords,
				},
				{ property: "og:title", content: SITE_META.title },
				{
					property: "og:description",
					content: SITE_META.description,
				},
				{ property: "og:type", content: "website" },
				// og:url / og:image / twitter:image must NOT be baked here — they
				// carry the site URL, which is only known at runtime
				// (runtimeConfig.public.siteUrl). app.vue applies them per request
				// so a deployed image honors the runtime NUXT_SITE_URL.
				{ property: "og:locale", content: SITE_META.locale },
				{ name: "twitter:card", content: "summary_large_image" },
				{ name: "twitter:title", content: SITE_META.title },
				{
					name: "twitter:description",
					content: SITE_META.description,
				},
				{
					name: "twitter:image:alt",
					content: SITE_META.title,
				},
				{ name: "twitter:site", content: SITE_META.twitterHandle },
			],
			script: [
				// Pre-paint theme bootstrap — apply the saved/system dark mode to
				// <html> before the Vue app mounts so there is no light-mode FOUC
				// flash on load (the layout only applies it in onMounted).
				// Matches useLang/default.vue: values "dark"/"light"/(system).
				{
					textContent:
						"(function(){try{var t=localStorage.getItem('theme');" +
						"if(t==='light'){return}if(t==='dark'||window.matchMedia('(prefers-color-scheme: dark)').matches){" +
						"document.documentElement.classList.add('dark')}}catch(e){}})();",
					tagPriority: "critical",
				},
			],
		},
	},
	runtimeConfig: {
		public: {
			apiUrl: process.env.NUXT_API_URL || "",
			siteUrl: process.env.NUXT_SITE_URL || "http://localhost:3000",
			// Webmention discovery link; pair with backend WEBMENTION_ENABLED.
			webmentionEnabled: process.env.NUXT_PUBLIC_WEBMENTION_ENABLED || "",
			// Outbound Webmention sender; pair with backend WEBMENTION_OUTBOX_ENABLED.
			webmentionOutboxEnabled: process.env.NUXT_PUBLIC_WEBMENTION_OUTBOX_ENABLED || "",
			// AI translation draft generation; pair with backend AI_TRANSLATION_ENABLED.
			aiTranslationEnabled: process.env.NUXT_PUBLIC_AI_TRANSLATION_ENABLED || "",
			// AI excerpt suggestion; pair with backend AI_SUMMARY_ENABLED.
			aiSummaryEnabled: process.env.NUXT_PUBLIC_AI_SUMMARY_ENABLED || "",
			// AI editorial review suggestions; pair with backend AI_REVIEW_ENABLED.
			aiReviewEnabled: process.env.NUXT_PUBLIC_AI_REVIEW_ENABLED || "",
			// Walletless signed publication manifests; pair with backend PUBLICATION_MANIFEST_ENABLED.
			publicationManifestEnabled: process.env.NUXT_PUBLIC_PUBLICATION_MANIFEST_ENABLED || "",
			// Public post update summaries; pair with backend POST_UPDATES_ENABLED.
			postUpdatesEnabled: process.env.NUXT_PUBLIC_POST_UPDATES_ENABLED || "",
		},
	},
	// Nuxt 4's srcDir is app/, so the default composables scan looks in
	// app/composables and misses the project composables in rootDir/composables
	// (useUpload, useI18n, useBookmarks, ...). Pages that relied on
	// auto-import (e.g. the post editor's useUpload) crashed at runtime with
	// "useUpload is not defined" in the production build.
	imports: {
		dirs: [resolve(rootDir, "composables")],
	},
	components: [
		{
			prefix: "",
			path: resolve(rootDir, "components"),
			pathPrefix: false,
		},
	],
	vite: {
		resolve: {
			alias: {
				"~~": resolve(rootDir),
				// tailwindcss exports its CSS entry only under the "style"
				// condition; Vite's SSR css import resolution doesn't apply it,
				// so `@import "tailwindcss"` resolved to a nonexistent
				// relative path and the production build failed (ENOENT).
				tailwindcss: resolve(rootDir, "node_modules/tailwindcss/index.css"),
			},
		},
	},
	postcss: {
		plugins: {
			// Explicit postcss-import with node_modules resolution: the SSR
			// build's css pipeline otherwise tries to open bare specifiers
			// like "tailwindcss" as relative files and fails the build
			// (ENOENT .../tailwindcss).
			"postcss-import": {
				resolve(id: string, basedir: string) {
					if (id.startsWith(".") || id.startsWith("/")) {
						return resolve(basedir, id);
					}
					return require.resolve(id, { paths: [basedir] });
				},
			},
			"@tailwindcss/postcss": {},
			autoprefixer: {},
		},
	},
});
