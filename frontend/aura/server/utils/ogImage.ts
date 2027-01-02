/**
 * Shared renderer for the dynamic social/cover image endpoints.
 *
 * Both endpoints are public, unauthenticated, CPU-heavy (satori + sharp), and
 * interpolate query input into SVG templates — so rate limiting, cache
 * headers, title/site sanitization, font loading, and the PNG/fallback path
 * live here once instead of in each route.
 */
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { H3Event } from "h3";
import { createError, getQuery, getRequestHeader, setResponseStatus } from "h3";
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
// Bounded LRU for rendered PNGs: social crawlers often fetch the same title
// repeatedly; a small byte/entry cap avoids re-running satori+sharp each time.
const IMAGE_CACHE_MAX_ENTRIES = 64;
const IMAGE_CACHE_MAX_BYTES = 24 * 1024 * 1024;
const imageCache = new Map<string, Buffer>();
let imageCacheBytes = 0;

function getCachedImage(key: string): Buffer | undefined {
	const cached = imageCache.get(key);
	if (!cached) return undefined;
	// Move to the most-recently-used end.
	imageCache.delete(key);
	imageCache.set(key, cached);
	return cached;
}

function putCachedImage(key: string, bytes: Buffer): void {
	const previous = imageCache.get(key);
	if (previous) {
		imageCacheBytes -= previous.length;
		imageCache.delete(key);
	}
	imageCache.set(key, bytes);
	imageCacheBytes += bytes.length;
	while (imageCache.size > IMAGE_CACHE_MAX_ENTRIES || imageCacheBytes > IMAGE_CACHE_MAX_BYTES) {
		const oldest = imageCache.entries().next().value as [string, Buffer] | undefined;
		if (!oldest) break;
		imageCache.delete(oldest[0]);
		imageCacheBytes -= oldest[1].length;
	}
}

function ifNoneMatchMatches(ifNoneMatch: string | null, etag: string): boolean {
	if (!ifNoneMatch) return false;
	const weak = (value: string) => value.trim().replace(/^W\//, "");
	const target = weak(etag);
	return ifNoneMatch.split(",").some((candidate) => {
		const value = candidate.trim();
		return value === "*" || weak(value) === target;
	});
}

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
): Promise<Buffer | null> {
	if (
		isRateLimited(`${options.key}:${clientRateIp(event)}`, IMAGE_RATE_LIMIT, IMAGE_RATE_WINDOW_MS)
	) {
		throw createError({ statusCode: 429, statusMessage: "Too many requests" });
	}

	const query = getQuery(event);
	const title = typeof query.title === "string" ? query.title : undefined;
	const site =
		typeof query.site === "string" && query.site.trim().length > 0 ? query.site : SITE_META.name;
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
	const etag = `"${createHash("sha256")
		.update(
			`${options.key}:${options.width}x${options.height}:${props.title}:${props.site}:${type ?? ""}`,
		)
		.digest("hex")
		.slice(0, 24)}"`;
	event.res.setHeader("ETag", etag);
	event.res.setHeader("Vary", "Accept-Encoding");
	if (ifNoneMatchMatches(getRequestHeader(event, "if-none-match") ?? null, etag)) {
		setResponseStatus(event, 304);
		return null;
	}
	const cacheKey = `${options.key}:${options.width}x${options.height}:${props.title}:${props.site}:${type ?? ""}`;
	const cached = getCachedImage(cacheKey);
	if (cached) {
		event.res.setHeader("Content-Type", "image/png");
		event.res.setHeader("Content-Length", cached.length.toString());
		return cached;
	}

	let png: Buffer;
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
		png = await sharp(Buffer.from(svg)).png().toBuffer();
	} catch (error) {
		console.error(`${options.errorLabel} generation failed:`, error);
		try {
			const fallbackSvg = options.buildFallbackSvg(props);
			png = await sharp(Buffer.from(fallbackSvg)).png().toBuffer();
		} catch {
			throw createError({
				statusCode: 500,
				statusMessage: `Failed to generate ${options.errorLabel}`,
			});
		}
	}
	putCachedImage(cacheKey, png);
	event.res.setHeader("Content-Type", "image/png");
	event.res.setHeader("Content-Length", png.length.toString());
	return png;
}
