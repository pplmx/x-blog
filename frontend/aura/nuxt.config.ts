// https://nuxt.com/docs/api/configuration/nuxt-config

import { resolve } from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const rootDir = fileURLToPath(new URL(".", import.meta.url));

// Site-wide constant used in the global head. NOTE: siteDescription is a
// build-time constant (fine in a head), but the URL-dependent tags
// (og:url / og:image / twitter:image / WebSite JSON-LD url) are applied at
// RUNTIME in app.vue via useSiteUrl(): this config is evaluated at
// image BUILD time, where NUXT_SITE_URL is unset (docker-compose sets it at
// runtime only) — baking the fallback here baked "http://localhost:3000" into
// every deployed page's share metadata. Keep the default for
// runtimeConfig.public.siteUrl below; the head reads it per request.
const siteDescription =
	"X-Blog 是一个基于 FastAPI + Nuxt 的现代化技术博客系统，支持 Markdown、Mermaid 图表、KaTeX 数学公式、代码高亮、文章分类、标签管理、阅读计数、点赞评论等功能。";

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
	modules: [],
	nitro: {
		preset: "node-server",
		// Serve pre-compressed JS/CSS/HTML when the proxy does not. Caddy
		// already encodes zstd/gzip in production; this keeps the Node server
		// (and Lighthouse against it) on the same transfer budget.
		compressPublicAssets: { gzip: true, brotli: true },
	},
	// MarkdownContent imports katex.min.css itself. Keeping it out of the
	// global css array makes the stylesheet route-local to post/print pages
	// instead of loading it on every home/search render. Vite still processes
	// the CSS's relative font URLs and emits the KaTeX webfonts with the chunk.
	css: ["~~/assets/css/main.css"],
	app: {
		head: {
			charset: "utf-8",
			viewport: "width=device-width, initial-scale=1",
			title: "X-Blog — 一个现代化的技术博客系统",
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
					content: siteDescription,
				},
				{
					name: "keywords",
					content: "X-Blog, 技术博客, FastAPI, Nuxt, Markdown, Mermaid, KaTeX",
				},
				{ property: "og:title", content: "X-Blog — 一个现代化的技术博客系统" },
				{
					property: "og:description",
					content: "X-Blog 是一个基于 FastAPI + Nuxt 的现代化技术博客系统。",
				},
				{ property: "og:type", content: "website" },
				// og:url / og:image / twitter:image must NOT be baked here — they
				// carry the site URL, which is only known at runtime
				// (runtimeConfig.public.siteUrl). app.vue applies them per request
				// so a deployed image honors the runtime NUXT_SITE_URL.
				{ property: "og:locale", content: "zh_CN" },
				{ name: "twitter:card", content: "summary_large_image" },
				{ name: "twitter:title", content: "X-Blog — 一个现代化的技术博客系统" },
				{
					name: "twitter:description",
					content: "X-Blog 是一个基于 FastAPI + Nuxt 的现代化技术博客系统。",
				},
				{
					name: "twitter:image:alt",
					content: "X-Blog — 一个现代化的技术博客系统",
				},
				{ name: "twitter:site", content: "@x_blog" },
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
			// Optional OpenTimestamps anchor sidecar; pair with backend PUBLICATION_MANIFEST_ANCHOR_ENABLED.
			publicationManifestAnchorEnabled:
				process.env.NUXT_PUBLIC_PUBLICATION_MANIFEST_ANCHOR_ENABLED || "",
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
