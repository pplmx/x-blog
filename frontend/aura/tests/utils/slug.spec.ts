/** Slug derivation parity with backend derive_slug(). */
import { describe, expect, it } from "vite-plus/test";

import { generateSlug } from "~~/utils/slug";

describe("generateSlug", () => {
	it("normalizes ASCII titles and preserves numeric slugs", () => {
		expect(generateSlug("Hello, World!")).toBe("hello-world");
		expect(generateSlug("foo_bar")).toBe("foobar");
		expect(generateSlug("2026")).toBe("2026");
	});

	it("falls back to the backend-compatible UTF-16 hash for non-ASCII titles", () => {
		expect(generateSlug("你好")).toBe("post-dzq5");
		expect(generateSlug("🚀")).toBe("post-1202r");
		expect(generateSlug("你好", "page")).toBe("page-dzq5");
		expect(generateSlug("🚀", "series")).toBe("series-1202r");
	});
});
