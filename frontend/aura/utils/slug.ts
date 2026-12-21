/** Shared CJK-safe ASCII slug derivation, matching backend derive_slug(). */
export function generateSlug(title: string, prefix: "post" | "page" | "series" = "post"): string {
	let slug = title
		.toLowerCase()
		.replace(/[^a-z0-9\s-]/g, "")
		.replace(/\s+/g, "-")
		.replace(/-+/g, "-")
		.replace(/^-+|-+$/g, "")
		.trim();
	if (!slug) {
		let hash = 0;
		// Iterate UTF-16 code units so non-BMP characters hash identically to
		// the backend's UTF-16LE implementation.
		for (let i = 0; i < title.length; i += 1) {
			hash = (hash * 31 + title.charCodeAt(i)) & 0x7fffffff;
		}
		slug = `${prefix}-${hash.toString(36)}`;
	}
	return slug;
}
