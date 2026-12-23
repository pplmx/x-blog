/**
 * Shared renderer for the dynamic social/cover image endpoints.
 *
 * Both endpoints are public, unauthenticated, CPU-heavy (satori + sharp), and
 * interpolate query input into SVG templates — so rate limiting, cache
 * headers, title/site sanitization, font loading, and the PNG/fallback path
 * live here once instead of in each route.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { H3Event } from "h3";
import { createError, getQuery } from "h3";
import satori from "satori";
import sharp from "sharp";

import { SITE_META } from "../../config/siteMeta";
import { clientRateIp } from "./clientIp";
import { escapeXml, sanitizeImageTitle } from "./imageTitle";
import { isRateLimited } from "./simpleRateLimit";

const FONT_PATH = join(process.cwd(), "assets/fonts/NotoSansSC-Regular.otf");

let fontBuffer: Buffer | null = null;

/** Lazily load the bundled Chinese font (empty fallback still renders Latin). */
function getFontBuffer(): Buffer {
	if (fontBuffer) return fontBuffer;
	try {
		fontBuffer = readFileSync(FONT_PATH);
	} catch {
		fontBuffer = Buffer.alloc(0);
	}
	return fontBuffer;
}

export const DEFAULT_IMAGE_TITLE = SITE_META.title;

export const IMAGE_RATE_LIMIT = 30;
export const IMAGE_RATE_WINDOW_MS = 60_000;

export interface ImageTemplateProps {
	title: string;
	site: string;
	type?: "article" | "website";
}

export interface DynamicImageOptions {
	key: "og" | "cover";
	width: number;
	height: number;
	cacheMaxAge: number;
	cacheStaleWhileRevalidate: number;
	/** Human-readable label used in error logs/fallback messages. */
	errorLabel: string;
	/** Parse `?type=website` (OG only). */
	queryType?: boolean;
	buildSvg: (props: ImageTemplateProps) => string;
	buildFallbackSvg: (props: ImageTemplateProps) => string;
}

/** Render (or fall back to) a PNG, setting cache and content headers. */
export async function renderDynamicImage(
	event: H3Event,
	options: DynamicImageOptions,
): Promise<Buffer> {
	if (
		isRateLimited(`${options.key}:${clientRateIp(event)}`, IMAGE_RATE_LIMIT, IMAGE_RATE_WINDOW_MS)
	) {
		throw createError({ statusCode: 429, statusMessage: "Too many requests" });
	}

	const query = getQuery(event);
	const title = typeof query.title === "string" ? query.title : undefined;
	const site = typeof query.site === "string" ? query.site : SITE_META.name;
	const type = options.queryType ? (query.type === "website" ? "website" : "article") : undefined;

	event.res.setHeader(
		"Cache-Control",
		`public, max-age=${options.cacheMaxAge}, stale-while-revalidate=${options.cacheStaleWhileRevalidate}`,
	);
	event.res.setHeader("CDN-Cache-Control", `public, max-age=${options.cacheMaxAge}`);

	// Sanitize + XML-escape before the title reaches the SVG template: raw
	// input could inject SVG markup or break satori's parser; both title and
	// site are length-bounded so one request can't drive unbounded CPU/RAM.
	const props: ImageTemplateProps = {
		title: escapeXml(sanitizeImageTitle(title && title.length > 0 ? title : DEFAULT_IMAGE_TITLE)),
		site: escapeXml(sanitizeImageTitle(site)),
		type,
	};

	try {
		const svg = await satori(options.buildSvg(props), {
			width: options.width,
			height: options.height,
			fonts: [
				{
					name: "Noto Sans SC",
					data: getFontBuffer(),
					weight: 400,
					style: "normal",
				},
			],
		});
		const png = await sharp(Buffer.from(svg)).png().toBuffer();
		event.res.setHeader("Content-Type", "image/png");
		event.res.setHeader("Content-Length", png.length.toString());
		return png;
	} catch (error) {
		console.error(`${options.errorLabel} generation failed:`, error);
		try {
			const fallbackSvg = options.buildFallbackSvg(props);
			const fallbackPng = await sharp(Buffer.from(fallbackSvg)).png().toBuffer();
			event.res.setHeader("Content-Type", "image/png");
			event.res.setHeader("Content-Length", fallbackPng.length.toString());
			return fallbackPng;
		} catch {
			throw createError({
				statusCode: 500,
				statusMessage: `Failed to generate ${options.errorLabel}`,
			});
		}
	}
}
