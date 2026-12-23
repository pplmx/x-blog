/**
 * Single source of truth for the site's static metadata.
 *
 * Imported by nuxt.config.ts (build-time head defaults), the SEO composable,
 * and the dynamic OG/cover image renderer so title/description/OG defaults
 * cannot drift between build config, runtime <head>, and generated images.
 */
export const SITE_META = {
	name: "X-Blog",
	title: "X-Blog — 一个现代化的技术博客系统",
	description:
		"X-Blog 是一个基于 FastAPI + Nuxt 的现代化技术博客系统，支持 Markdown、Mermaid 图表、KaTeX 数学公式、代码高亮、文章分类、标签管理、阅读计数、点赞评论等功能。",
	keywords: "X-Blog, 技术博客, FastAPI, Nuxt, Markdown, Mermaid, KaTeX",
	image: "/api/og?title=X-Blog",
	locale: "zh_CN",
	twitterHandle: "@x_blog",
} as const;
