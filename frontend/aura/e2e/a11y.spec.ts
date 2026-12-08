/**
 * Accessibility gate for representative public and admin surfaces.
 *
 * Axe runs in the real production build (Playwright webServer), in both
 * themes. Only serious/critical WCAG A/AA violations fail the gate; the
 * output names every offending rule and selector so a regression is
 * actionable without rerunning the whole suite.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

type Theme = "light" | "dark";

const PAGES = [
	{ name: "home", path: "/" },
	{ name: "post detail", path: "/posts/welcome-to-x-blog" },
	{ name: "search results", path: "/search?q=评论" },
	{ name: "guest bookmarks", path: "/bookmarks" },
	{ name: "admin login", path: "/admin/login" },
] as const;

async function scan(page: import("@playwright/test").Page, path: string, theme: Theme) {
	await page.emulateMedia({ reducedMotion: "reduce" });
	await page.goto("/");
	await page.evaluate((value) => localStorage.setItem("theme", value), theme);
	await page.goto(path, { waitUntil: "domcontentloaded" });
	await page.locator("h1").first().waitFor({ state: "visible", timeout: 10_000 });
	// Let the SSR shell hydrate and finish the first client-side fetch/theme
	// commit before axe reads computed styles and the accessibility tree.
	await page.waitForTimeout(750);
	await page.waitForFunction(
		(expected) => document.documentElement.classList.contains("dark") === (expected === "dark"),
		theme,
	);

	const results = await new AxeBuilder({ page })
		.withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
		.analyze();
	const blocking = results.violations.filter(
		(violation) => violation.impact === "critical" || violation.impact === "serious",
	);
	const summary = blocking
		.map((violation) => {
			const targets = violation.nodes.flatMap((node) => node.target).join(", ");
			return `${violation.id} (${violation.impact}): ${violation.help} [${targets}]`;
		})
		.join("\n");
	expect(summary, "serious/critical axe violations").toBe("");
}

async function loginAdmin(page: import("@playwright/test").Page) {
	await page.goto("/admin/login");
	await page.fill("#admin-username", "admin");
	await page.fill("#admin-password", "admin123");
	await page.click('button[type="submit"]');
	await page.waitForURL("**/admin/posts");
}

for (const { name, path } of PAGES) {
	for (const theme of ["light", "dark"] as const) {
		test(`${name} has no serious/critical axe violations (${theme})`, async ({ page }) => {
			await scan(page, path, theme);
		});
	}
}

for (const theme of ["light", "dark"] as const) {
	test(`admin dashboard has no serious/critical axe violations (${theme})`, async ({ page }) => {
		await loginAdmin(page);
		await scan(page, "/admin", theme);
	});
}
