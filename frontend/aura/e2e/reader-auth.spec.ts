/**
 * Reader account + cloud bookmarks golden path.
 *
 * The only e2e retained for reader auth: a bookmark made as a guest must
 * survive sign-in and the local→cloud merge over the same-origin proxy.
 * Login form states, 2FA, redirects and audience separation are covered by
 * tests/pages/login.spec.ts, tests/composables/*, backend auth tests.
 */

import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

import { freshEmail, loginReaderViaUi, registerReader } from "./helpers";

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
		const email = freshEmail("reader");
		await registerReader(request, email);
		const href = await bookmarkFirstPost(page);

		// Local bookmark visible while logged out.
		await page.goto("/bookmarks");
		await expect(page.locator(`a[href="${href}"]`).first()).toBeVisible({ timeout: 5000 });

		// Sign in; mergeLocalToCloud keeps it (push + pull union).
		await loginReaderViaUi(page, email);
		await expect(page.locator(`a[href="${href}"]`).first()).toBeVisible({ timeout: 5000 });
	});

	test("full reloads of public pages while signed in hydrate without mismatch", async ({
		page,
		request,
	}) => {
		const email = freshEmail("hydrate");
		await registerReader(request, email);
		await loginReaderViaUi(page, email);

		const hydrationMessages: string[] = [];
		page.on("console", (msg) => {
			if (/hydration|mismatch/i.test(msg.text())) hydrationMessages.push(msg.text());
		});
		page.on("pageerror", (err) => {
			if (/hydration|mismatch/i.test(err.message)) hydrationMessages.push(err.message);
		});

		for (const path of ["/", "/about"]) {
			await page.goto(path);
			await page.reload();
			await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
			await expect(page.locator("main")).toBeVisible();
		}
		expect(hydrationMessages).toEqual([]);
	});
});
