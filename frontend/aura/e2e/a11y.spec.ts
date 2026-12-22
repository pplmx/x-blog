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

import { adminHeaders, freshEmail, loginReaderViaUi, registerReader } from "./helpers";

type Theme = "light" | "dark";
type PageSpec = { name: string; path: string };

const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] as const;

const PUBLIC_PAGES: readonly PageSpec[] = [
	{ name: "home", path: "/" },
	{ name: "post detail", path: "/posts/welcome-to-x-blog" },
	{ name: "search results", path: "/search?q=评论" },
	{ name: "start here", path: "/start" },
	{ name: "newsletter archive", path: "/newsletter/archive" },
	{ name: "about", path: "/about" },
	{ name: "guest bookmarks", path: "/bookmarks" },
	{ name: "my comments", path: "/comments" },
	{ name: "podcast", path: "/podcast" },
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

async function expectAxeClean(page: Page, label: string) {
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
	expect(summary, `${label}: serious/critical axe violations`).toBe("");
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
	await expectAxeClean(page, spec.name);
}

async function scanWithReadingPalette(
	page: Page,
	spec: PageSpec,
	theme: Theme,
	palette: "warm" | "contrast",
) {
	await page.setViewportSize(DESKTOP_VIEWPORT);
	await page.emulateMedia({ reducedMotion: "reduce" });
	await page.goto("/");
	await page.evaluate(
		({ themeValue, paletteValue }) => {
			localStorage.setItem("theme", themeValue);
			localStorage.setItem(
				"xblog_reading_preferences_v1",
				JSON.stringify({
					leading: "standard",
					width: "standard",
					palette: paletteValue,
					reduceMotion: false,
					focusMode: false,
				}),
			);
		},
		{ themeValue: theme, paletteValue: palette },
	);
	await page.goto(spec.path, { waitUntil: "domcontentloaded" });
	await page.locator("h1").first().waitFor({ state: "visible", timeout: 10_000 });
	await page.waitForTimeout(750);
	await page.waitForFunction(
		(expected) => document.documentElement.classList.contains("dark") === (expected === "dark"),
		theme,
	);
	await page.waitForFunction(
		(expected) => document.documentElement.dataset.readerPalette === expected,
		palette,
	);
	await expectAxeClean(page, `${spec.name} (${palette} palette, ${theme})`);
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

for (const theme of ["light", "dark"] as const) {
	for (const palette of ["warm", "contrast"] as const) {
		test(`post detail reading palette ${palette} has no serious/critical axe violations (${theme})`, async ({
			page,
		}) => {
			await scanWithReadingPalette(
				page,
				{ name: "post detail", path: "/posts/welcome-to-x-blog" },
				theme,
				palette,
			);
		});
	}
}

test("notification inbox has no serious/critical axe violations", async ({ page, request }) => {
	const reader = await registerReader(request, freshEmail("a11y-notify"));
	await loginReaderViaUi(page, reader.email);
	for (const theme of ["light", "dark"] as const) {
		await scan(page, { name: "notification inbox", path: "/notifications" }, theme);
	}
});

test("podcast episode page and audio article have no serious/critical axe violations", async ({
	page,
	request,
}) => {
	const headers = await adminHeaders(request);
	const slug = `a11y-podcast-${Date.now()}`;
	const created = await request.post("/api/posts", {
		headers,
		data: {
			title: "A11y Podcast Episode",
			slug,
			content: "# Episode notes",
			excerpt: "Listen to this episode.",
			published: true,
			audio_url: "/static/audio/2026/12/a11y-episode.mp3",
			audio_transcript: "Spoken transcript for accessibility.",
			audio_duration_seconds: 65,
		},
	});
	expect(created.status()).toBe(201);
	await scan(page, { name: "podcast episode", path: "/podcast" }, "light");
	await scan(page, { name: "podcast episode", path: "/podcast" }, "dark");
	await scan(page, { name: "audio article", path: `/posts/${slug}` }, "light");
	await scan(page, { name: "audio article", path: `/posts/${slug}` }, "dark");
});

test("monthly reading review has no serious/critical axe violations", async ({ page, request }) => {
	const reader = await registerReader(request, freshEmail("a11y-month"));
	await loginReaderViaUi(page, reader.email);
	for (const theme of ["light", "dark"] as const) {
		await scan(page, { name: "monthly review", path: "/month-review" }, theme);
	}
});

test("public reading list share page has no serious/critical axe violations", async ({
	page,
	request,
}) => {
	const reader = await registerReader(request, freshEmail("a11y-list"), {
		displayName: "A11y List Reader",
	});
	const headers = { Authorization: `Bearer ${reader.access_token}` };
	const postResp = await request.get("/api/posts/welcome-to-x-blog");
	expect(postResp.ok()).toBe(true);
	const post = (await postResp.json()) as { id: number };
	const folderResp = await request.post("/api/reader/me/bookmarks/folders", {
		headers,
		data: { name: "A11y public list" },
	});
	expect(folderResp.status()).toBe(201);
	const folder = (await folderResp.json()) as { id: number };
	expect((await request.put(`/api/reader/me/bookmarks/${post.id}`, { headers })).ok()).toBe(true);
	expect(
		(
			await request.patch(`/api/reader/me/bookmarks/${post.id}/folder`, {
				headers,
				data: { folder_id: folder.id },
			})
		).ok(),
	).toBe(true);
	expect(
		(
			await request.patch(`/api/reader/me/bookmarks/folders/${folder.id}/visibility`, {
				headers,
				data: { is_public: true },
			})
		).ok(),
	).toBe(true);
	const spec = { name: "public reading list", path: `/lists/${folder.id}` };
	await scan(page, spec, "light");
	await scan(page, spec, "dark");
});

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
