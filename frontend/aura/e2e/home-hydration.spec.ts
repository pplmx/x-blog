import { expect, test } from "@playwright/test";

test("the server-rendered feed hydrates on visibility and paginates", async ({ page }) => {
	await page.goto("/");
	await expect(page.locator("article")).toHaveCount(10);

	const pager = page.getByRole("button", { name: "2", exact: true });
	await pager.scrollIntoViewIfNeeded();
	await pager.click();

	await expect(page).toHaveURL(/\?page=2/);
	await expect(page.locator("article")).toHaveCount(10);
});
