import type { Page } from "@playwright/test";

/**
 * Wait until the service worker has registered and controls the page.
 * The first install only starts controlling after a reload; the readiness
 * race avoids reloading before activation completes under full-suite load.
 */
export async function swControls(page: Page): Promise<void> {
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
