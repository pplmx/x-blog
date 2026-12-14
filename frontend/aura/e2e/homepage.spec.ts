import { expect, test } from "@playwright/test";

test.describe("Homepage", () => {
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
