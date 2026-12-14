/**
 * Reader account + cloud bookmarks golden path.
 *
 * The only e2e retained for reader auth: a bookmark made as a guest must
 * survive sign-in and the local→cloud merge over the same-origin proxy.
 * Login form states, 2FA, redirects and audience separation are covered by
 * tests/pages/login.spec.ts, tests/composables/*, backend auth tests.
 */

import { expect, test } from "@playwright/test";
import type { APIRequestContext, Page } from "@playwright/test";

let emailCounter = 0;
function freshEmail(): string {
	emailCounter += 1;
	return `reader-${Date.now()}-${emailCounter}@example.com`;
}
const PASSWORD = "e2epass123";

async function registerReader(request: APIRequestContext, email: string) {
	const resp = await request.post("/api/reader/register", {
		data: { email, password: PASSWORD, display_name: "E2E Reader" },
	});
	expect(resp.status()).toBe(201);
	return (await resp.json()) as { access_token: string; reader: { id: number; email: string } };
}

/** Open the first published post page and bookmark it via its detail button. */
async function bookmarkFirstPost(page: Page): Promise<string> {
	await page.goto("/");
	const postLink = page.locator("main a[href*='/posts/']").first();
	await postLink.waitFor({ state: "visible" });
	await expect(postLink).toHaveAttribute("href", /\/posts\//);
	const href = (await postLink.getAttribute("href")) as string;
	await page.goto(href);
	await page.locator("button[title='收藏文章']").first().scrollIntoViewIfNeeded();
	await page.waitForTimeout(300);
	await page.locator("button[title='收藏文章']").first().click();
	await expect(page.locator("button[title*='取消收藏']").first()).toBeVisible({ timeout: 5000 });
	return href;
}

test.describe("Reader accounts + cloud bookmarks", () => {
	test("bookmark made while logged out appears on /bookmarks before and after sign-in", async ({
		page,
		request,
	}) => {
		const email = freshEmail();
		await registerReader(request, email);
		const href = await bookmarkFirstPost(page);

		// Local bookmark visible while logged out.
		await page.goto("/bookmarks");
		await expect(page.locator(`a[href="${href}"]`).first()).toBeVisible({ timeout: 5000 });

		// Sign in; mergeLocalToCloud keeps it (push + pull union).
		await page.goto("/login");
		await page.locator("main input[type='email']").fill(email);
		await page.locator('input[type="password"]').fill(PASSWORD);
		await page.locator("main form").press("Enter");
		await page.waitForURL("**/bookmarks");
		await expect(page.locator(`a[href="${href}"]`).first()).toBeVisible({ timeout: 5000 });
	});
});
