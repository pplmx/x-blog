/**
 * Theme visual regression.
 *
 * The app switches Tailwind's `dark:` variant through a class on <html>; a
 * broken variant once left dark pages white while the text was still light.
 * Axe catches contrast but not a surface that silently keeps its light
 * background/border. This spec snapshots the computed colors of stable
 * surfaces in both themes, attaches a viewport screenshot for visual review,
 * and keeps a pixel baseline for the static admin-login page.
 *
 * Pixel baselines are generated on Linux (the CI runner). The style snapshots
 * are platform-independent and run everywhere.
 */
import { expect, test, type Page } from "@playwright/test";

type Theme = "light" | "dark";
type ProbeMap = Record<string, string>;

const PAGES: Array<{ name: string; path: string; probes: ProbeMap; pixel?: boolean }> = [
	{
		name: "home",
		path: "/",
		probes: {
			layout: ".min-h-screen",
			header: "header",
			main: "main",
			card: "article",
			cardTitle: "article h2",
			footer: "footer",
		},
	},
	{
		name: "post",
		path: "/posts/welcome-to-x-blog",
		probes: {
			layout: ".min-h-screen",
			header: "header",
			main: "main",
			title: "h1",
			content: ".markdown-content",
			contentHeading: ".markdown-content h2",
			codeBlock: ".markdown-content pre",
		},
	},
	{
		name: "search",
		path: "/search?q=评论",
		probes: {
			layout: ".min-h-screen",
			header: "header",
			main: "main",
			title: "h1",
			searchInput: 'main input[type="search"]',
			resultCard: "main .rounded-xl",
		},
	},
	{
		name: "admin-login",
		path: "/admin/login",
		pixel: true,
		probes: {
			layout: ".min-h-screen",
			card: ".max-w-md",
			title: "h1",
			form: "form",
			username: "#admin-username",
			password: "#admin-password",
		},
	},
];

const STYLE_PROPS = [
	"backgroundColor",
	"color",
	"borderTopColor",
	"borderBottomColor",
	"borderLeftColor",
	"borderRightColor",
	"fontSize",
	"lineHeight",
	"opacity",
] as const;

async function applyTheme(page: Page, path: string, theme: Theme) {
	await page.emulateMedia({ reducedMotion: "reduce" });
	await page.goto("/");
	await page.evaluate((value) => localStorage.setItem("theme", value), theme);
	await page.goto(path, { waitUntil: "domcontentloaded" });
	await page.locator("main, h1").first().waitFor({ state: "visible", timeout: 10_000 });
	await page.waitForTimeout(750);
	await page.waitForFunction(
		(expected) => document.documentElement.classList.contains("dark") === (expected === "dark"),
		theme,
	);
}

async function readStyles(page: Page, probes: ProbeMap) {
	return page.evaluate(
		({ selectors, properties }) => {
			const result: Record<string, Record<string, string> | null> = {};
			for (const [name, selector] of Object.entries(selectors)) {
				const element = document.querySelector(selector);
				if (!element) {
					result[name] = null;
					continue;
				}
				const style = getComputedStyle(element);
				result[name] = Object.fromEntries(
					properties.map((property) => {
						const cssName = property.replace(/[A-Z]/g, (char) => `-${char.toLowerCase()}`);
						return [property, style.getPropertyValue(cssName)];
					}),
				);
			}
			return {
				htmlClass: document.documentElement.className,
				body: {
					backgroundColor: getComputedStyle(document.body).backgroundColor,
					color: getComputedStyle(document.body).color,
				},
				probes: result,
			};
		},
		{ selectors: probes, properties: [...STYLE_PROPS] },
	);
}

for (const pageDef of PAGES) {
	for (const theme of ["light", "dark"] as const) {
		test(`${pageDef.name} keeps its theme surfaces (${theme})`, async ({ page }, testInfo) => {
			await page.setViewportSize({ width: 1280, height: 900 });
			await applyTheme(page, pageDef.path, theme);

			const styles = await readStyles(page, pageDef.probes);
			for (const [name, value] of Object.entries(styles.probes)) {
				expect(value, `${pageDef.name}: missing probe ${name}`).not.toBeNull();
			}
			expect(JSON.stringify(styles, null, 2)).toMatchSnapshot(`${pageDef.name}-${theme}.json`);

			// The root class is the source of truth the rest of the snapshot
			// confirms actually reached computed styles.
			expect(styles.htmlClass.includes("dark")).toBe(theme === "dark");

			await testInfo.attach(`${pageDef.name}-${theme}.png`, {
				body: await page.screenshot({ animations: "disabled", caret: "hide" }),
				contentType: "image/png",
			});

			// Pixel snapshots are intentionally limited to a static page and the
			// Linux baseline; computed-style snapshots cover the data pages.
			if (pageDef.pixel && process.platform === "linux") {
				await expect(page).toHaveScreenshot(`${pageDef.name}-${theme}.png`, {
					animations: "disabled",
					caret: "hide",
				});
			}
		});
	}
}

// Mobile has the same color surfaces but a different layout; also guard the
// most common mobile regression — horizontal overflow.
for (const pageDef of PAGES.filter((candidate) => candidate.name !== "admin-login")) {
	for (const theme of ["light", "dark"] as const) {
		test(`${pageDef.name} keeps its mobile layout (${theme})`, async ({ page }) => {
			await page.setViewportSize({ width: 390, height: 844 });
			await applyTheme(page, pageDef.path, theme);

			const styles = await readStyles(page, pageDef.probes);
			for (const [name, value] of Object.entries(styles.probes)) {
				expect(value, `${pageDef.name}: missing mobile probe ${name}`).not.toBeNull();
			}
			expect(JSON.stringify(styles, null, 2)).toMatchSnapshot(
				`${pageDef.name}-mobile-${theme}.json`,
			);
			await expect(
				await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
				`${pageDef.name} must not overflow a 390px viewport`,
			).toBe(true);
		});
	}
}
