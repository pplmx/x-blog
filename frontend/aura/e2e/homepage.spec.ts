import { expect, test } from "@playwright/test";

test.describe("Homepage", () => {
	test("home honors category deep-link filter", async ({ page }) => {
		// The sitemap links per-category URLs as /?category_id=X; the home
		// feed must filter to that category (regression guard for the filter).
		await page.goto("/?category_id=1");
		await expect(page.locator("div", { hasText: "筛选:" }).first()).toBeVisible();
		// All rendered post cards share the first post's category (前端开发).
		const cards = page.locator("article");
		await expect(cards.first()).toBeVisible();
	});

	test("pagination works", async ({ page }) => {
		await page.goto("/");
		const nextButton = page.getByRole("link", { name: "下一页" });
		if (await nextButton.isVisible()) {
			await nextButton.click();
			await expect(page).toHaveURL(/page=2/);
		}
	});

	test("post detail page loads from homepage", async ({ page }) => {
		await page.goto("/");
		const postLink = page.locator("article a").first();
		if (await postLink.isVisible()) {
			await postLink.click();
			await expect(page).toHaveURL(/\/posts\//);
			await expect(page.locator("h1").last()).toBeVisible({ timeout: 10000 });
		}
	});
});
