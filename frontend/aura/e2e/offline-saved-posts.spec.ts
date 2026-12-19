/**
 * Explicit offline saved posts.
 *
 * A guest can save an article for offline reading without bookmarking it or
 * signing in, manage copies on /offline, and reopen the article with the
 * network off even after its runtime-cache copy is gone (the dedicated
 * xblog-offline-posts-v1 cache serves it). Removing it from /offline drops the
 * cache document.
 */

import type { Page } from "@playwright/test";
import { expect, test } from "@playwright/test";

async function swControls(page: Page) {
	await page.goto("/");
	await page.waitForFunction(() => "serviceWorker" in navigator);
	if (await page.evaluate(() => Boolean(navigator.serviceWorker.controller))) return;
	await page.evaluate(async () => {
		await Promise.race([
			navigator.serviceWorker.ready,
			new Promise((resolve) => setTimeout(resolve, 20000)),
		]);
	});
	if (!(await page.evaluate(() => Boolean(navigator.serviceWorker.controller)))) {
		await page.reload();
	}
	await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller), null, {
		timeout: 30000,
	});
}

test("a guest can explicitly save a post offline, manage it, and read it with no network", async ({
	page,
	context,
}) => {
	test.setTimeout(90_000);
	await swControls(page);

	const postLink = page.locator("main a[href*='/posts/']").first();
	await expect(postLink).toBeVisible({ timeout: 15000 });
	const href = await postLink.getAttribute("href");
	expect(href).toBeTruthy();
	await page.goto(href as string);
	await page.waitForURL("**/posts/**");
	const title = (await page.locator("h1").first().textContent())?.trim();

	const saveButton = page.getByTestId("offline-save-button");
	await expect(saveButton).toBeVisible();
	await saveButton.click();
	await expect(saveButton).toContainText("已离线", { timeout: 20000 });
	await page.waitForFunction(
		async (path) => {
			const cache = await window.caches.open("xblog-offline-posts-v1");
			const keys = await cache.keys();
			return keys.some((key) => new URL(key.url).pathname === path);
		},
		href as string,
		{ timeout: 15000 },
	);

	await page.goto("/offline");
	await expect(page.getByTestId("offline-card")).toHaveCount(1, { timeout: 10000 });
	await expect(page.locator(`a[href="${href}"]`).first()).toBeVisible();
	await expect(page.getByTestId("offline-storage")).toContainText("已缓存", { timeout: 10000 });
	await page.waitForFunction(
		() =>
			window.caches
				.open("xblog-offline-v1")
				.then((cache) => cache.keys())
				.then((keys) => keys.some((key) => new URL(key.url).pathname === "/offline")),
		undefined,
		{ timeout: 15000 },
	);

	// Drop only the visited-post runtime copy: the offline open below must be
	// served by the dedicated explicit-offline cache.
	await page.evaluate(async (path) => {
		const cache = await window.caches.open("xblog-offline-v1");
		for (const key of await cache.keys()) {
			if (new URL(key.url).pathname === path) await cache.delete(key.url);
		}
	}, href as string);

	await context.setOffline(true);
	try {
		await page.reload({ waitUntil: "domcontentloaded" });
		await expect(page.getByTestId("offline-card")).toHaveCount(1, { timeout: 20000 });
		await page.locator(`a[href="${href}"]`).first().click();
		await page.waitForURL("**/posts/**", { timeout: 20000 });
		await expect(page.locator("h1").first()).toBeVisible({ timeout: 20000 });
		if (title) {
			await expect(page.locator("h1").first()).toContainText(title);
		}
	} finally {
		await context.setOffline(false);
	}

	await page.goto("/offline");
	await expect(page.getByTestId("offline-card")).toHaveCount(1, { timeout: 10000 });
	await page.locator('[data-testid^="offline-remove-"]').first().click();
	await expect(page.getByTestId("offline-card")).toHaveCount(0, { timeout: 10000 });
	await page.waitForFunction(
		async (path) => {
			const cache = await window.caches.open("xblog-offline-posts-v1");
			const keys = await cache.keys();
			return !keys.some((key) => new URL(key.url).pathname === path);
		},
		href as string,
		{ timeout: 10000 },
	);
});
