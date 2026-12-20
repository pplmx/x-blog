/**
 * Dynamic OG Image Generator for X-Blog.
 *
 * Generates PNG images (1200x630) for Open Graph / social sharing with
 * proper Chinese font support (Noto Sans SC). Uses satori for SVG rendering
 * and sharp for SVG→PNG conversion.
 *
 * @example
 *   /api/og?title=测试文章
 *   /api/og?title=Hello World&type=website
 */

import { renderDynamicImage, type ImageTemplateProps } from "../../utils/ogImage";

interface OgTemplateProps {
	title: string;
	site?: string;
	type?: "article" | "website";
}

/**
 * SVG template with a gradient background and two-column layout.
 * Left column: title (wraps automatically). Right column: site name badge.
 */
function ogTemplate(props: OgTemplateProps): string {
	const { title, site = "X-Blog", type = "article" } = props;

	// Gradient background: blue → indigo → purple (matching PostCard.vue)
	const gradients = [
		"from-blue-500 to-indigo-600",
		"from-purple-500 to-pink-600",
		"from-cyan-500 to-blue-600",
		"from-emerald-500 to-teal-600",
		"from-orange-500 to-red-600",
	];
	const hash = title.split("").reduce((acc, char) => acc + char.charCodeAt(0), 0);
	const gradientClasses = gradients[hash % gradients.length];

	// Convert gradient class to actual SVG gradient
	const gradientMap = {
		"from-blue-500 to-indigo-600": ["#3b82f6", "#6366f1"],
		"from-purple-500 to-pink-600": ["#a855f7", "#ec4899"],
		"from-cyan-500 to-blue-600": ["#06b6d4", "#2563eb"],
		"from-emerald-500 to-teal-600": ["#10b981", "#0d9488"],
		"from-orange-500 to-red-600": ["#f97316", "#ef4444"],
	} as const;
	const [startColor, endColor] = (gradientClasses &&
		gradientMap[gradientClasses as keyof typeof gradientMap]) || ["#3b82f6", "#6366f1"];

	return `
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <defs>
    <linearGradient id="bg-gradient" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="${startColor}" />
      <stop offset="100%" stop-color="${endColor}" />
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg-gradient)" />
  <foreignObject x="0" y="0" width="1200" height="630">
    <div xmlns="http://www.w3.org/1999/xhtml" style="display: flex; flex-direction: column; justify-content: center; height: 100%; padding: 80px; box-sizing: border-box; color: white; font-family: 'Noto Sans SC', sans-serif;">
      <span style="font-size: 24px; opacity: 0.9; font-weight: 400; margin-bottom: 32px;">${type === "article" ? "技术文章" : "X-Blog"}</span>
      <h1 style="font-size: 56px; font-weight: 700; line-height: 1.2; margin: 0 0 40px 0; word-break: break-word;">${title}</h1>
      <div style="display: flex; align-items: center; gap: 16px;">
        <span style="font-size: 16px; opacity: 0.8; font-weight: 300;">${site}</span>
      </div>
    </div>
  </foreignObject>
</svg>
`;
}

function ogFallbackTemplate({ title }: ImageTemplateProps): string {
	return `
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <rect width="1200" height="630" fill="#1e293b" />
  <foreignObject x="0" y="0" width="1200" height="630">
    <div xmlns="http://www.w3.org/1999/xhtml" style="display: flex; flex-direction: column; justify-content: center; align-items: center; height: 100%; color: white; font-family: sans-serif; text-align: center; padding: 40px; box-sizing: border-box;">
      <span style="font-size: 48px; font-weight: 700; margin-bottom: 24px;">${title}</span>
      <span style="font-size: 24px; opacity: 0.8;">X-Blog</span>
    </div>
  </foreignObject>
</svg>
`;
}

export default defineEventHandler((event) =>
	renderDynamicImage(event, {
		key: "og",
		width: 1200,
		height: 630,
		cacheMaxAge: 3600,
		cacheStaleWhileRevalidate: 86400,
		errorLabel: "OG image",
		queryType: true,
		buildSvg: ogTemplate,
		buildFallbackSvg: ogFallbackTemplate,
	}),
);
