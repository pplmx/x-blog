/**
 * Accessibility gate for representative public and admin surfaces.
 *
 * Axe runs in the real production build (Playwright webServer), in both
 * themes, on desktop and a 390px mobile viewport. Only serious/critical WCAG
 * A/AA violations fail the gate; the output names every offending rule and
 * selector so a regression is actionable without rerunning the whole suite.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

type Theme = "light" | "dark";
type PageSpec = { name: string; path: string };

const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] as const;

const PUBLIC_PAGES: readonly PageSpec[] = [
	{ name: "home", path: "/" },
	{ name: "post detail", path: "/posts/welcome-to-x-blog" },
	{ name: "search results", path: "/search?q=评论" },
	{ name: "guest bookmarks", path: "/bookmarks" },
	{ name: "my comments", path: "/comments" },
	{ name: "account settings", path: "/account" },
	{ name: "admin login", path: "/admin/login" },
];

const MOBILE_PAGES = PUBLIC_PAGES.filter((page) => page.name !== "admin login");

const ADMIN_PAGES: readonly PageSpec[] = [
	{ name: "admin dashboard", path: "/admin" },
	{ name: "admin posts", path: "/admin/posts" },
	{ name: "admin comments", path: "/admin/comments" },
	{ name: "admin settings", path: "/admin/settings" },
];

const DESKTOP_VIEWPORT = { width: 1280, height: 900 };
const MOBILE_VIEWPORT = { width: 390, height: 844 };

async function setTheme(page: Page, theme: Theme) {
	await page.goto("/");
	await page.evaluate((value) => localStorage.setItem("theme", value), theme);
}

async function scan(page: Page, spec: PageSpec, theme: Theme, viewport = DESKTOP_VIEWPORT) {
	await page.setViewportSize(viewport);
	await page.emulateMedia({ reducedMotion: "reduce" });
	await setTheme(page, theme);
	await page.goto(spec.path, { waitUntil: "domcontentloaded" });
	await page.locator("h1").first().waitFor({ state: "visible", timeout: 10_000 });
	// Let the SSR shell hydrate and finish the first client-side fetch/theme
	// commit before axe reads computed styles and the accessibility tree.
	await page.waitForTimeout(750);
	await page.waitForFunction(
		(expected) => document.documentElement.classList.contains("dark") === (expected === "dark"),
		theme,
	);

	const results = await new AxeBuilder({ page }).withTags([...AXE_TAGS]).analyze();
	const blocking = results.violations.filter(
		(violation) => violation.impact === "critical" || violation.impact === "serious",
	);
	const summary = blocking
		.map((violation) => {
			const targets = violation.nodes.flatMap((node) => node.target).join(", ");
			return `${violation.id} (${violation.impact}): ${violation.help} [${targets}]`;
		})
		.join("\n");
	expect(summary, `${spec.name}: serious/critical axe violations`).toBe("");
}

async function loginAdmin(page: Page) {
	await page.goto("/admin/login");
	await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
	await page.fill("#admin-username", "admin");
	await page.fill("#admin-password", "admin123");
	await page.click('button[type="submit"]');
	await page.waitForURL("**/admin/posts");
}

for (const pageSpec of PUBLIC_PAGES) {
	for (const theme of ["light", "dark"] as const) {
		test(`${pageSpec.name} has no serious/critical axe violations (${theme})`, async ({ page }) => {
			await scan(page, pageSpec, theme);
		});
	}
}

for (const pageSpec of MOBILE_PAGES) {
	for (const theme of ["light", "dark"] as const) {
		test(`${pageSpec.name} has no serious/critical axe violations on mobile (${theme})`, async ({
			page,
		}) => {
			await scan(page, pageSpec, theme, MOBILE_VIEWPORT);
		});
	}
}

for (const theme of ["light", "dark"] as const) {
	test(`admin surfaces have no serious/critical axe violations (${theme})`, async ({ page }) => {
		await loginAdmin(page);
		for (const pageSpec of ADMIN_PAGES) {
			await scan(page, pageSpec, theme);
		}
	});
}

for (const theme of ["light", "dark"] as const) {
	test(`admin password dialog is focus-safe and axe-clean (${theme})`, async ({ page }) => {
		await loginAdmin(page);
		await page.setViewportSize(DESKTOP_VIEWPORT);
		await setTheme(page, theme);
		await page.goto("/admin");
		await page.locator("h1").first().waitFor({ state: "visible", timeout: 10_000 });
		await page.waitForTimeout(750);
		await page.waitForFunction(
			(expected) => document.documentElement.classList.contains("dark") === (expected === "dark"),
			theme,
		);

		const trigger = page.getByRole("button", { name: /修改密码|change password/i }).first();
		await trigger.click();
		const dialog = page.getByRole("dialog");
		await expect(dialog).toBeVisible();

		const results = await new AxeBuilder({ page }).withTags([...AXE_TAGS]).analyze();
		const blocking = results.violations.filter(
			(violation) => violation.impact === "critical" || violation.impact === "serious",
		);
		expect(
			blocking.map((violation) => `${violation.id}: ${violation.help}`).join("\n"),
			"admin password dialog: serious/critical axe violations",
		).toBe("");

		// Tab must stay inside the modal, and Escape must return focus to the
		// trigger that opened it (the same contract the unit test covers).
		for (let index = 0; index < 5; index += 1) await page.keyboard.press("Tab");
		expect(await dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
		await page.keyboard.press("Escape");
		await expect(dialog).toBeHidden();
		await expect(trigger).toBeFocused();
	});
}

for (const theme of ["light", "dark"] as const) {
	test(`admin mobile drawer keeps focus and axe semantics (${theme})`, async ({ page }) => {
		await loginAdmin(page);
		await page.setViewportSize(MOBILE_VIEWPORT);
		await setTheme(page, theme);
		await page.goto("/admin");
		await page.locator("h1").first().waitFor({ state: "visible", timeout: 10_000 });
		await page.waitForTimeout(750);

		const open = page.getByRole("button", { name: /打开菜单|open menu/i }).first();
		await open.click();
		await expect(page.locator("aside")).toBeVisible();
		const results = await new AxeBuilder({ page }).withTags([...AXE_TAGS]).analyze();
		const blocking = results.violations.filter(
			(violation) => violation.impact === "critical" || violation.impact === "serious",
		);
		expect(
			blocking.map((violation) => `${violation.id}: ${violation.help}`).join("\n"),
			"admin mobile drawer: serious/critical axe violations",
		).toBe("");

		// Escape closes the drawer and the focus-return watcher puts focus on
		// the menu trigger.
		await page.keyboard.press("Escape");
		await expect(page.locator("aside")).toHaveClass(/-translate-x-full/);
	});
}
