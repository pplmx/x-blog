/**
 * Search filters + sort journey.
 *
 * Pins the search-refinement surface: the filter bar renders on the search
 * page and wiring a category/sort into the URL refetches via the backend
 * proxy; the API contract (category narrowing, unknown-category empty result,
 * deterministic sort orders) is asserted through the same proxy the browser
 * uses.
 */

import { expect, test } from "@playwright/test";

// A two-character CJK token that appears in the demo content; one-character
// CJK queries are rejected by the search API (they have no index accelerator).
const TERM = "评论";

test.describe("Search filters + sort", () => {
	test("the filter bar renders and category selection updates the URL", async ({ page }) => {
		await page.goto(`/search?q=${encodeURIComponent(TERM)}`);
		const select = page.locator("select").first(); // category select
		await expect(select).toBeVisible();

		const option = select.locator('option:not([value=""])').first();
		const category = await option.getAttribute("value");
		expect(category).toBeTruthy();
		await select.selectOption(category as string);
		// URLSearchParams serializes spaces as "+", not %20; assert the decoded
		// query value so either wire encoding stays valid.
		await expect.poll(() => new URL(page.url()).searchParams.get("category")).toBe(category);
	});

	test("category filter narrows results to that category only", async ({ request }) => {
		const cats = await (await request.get("/api/categories")).json();
		expect(cats.length).toBeGreaterThan(0);
		const category = cats[0].name;

		const narrowed = await request.get(
			`/api/search?q=${encodeURIComponent(TERM)}&category=${encodeURIComponent(category)}&limit=50`,
		);
		expect(narrowed.ok()).toBeTruthy();
		const items = (await narrowed.json()).items as Array<{ category?: { name: string } | null }>;
		for (const post of items) {
			expect(post.category?.name).toBe(category);
		}

		// An unknown category yields zero results (no error), even though the
		// unfiltered query matches content.
		const unknown = await request.get(`/api/search?q=${encodeURIComponent(TERM)}&category=不存在`);
		expect(unknown.ok()).toBeTruthy();
		expect(((await unknown.json()) as { items: unknown[] }).items).toEqual([]);
	});

	test("sort orders are applied deterministically", async ({ request }) => {
		const inner = (await (
			await request.get(`/api/search?q=${encodeURIComponent(TERM)}&limit=50`)
		).json()) as {
			items: Array<{ views: number; created_at: string; publish_at: string | null }>;
		};

		const views = await request.get(
			`/api/search?q=${encodeURIComponent(TERM)}&sort=views&limit=50`,
		);
		const newest = await request.get(
			`/api/search?q=${encodeURIComponent(TERM)}&sort=newest&limit=50`,
		);
		const oldest = await request.get(
			`/api/search?q=${encodeURIComponent(TERM)}&sort=oldest&limit=50`,
		);
		expect(views.ok() && newest.ok() && oldest.ok()).toBeTruthy();

		const viewsItems = (await views.json()).items as Array<{ views: number }>;
		for (let i = 1; i < viewsItems.length; i++) {
			expect(viewsItems[i - 1].views).toBeGreaterThanOrEqual(viewsItems[i].views);
		}
		// newest/oldest sort by EFFECTIVE publish time (publish_at ?? created_at,
		//) — the same key feeds/archive/sitemap order on, and a scheduled
		// post that has gone live must rank by when it appeared, not by its older
		// draft created_at. A raw created_at assertion silently fails once a
		// seeded scheduled post passes its publish date.
		const effective = (p: { created_at: string; publish_at: string | null }) =>
			new Date(p.publish_at ?? p.created_at).getTime();
		const newestItems = (await newest.json()).items as Array<{
			created_at: string;
			publish_at: string | null;
		}>;
		for (let i = 1; i < newestItems.length; i++) {
			expect(effective(newestItems[i - 1])).toBeGreaterThanOrEqual(effective(newestItems[i]));
		}
		const oldestItems = (await oldest.json()).items as Array<{
			created_at: string;
			publish_at: string | null;
		}>;
		expect(oldestItems.length).toBe(inner.items.length);
		for (let i = 1; i < oldestItems.length; i++) {
			expect(effective(oldestItems[i - 1])).toBeLessThanOrEqual(effective(oldestItems[i]));
		}
	});
});
