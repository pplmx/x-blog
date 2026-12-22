import { buildSearchFeedHref, type SearchFeedFilters } from "./searchFeed";

export interface SavedSearchOpmlItem extends SearchFeedFilters {
	name: string;
}

function escapeXml(value: string): string {
	let sanitized = "";
	for (const char of value) {
		const code = char.codePointAt(0) ?? 0;
		const valid =
			code === 0x09 ||
			code === 0x0a ||
			code === 0x0d ||
			(code >= 0x20 && code <= 0xd7ff) ||
			(code >= 0xe000 && code <= 0xfffd) ||
			(code >= 0x10000 && code <= 0x10ffff);
		sanitized += valid ? char : "\uFFFD";
	}
	return sanitized
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;")
		.replace(/'/g, "&apos;");
}

/** Build an OPML 2.0 document subscribing to every saved search's RSS feed. */
export function buildSavedSearchesOpml(
	items: readonly SavedSearchOpmlItem[],
	siteUrl: string,
): string {
	const origin = siteUrl.replace(/\/+$/, "");
	const outlines = items
		.map((item) => {
			const xmlUrl = `${origin}${buildSearchFeedHref(item, "rss")}`;
			return `    <outline text="${escapeXml(item.name)}" title="${escapeXml(item.name)}" type="rss" xmlUrl="${escapeXml(xmlUrl)}" />`;
		})
		.join("\n");
	return `<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head>
    <title>X-Blog Saved Searches</title>
  </head>
  <body>
${outlines}
  </body>
</opml>
`;
}
