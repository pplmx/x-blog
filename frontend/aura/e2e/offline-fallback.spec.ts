/** Offline fallback page: uncached offline navigations get the static page, not a browser error. */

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

test("offline navigation to an uncached page falls back to the static offline page", async ({
	page,
	context,
}) => {
	test.setTimeout(60_000);
	await swControls(page);
	await page.waitForFunction(
		async () => {
			try {
				const cache = await window.caches.open("xblog-offline-fallback-v1");
				const match = await cache.match(`${window.location.origin}/offline.html`);
				return Boolean(match);
			} catch {
				return false;
			}
		},
		undefined,
		{ timeout: 15000 },
	);

	await context.setOffline(true);
	try {
		await page.goto(`/never-cached-${Date.now()}`, { waitUntil: "domcontentloaded" });
		await expect(page.getByTestId("offline-fallback")).toBeVisible();
		await expect(page.locator('a[href="/offline"]')).toBeVisible();
		await expect(page.locator('a[href="/"]')).toBeVisible();
	} finally {
		await context.setOffline(false);
	}
});
