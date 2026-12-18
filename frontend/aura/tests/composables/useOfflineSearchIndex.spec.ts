/** Client-side offline full-text index over cached bookmarked posts. */

import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import {
	buildOfflineSearchIndex,
	extractOfflineSearchText,
	makeOfflineSnippet,
	useOfflineSearchIndex,
} from "~~/composables/useOfflineSearchIndex";
import type { Bookmark } from "~~/composables/useBookmarks";

const bookmark = (slug: string): Bookmark => ({
	id: 1,
	title: "Title",
	slug,
	created_at: "2026-01-01T00:00:00Z",
	tags: [],
});

function cachedResponse(html: string) {
	return { ok: true, text: async () => html };
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("extractOfflineSearchText", () => {
	it("extracts normalized text from the article prose and strips scripts/styles", () => {
		const html = `
			<html><head><title>Page title</title><style>.x { color: red }</style></head>
			<body><nav>Site nav</nav>
				<article><div class="prose-config">
					<h1>Hello  World</h1>
					<p>Body <strong>Needle</strong> text.</p>
					<script>window.bad = "noise"</script>
					<noscript>noise</noscript>
				</div></article>
			</body></html>`;
		const text = extractOfflineSearchText(html);
		expect(text).toBe("hello world body needle text.");
		expect(text).not.toContain("noise");
		expect(text).not.toContain("site nav");
	});

	it("falls back to the article when prose-config is absent and handles invalid input", () => {
		expect(extractOfflineSearchText("<article><p>Article body</p></article>")).toBe("article body");
		expect(extractOfflineSearchText("")).toBe("");
		vi.stubGlobal("DOMParser", undefined);
		expect(extractOfflineSearchText("<article>body</article>")).toBe("");
	});
});

describe("buildOfflineSearchIndex", () => {
	it("indexes cached bookmark documents and skips missing/unreadable entries", async () => {
		const match = vi.fn(async (url: string) => {
			if (url.endsWith("/posts/first")) {
				return cachedResponse(
					"<article><div class='prose-config'><p>First body</p></div></article>",
				);
			}
			if (url.endsWith("/posts/broken")) {
				return { ok: true, text: async () => Promise.reject(new Error("boom")) };
			}
			return undefined;
		});
		const open = vi.fn(async () => ({ match }));
		vi.stubGlobal("caches", { open });

		const bookmarks = [bookmark("first"), bookmark("missing"), bookmark("broken")];
		const index = await buildOfflineSearchIndex(bookmarks);
		expect([...index.entries()]).toEqual([["first", "first body"]]);
		expect(open).toHaveBeenCalledWith("xblog-bookmarks-v1");
		expect(match).toHaveBeenCalledTimes(3);
	});

	it("returns an empty index without Cache Storage and survives cache open failures", async () => {
		vi.stubGlobal("caches", undefined);
		expect((await buildOfflineSearchIndex([bookmark("first")])).size).toBe(0);

		const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
		vi.stubGlobal("caches", {
			open: vi.fn(async () => {
				throw new Error("blocked");
			}),
		});
		expect((await buildOfflineSearchIndex([bookmark("first")])).size).toBe(0);
		expect(consoleError).not.toHaveBeenCalled();
		consoleError.mockRestore();
	});
});

describe("makeOfflineSnippet", () => {
	it("windows around the first case-insensitive match", () => {
		const snippet = makeOfflineSnippet("alpha beta NEEDLE gamma delta", "needle", 5);
		expect(snippet).toBe("…beta NEEDLE gamm…");
		expect(makeOfflineSnippet("needle at start", "NEEDLE", 4)).toBe("needle at…");
		expect(makeOfflineSnippet("no match", "needle")).toBeNull();
		expect(makeOfflineSnippet("text", "  ")).toBeNull();
	});
});

describe("useOfflineSearchIndex", () => {
	it("refreshes the map and matches snippets by slug", async () => {
		const match = vi.fn(async (url: string) =>
			url.endsWith("/posts/first")
				? cachedResponse("<div class='prose-config'><p>Goroutine scheduler</p></div>")
				: undefined,
		);
		vi.stubGlobal("caches", { open: vi.fn(async () => ({ match })) });

		const search = useOfflineSearchIndex();
		await search.refresh([bookmark("first")]);
		expect(search.matches("first", "GOROUTINE")).toBe(true);
		expect(search.matches("first", "missing")).toBe(false);
		expect(search.matches("other", "goroutine")).toBe(false);
		expect(search.snippet("first", "scheduler")).toBe("goroutine scheduler");
		expect(search.snippet("other", "scheduler")).toBeNull();
	});
});
