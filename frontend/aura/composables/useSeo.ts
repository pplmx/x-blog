/** Site-wide SEO meta, canonical URLs, and JSON-LD helpers (see `useSeo` / `usePostSeo`). */

import { effectivePublishTs, toIsoUtc } from "./apiDate";

// ─── Types ───────────────────────────────────────────────────────────

/** Minimum post data needed for SEO (matches the Post interface in useApi.ts). */
type SeoContentLanguage = "zh" | "en";

/** Map a content language to the Open Graph locale shape (xx_YY). */
function contentLanguageToOgLocale(language: SeoContentLanguage | string): string {
	return language === "en" ? "en_US" : "zh_CN";
}

interface SeoAlternate {
	hreflang: string;
	/** Site-relative path, e.g. "/posts/my-post" or "/posts/my-post-en". */
	path: string;
}

export interface SeoPostData {
	id: number;
	title: string;
	slug: string;
	language?: string;
	translations?: { language: string; slug: string; title: string }[];
	excerpt?: string | null;
	created_at: string;
	updated_at: string;
	/** Scheduled publication time (null for immediate posts). When set, it is
	 *  the TRUE publish time — JSON-LD/og datePublished must report it, never
	 *  the draft's created_at. */
	publish_at?: string | null;
	cover_image?: string | null;
	audio_url?: string | null;
	audio_duration_seconds?: number | null;
	category?: { id: number; name: string } | null;
	tags: { id: number; name: string }[];
}

/** Minimum page data needed for SEO (matches the public PagePublic contract). */
export interface SeoPageData {
	slug: string;
	title: string;
	language?: string;
	translations?: { language: string; slug: string; title: string }[];
	updated_at?: string | null;
}

/** The post's effective publication timestamp: its scheduled publish_at when
 *  set, else its created_at. Scheduled posts are only publicly visible after
 *  publish_at (crud.is_publicly_visible), so this is when readers actually got
 *  the article — reporting the draft's created_at would mis-date it. Delegates
 *  to the shared apiDate helper so list cards, pages and SEO all draw the same
 * line. */
function effectivePublishAt(post: Pick<SeoPostData, "publish_at" | "created_at">): string {
	return effectivePublishTs(post);
}

/** Article metadata for JSON-LD BlogPosting schema. */
interface ArticleMetadata {
	datePublished: string;
	dateModified: string;
	author: string;
	section: string;
	tags?: string[];
	/** Trail above the article itself (localized home label, category, …).
	 *  Site-relative paths; the article crumb is appended from the canonical
	 *  URL by useSeo. Omit for a flat article with no meaningful trail. */
	breadcrumbs?: BreadcrumbCrumb[];
}

/** One crumb in a breadcrumb trail; `path` is site-relative. */
interface BreadcrumbCrumb {
	name: string;
	path: string;
}

export interface AudioSeoMetadata {
	url: string;
	durationSeconds?: number | null;
}

/** Options for useSeo(). */
export interface SeoOptions {
	/** Page title (used for <title> and og:title). */
	title: string;
	/** Page description (used for meta description and og:description). */
	description?: string;
	/** Page path relative to site root, e.g. "/posts/my-post". May carry query
	 *  (e.g. "/tags?tag_id=5") — the canonical then points at the FILTERED
	 *  content-bearing page, never a contentless index stub. */
	path?: string;
	/** Social share image URL (absolute or relative). */
	image?: string;
	/** Optional podcast/audio attachment metadata for OpenGraph and JSON-LD. */
	audio?: AudioSeoMetadata;
	/** Article metadata — when provided, og:type becomes "article" and JSON-LD is emitted. */
	article?: ArticleMetadata;
	/** Tags for keywords meta and JSON-LD. */
	tags?: string[];
	/** When true, adds robots meta "noindex, follow". */
	noindex?: boolean;
	/** OpenGraph content locale, e.g. "en_US". Defaults to siteConfig.locale
	 *  ("zh_CN") — pages with a UI language switcher pass the active locale so
	 *  an English reader's share preview isn't advertised as Simplified Chinese
	 *  (deep-dive finding). Also drives the localized default keywords. */
	locale?: string;
	/** Other published translation locales, emitted as og:locale:alternate. */
	ogLocaleAlternates?: string[];
	/** hreflang alternate links for translated articles (including x-default). */
	alternates?: SeoAlternate[];
	/** Pagination metadata — when provided, emits <link rel="prev|next">
	 *  pointing at the neighbouring pages (indexable feeds/archives; search is
	 *  noindex). The canonical continues to describe the CURRENT page: page 1
	 *  keeps the query-free path, later pages carry ?page=N. */
	pagination?: {
		/** Current 1-based page number. */
		page: number;
		/** Last page number (0/undefined when the set has one page). */
		totalPages?: number;
		/** Build the current page's canonical path from a page number (page 1
		 *  may drop the param). Used for prev/next hrefs and the canonical when
		 *  page > 1. */
		pagePath: (page: number) => string;
	};
}

// ─── Site config ─────────────────────────────────────────────────────

/** Site-wide SEO configuration shared across all pages and helpers. */
export const siteConfig = {
	name: "X-Blog",
	title: "X-Blog — 一个现代化的技术博客系统",
	description:
		"X-Blog 是一个基于 FastAPI + Nuxt 的现代化技术博客系统，支持 Markdown、Mermaid 图表、KaTeX 数学公式、代码高亮、文章分类、标签管理、阅读计数、点赞评论等功能。",
	image: "/api/og?title=X-Blog",
	locale: "zh_CN",
	twitterHandle: "@x_blog",
};

// ─── Pure builders (no Nuxt dependencies, fully testable) ───────────

/** Default fallback site URL used when runtime config is unavailable. */
export const DEFAULT_SITE_URL = "http://localhost:3000";

/**
 * Build an absolute canonical URL from a site URL and path.
 * Strips trailing slashes (except for the root path).
 */
export function buildCanonicalUrl(path: string, siteUrl?: string): string {
	const base = siteUrl && siteUrl.length > 0 ? siteUrl : DEFAULT_SITE_URL;
	const cleanPath = path.startsWith("/") ? path : `/${path}`;
	const normalized =
		cleanPath !== "/" && cleanPath.endsWith("/") ? cleanPath.slice(0, -1) : cleanPath;
	return `${base}${normalized}`;
}

/**
 * Resolve a relative image URL to an absolute URL using the site URL.
 * Absolute URLs (http:// or https://) are returned as-is.
 */
export function buildAbsoluteImageUrl(image: string, siteUrl?: string): string {
	if (!image || image.length === 0) return "";
	if (image.startsWith("http://") || image.startsWith("https://")) return image;
	const base = siteUrl && siteUrl.length > 0 ? siteUrl : DEFAULT_SITE_URL;
	return `${base}${image.startsWith("/") ? image : `/${image}`}`;
}

/**
 * Build an OG image URL for a given title using the dynamic OG image endpoint.
 * Generates a shareable PNG with proper Chinese font support.
 *
 * @param title  The title to render on the OG image
 * @param siteUrl  The base site URL (defaults to localhost)
 */
export function buildOgImageUrl(title: string, siteUrl?: string): string {
	const base = siteUrl && siteUrl.length > 0 ? siteUrl : DEFAULT_SITE_URL;
	const encodedTitle = encodeURIComponent(title);
	return `${base}/api/og?title=${encodedTitle}`;
}

/**
 * Build a cover image URL for a post using the dynamic cover image endpoint.
 * Generates a beautiful PNG with gradient background and title text.
 *
 * @param title  The post title to render on the cover image
 * @param category  Optional category name (used for color scheme selection)
 * @param siteUrl  The base site URL (defaults to localhost)
 */
function buildCoverImageUrl(title: string, category?: string, siteUrl?: string): string {
	const base = siteUrl && siteUrl.length > 0 ? siteUrl : DEFAULT_SITE_URL;
	const encodedTitle = encodeURIComponent(title);
	const params = category
		? `?title=${encodedTitle}&category=${encodeURIComponent(category)}`
		: `?title=${encodedTitle}`;
	return `${base}/api/cover${params}`;
}

/**
 * Build a canonical <link> object for useHead.
 */
export function buildCanonicalLink(url: string): { rel: string; href: string } {
	return { rel: "canonical", href: url };
}

/**
 * Build BlogPosting JSON-LD structured data for a blog post.
 *
 * @param post        Post data (SeoPostData matching the Post interface)
 * @param options     Additional options: url, siteName, locale
 */
export function buildArticleJsonLd(
	post: SeoPostData,
	options: { url: string; siteName: string; locale?: string },
): Record<string, unknown> {
	const audio = post.audio_url ? buildAudioObject(post) : undefined;
	return {
		"@context": "https://schema.org",
		"@type": "BlogPosting",
		headline: post.title,
		description: post.excerpt || "",
		// JSON-LD requires absolute image URLs; uploaded covers and the OG
		// endpoint return site-relative paths that Google would reject.
		image: post.cover_image ? buildAbsoluteImageUrl(post.cover_image) : undefined,
		author: {
			"@type": "Person",
			name: options.siteName,
		},
		publisher: {
			"@type": "Organization",
			name: options.siteName,
			logo: {
				"@type": "ImageObject",
				url: buildAbsoluteImageUrl(siteConfig.image),
			},
		},
		// schema.org needs an explicit-zone instant; naive-UTC wire timestamps
		// get a "Z" suffix here (toIsoUtc), not in display code.
		datePublished: toIsoUtc(effectivePublishAt(post)),
		dateModified: toIsoUtc(post.updated_at),
		mainEntityOfPage: {
			"@type": "WebPage",
			"@id": options.url,
		},
		articleSection: post.category?.name || "Blog",
		keywords: post.tags.map((t) => t.name).join(", "),
		...(audio ? { audio } : {}),
	};
}

function audioMimeType(url: string): string | undefined {
	const extension = url.split(/[?#]/)[0]?.split(".").pop()?.toLowerCase();
	return { mp3: "audio/mpeg", m4a: "audio/mp4", ogg: "audio/ogg", wav: "audio/wav" }[
		extension ?? ""
	];
}

function buildAudioObject(post: SeoPostData): Record<string, unknown> {
	const mime = audioMimeType(post.audio_url ?? "");
	const duration = toIso8601Duration(post.audio_duration_seconds);
	return {
		"@type": "AudioObject",
		name: post.title,
		contentUrl: buildAbsoluteImageUrl(post.audio_url ?? ""),
		...(mime ? { encodingFormat: mime } : {}),
		...(duration ? { duration } : {}),
	};
}

function toIso8601Duration(seconds: number | null | undefined): string | undefined {
	if (!seconds || !Number.isFinite(seconds) || seconds <= 0) return undefined;
	const total = Math.floor(seconds);
	const hours = Math.floor(total / 3600);
	const minutes = Math.floor((total % 3600) / 60);
	const secs = total % 60;
	let out = "PT";
	if (hours) out += `${hours}H`;
	if (minutes) out += `${minutes}M`;
	if (secs || (!hours && !minutes)) out += `${secs}S`;
	return out;
}

/**
 * Build BreadcrumbList JSON-LD for a trail of fully-qualified crumb URLs.
 *
 * Search engines use this to render the "site › section › article" path under
 * the result instead of a bare URL. Positions are 1-based per schema.org.
 */
export function buildBreadcrumbJsonLd(
	items: { name: string; url: string }[],
): Record<string, unknown> {
	return {
		"@context": "https://schema.org",
		"@type": "BreadcrumbList",
		itemListElement: items.map((item, index) => ({
			"@type": "ListItem",
			position: index + 1,
			name: item.name,
			item: item.url,
		})),
	};
}

// ─── Composables (use Nuxt built-ins) ────────────────────────────────
/**
 * Get the site URL from runtime config.
 * Defaults to http://localhost:3000 for local development.
 */
export function useSiteUrl(): string {
	const config = useRuntimeConfig();
	const url = config.public?.siteUrl;
	return url && url.length > 0 ? url : DEFAULT_SITE_URL;
}

/** Apply SEO meta/OG/Twitter/canonical/JSON-LD via `useHead`; accepts a getter for reactive updates. */
export function useSeo(options: SeoOptions | (() => SeoOptions)): void {
	// Resolve the Nuxt-context value (useRuntimeConfig) eagerly during setup:
	// useHead evaluates its argument lazily outside the component setup scope,
	// so useRuntimeConfig cannot be called from inside the computed getter.
	const siteUrl = useSiteUrl();
	if (typeof options === "function") {
		useHead(computed(() => buildHead(options(), siteUrl)));
		return;
	}
	useHead(buildHead(options, siteUrl));
}

function buildHead(options: SeoOptions, siteUrl: string): Record<string, unknown> {
	const path = options.path || "/";
	// Paginated views canonicalize the CURRENT page — page 1 keeps the
	// query-free path, later pages carry ?page=N so a page-2 share link is not
	// merged onto the index page's canonical.
	const page = options.pagination?.page ?? 1;
	const canonicalPath = options.pagination && page > 1 ? options.pagination.pagePath(page) : path;
	const canonicalUrl = buildCanonicalUrl(canonicalPath, siteUrl);
	const imageUrl = buildAbsoluteImageUrl(options.image || siteConfig.image, siteUrl);
	const description = options.description || siteConfig.description;
	const isArticle = !!options.article;
	// og:locale follows the UI language when the caller passes it:
	// an English reader sharing any page advertises en_US, not the zh_CN
	// default. The localized default keywords follow the same locale.
	const ogLocale = options.locale ?? siteConfig.locale;
	const keywordList =
		options.tags && options.tags.length > 0
			? options.tags.join(", ")
			: options.locale === "en"
				? "X-Blog, tech blog, FastAPI, Nuxt"
				: "X-Blog, 技术博客, FastAPI, Nuxt";

	const meta: Array<{ name?: string; property?: string; content: string }> = [
		{ name: "description", content: description },
		{ name: "keywords", content: keywordList },
		// OpenGraph (use property for og:* per the OpenGraph protocol)
		{ property: "og:title", content: options.title },
		{ property: "og:description", content: description },
		{ property: "og:type", content: isArticle ? "article" : "website" },
		{ property: "og:site_name", content: siteConfig.name },
		{ property: "og:image", content: imageUrl },
		{ property: "og:image:alt", content: options.title },
		{ property: "og:url", content: canonicalUrl },
		{ property: "og:locale", content: ogLocale },
		...Array.from(new Set(options.ogLocaleAlternates ?? [])).map((locale) => ({
			property: "og:locale:alternate",
			content: locale,
		})),
		// Twitter Card
		{ name: "twitter:card", content: "summary_large_image" },
		{ name: "twitter:title", content: options.title },
		{ name: "twitter:description", content: description },
		{ name: "twitter:image", content: imageUrl },
		{ name: "twitter:image:alt", content: options.title },
		{ name: "twitter:site", content: siteConfig.twitterHandle },
	];

	if (options.noindex) {
		meta.push({ name: "robots", content: "noindex, follow" });
	}

	// OpenGraph article metadata: og:type=article benefits from the standard
	// article:published_time / article:modified_time / article:tag properties,
	// which social platforms and rich previews consume for better rendering.
	if (options.article) {
		if (options.audio?.url) {
			meta.push({
				property: "og:audio",
				content: buildAbsoluteImageUrl(options.audio.url, siteUrl),
			});
			const audioType = audioMimeType(options.audio.url);
			if (audioType) meta.push({ property: "og:audio:type", content: audioType });
		}
		if (options.article.datePublished) {
			meta.push({
				property: "article:published_time",
				content: String(toIsoUtc(options.article.datePublished)),
			});
		}
		if (options.article.dateModified) {
			meta.push({
				property: "article:modified_time",
				content: String(toIsoUtc(options.article.dateModified)),
			});
		}
		for (const tag of options.article.tags ?? []) {
			meta.push({ property: "article:tag", content: tag });
		}
	}

	// Pagination rel-links: on an indexable multi-page feed Google
	// treats rel=prev/next as boundary signals that keep deeper pages in the
	// crawl. Page 1 has no prev; the last page has no next.
	const links: Array<{ rel: string; href: string; hreflang?: string }> = [
		buildCanonicalLink(canonicalUrl),
	];
	for (const alternate of options.alternates ?? []) {
		links.push({
			rel: "alternate",
			hreflang: alternate.hreflang,
			href: buildCanonicalUrl(alternate.path, siteUrl),
		});
	}
	if (options.pagination?.totalPages && options.pagination.totalPages > 1) {
		if (page > 1) {
			links.push({
				rel: "prev",
				href: buildCanonicalUrl(options.pagination.pagePath(page - 1), siteUrl),
			});
		}
		if (page < options.pagination.totalPages) {
			links.push({
				rel: "next",
				href: buildCanonicalUrl(options.pagination.pagePath(page + 1), siteUrl),
			});
		}
	}

	const input: Record<string, unknown> = {
		title: options.title,
		meta,
		link: links,
	};

	if (options.article) {
		const scripts: { type: string; textContent: string }[] = [
			{
				type: "application/ld+json",
				textContent: JSON.stringify(
					buildArticleJsonLd(
						{
							id: 0,
							title: options.title,
							slug: "",
							excerpt: description,
							created_at: options.article.datePublished,
							updated_at: options.article.dateModified,
							cover_image: options.image || null,
							audio_url: options.audio?.url ?? null,
							audio_duration_seconds: options.audio?.durationSeconds ?? null,
							category: options.article.section ? { id: 0, name: options.article.section } : null,
							tags: options.article.tags
								? options.article.tags.map((name) => ({ id: 0, name }))
								: [],
						},
						{
							url: canonicalUrl,
							siteName: siteConfig.name,
							locale: siteConfig.locale,
						},
					),
				),
			},
		];
		// Search engines render the crumb trail under a result; the caller
		// supplies the trail above the article (localized home label, category)
		// and the article itself is appended from the canonical URL.
		const trail = options.article.breadcrumbs;
		if (trail?.length) {
			scripts.push({
				type: "application/ld+json",
				textContent: JSON.stringify(
					buildBreadcrumbJsonLd([
						...trail.map((crumb) => ({
							name: crumb.name,
							url: buildCanonicalUrl(crumb.path, siteUrl),
						})),
						{ name: options.title, url: canonicalUrl },
					]),
				),
			});
		}
		input.script = scripts;
	}

	return input;
}

interface LanguageSeo {
	language: SeoContentLanguage;
	ogLocale: string;
	ogLocaleAlternates: string[];
	alternates: SeoAlternate[];
}

/** Build hreflang alternate + OG locale metadata shared by posts and pages. */
function buildLanguageSeo(
	currentLanguage: string | undefined,
	currentSlug: string,
	translations: { language: string; slug: string; title: string }[] | undefined,
	pathPrefix: string,
	defaultLanguage: SeoContentLanguage,
): LanguageSeo {
	const language: SeoContentLanguage = currentLanguage === "en" ? "en" : "zh";
	// Published language variants: self plus the published translations the
	// backend returned. Keep one slug per language (self wins), and only emit
	// alternates when there is at least one other published translation.
	const publishedByLanguage = new Map<string, string>();
	publishedByLanguage.set(language, currentSlug);
	for (const translation of translations ?? []) {
		if (
			(translation.language === "zh" || translation.language === "en") &&
			translation.slug &&
			!publishedByLanguage.has(translation.language)
		) {
			publishedByLanguage.set(translation.language, translation.slug);
		}
	}
	const alternates: SeoAlternate[] = [];
	if (publishedByLanguage.size > 1) {
		for (const [variantLanguage, slug] of publishedByLanguage) {
			alternates.push({ hreflang: variantLanguage, path: `${pathPrefix}/${slug}` });
		}
		const defaultSlug =
			publishedByLanguage.get(defaultLanguage) ?? publishedByLanguage.values().next().value;
		if (defaultSlug) {
			alternates.push({ hreflang: "x-default", path: `${pathPrefix}/${defaultSlug}` });
		}
	}
	const ogLocaleAlternates = Array.from(publishedByLanguage.keys())
		.filter((variantLanguage) => variantLanguage !== language)
		.map((variantLanguage) => contentLanguageToOgLocale(variantLanguage));
	return {
		language,
		ogLocale: contentLanguageToOgLocale(language),
		ogLocaleAlternates,
		alternates,
	};
}

/**
 * Apply SEO metadata for a static page.
 * Emits the page title/description, self canonical, published hreflang
 * alternates + x-default, and content-language OG locale metadata.
 */
export function usePageSeo(
	page: SeoPageData,
	options: { description?: string; defaultLanguage?: SeoContentLanguage } = {},
): void {
	const languageSeo = buildLanguageSeo(
		page.language,
		page.slug,
		page.translations,
		"/pages",
		options.defaultLanguage ?? "zh",
	);
	useSeo({
		title: page.title,
		description: options.description,
		path: `/pages/${page.slug}`,
		locale: languageSeo.ogLocale,
		ogLocaleAlternates: languageSeo.ogLocaleAlternates,
		alternates: languageSeo.alternates,
	});
}

/**
 * Apply SEO metadata for a blog post.
 * Accepts a post object (matching the Post interface from useApi).
 * Sets title, description, og:image (cover or dynamic OG), canonical URL,
 * and emits a BlogPosting JSON-LD script.
 *
 * When the post has a cover_image, it is used as the og:image.
 * Otherwise, a dynamic OG image is generated with the post title (supports
 * Chinese characters via Noto Sans SC font).
 */
export function usePostSeo(
	post: SeoPostData,
	options: { homeLabel?: string; defaultLanguage?: SeoContentLanguage } = {},
): void {
	const siteUrl = useSiteUrl();
	const path = `/posts/${post.slug}`;
	const tags = post.tags.map((t) => t.name);
	const languageSeo = buildLanguageSeo(
		post.language,
		post.slug,
		post.translations,
		"/posts",
		options.defaultLanguage ?? "zh",
	);
	const alternates = languageSeo.alternates;
	const ogLocaleAlternates = languageSeo.ogLocaleAlternates;

	// Use cover_image if available, otherwise generate a dynamic cover/OG image
	const category = post.category?.name;
	const ogImage = post.cover_image || buildCoverImageUrl(post.title, category, siteUrl);

	// Crumb trail above the article: Home › Category (the article crumb is
	// appended by useSeo from the canonical). Categories are addressed by id on
	// /categories — the public post contract carries no category slug.
	const breadcrumbs: BreadcrumbCrumb[] = [];
	if (options.homeLabel) {
		breadcrumbs.push({ name: options.homeLabel, path: "/" });
	}
	if (post.category) {
		breadcrumbs.push({
			name: post.category.name,
			path: `/categories?category_id=${post.category.id}`,
		});
	}

	useSeo({
		title: post.title,
		description: post.excerpt || undefined,
		path,
		image: ogImage,
		tags,
		locale: languageSeo.ogLocale,
		ogLocaleAlternates,
		alternates,
		audio: post.audio_url
			? { url: post.audio_url, durationSeconds: post.audio_duration_seconds ?? null }
			: undefined,
		article: {
			datePublished: effectivePublishAt(post),
			dateModified: post.updated_at,
			author: siteConfig.name,
			section: post.category?.name || "Blog",
			tags,
			breadcrumbs: breadcrumbs.length > 0 ? breadcrumbs : undefined,
		},
	});
}
