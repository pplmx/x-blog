import { expect, test } from "@playwright/test";

test.describe("Post series (public)", () => {
	test("a series post shows the series chip and in-series navigation", async ({ page }) => {
		await page.goto("/posts/fastapi-dependency-injection-deep-dive");

		// There are two links to /series/fastapi-tour on this post (the header
		// chip and the in-series nav header); scope to the chip with the part
		// label ("第 1 篇", part 1 of 2).
		const chip = page.locator('a[href="/series/fastapi-tour"]').filter({ hasText: "第 1 篇" });
		await expect(chip).toBeVisible();

		// In-series nav: this is part 1 of 2, so only next-in-series exists. The
		// related-posts card also links to the same post, so scope to the nav link
		// carrying the "下一篇" label.
		const nextLink = page
			.locator('a[href="/posts/postgresql-performance-tuning"]')
			.filter({ hasText: "下一篇" });
		await expect(nextLink).toBeVisible();
	});
});
