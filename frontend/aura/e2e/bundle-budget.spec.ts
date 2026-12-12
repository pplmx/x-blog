/**
 * Initial-load JavaScript budgets.
 *
 * The build intentionally ships heavy Mermaid/KaTeX code as lazy chunks: those
 * chunks belong to readers who actually reach a diagram or formula, not to a
 * blank home page. Counting every emitted chunk would punish that design, so
 * this spec measures only the scripts the browser actually requests for a
 * representative route and fails when a route starts eagerly pulling in a
 * heavy library.
 *
 * Budgets are current decoded bytes + ~15% headroom; they are a regression
 * guard, not a target. Re-measure after an intentional bundle change instead
 * of silently widening them.
 */
import { expect, test, type Page } from "@playwright/test";

const BUDGETS = [
	{ path: "/", name: "home", maxDecodedBytes: 510_000 },
	{ path: "/search?q=评论", name: "search", maxDecodedBytes: 600_000 },
	{ path: "/posts/welcome-to-x-blog", name: "post", maxDecodedBytes: 1_100_000 },
	{ path: "/posts/prose-only-demo", name: "prose", maxDecodedBytes: 800_000 },
] as const;

async function scriptBytes(page: Page) {
	return page.evaluate(() => {
		const resources = performance
			.getEntriesByType("resource")
			.filter(
				(entry): entry is PerformanceResourceTiming =>
					entry instanceof PerformanceResourceTiming &&
					(entry.initiatorType === "script" || entry.name.endsWith(".js")),
			)
			.map((entry) => ({
				name: entry.name.split("/").pop() ?? entry.name,
				decoded: entry.decodedBodySize,
				transfer: entry.transferSize,
			}));
		return {
			decoded: resources.reduce((sum, entry) => sum + entry.decoded, 0),
			transfer: resources.reduce((sum, entry) => sum + entry.transfer, 0),
			resources: resources.sort((a, b) => b.decoded - a.decoded),
		};
	});
}

for (const budget of BUDGETS) {
	test(`${budget.name} initial JS stays within budget`, async ({ page }, testInfo) => {
		await page.goto(budget.path, { waitUntil: "load" });
		await page.locator("main, h1").first().waitFor({ state: "visible", timeout: 10_000 });
		// Late route chunks are requested after hydration; make sure they have
		// landed before reading the resource timeline.
		await page.waitForTimeout(1500);

		const bytes = await scriptBytes(page);
		await testInfo.attach(`${budget.name}-js-budget.json`, {
			body: JSON.stringify(bytes, null, 2),
			contentType: "application/json",
		});

		expect(
			bytes.decoded,
			`${budget.name} loaded ${bytes.decoded.toLocaleString()} decoded JS bytes; budget ${budget.maxDecodedBytes.toLocaleString()}`,
		).toBeLessThanOrEqual(budget.maxDecodedBytes);
	});
}
