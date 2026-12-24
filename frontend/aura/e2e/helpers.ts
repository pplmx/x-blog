import type { APIRequestContext, Page } from "@playwright/test";
import { expect } from "@playwright/test";

export const E2E_PASSWORD = "e2epass123";

let emailCounter = 0;
export function freshEmail(prefix = "e2e"): string {
	emailCounter += 1;
	return `${prefix}-${Date.now()}-${emailCounter}@example.com`;
}

export interface RegisteredReader {
	access_token: string;
	email: string;
	reader: { id: number; email: string } & Record<string, unknown>;
}

export interface PublishedPostSummary {
	id: number;
	slug: string;
}

/** Fetch the first seeded published post, or null when none is seeded. */
export async function findFirstPublishedPost(
	request: APIRequestContext,
): Promise<PublishedPostSummary | null> {
	const resp = await request.get("/api/posts?limit=1");
	expect(resp.status()).toBe(200);
	const body = (await resp.json()) as { items?: PublishedPostSummary[] };
	return body.items?.[0] ?? null;
}

/** Fetch the first seeded published post (used to plant comments/bookmarks). */
export async function firstPublishedPost(
	request: APIRequestContext,
): Promise<PublishedPostSummary> {
	const post = await findFirstPublishedPost(request);
	if (!post) throw new Error("expected at least one seeded published post");
	return post;
}

/** Register a reader account and return its registration payload. */
export async function registerReader(
	request: APIRequestContext,
	email: string,
	options: { password?: string; displayName?: string } = {},
): Promise<RegisteredReader> {
	const resp = await request.post("/api/reader/register", {
		data: {
			email,
			password: options.password ?? E2E_PASSWORD,
			display_name: options.displayName ?? "E2E Reader",
		},
	});
	expect(resp.status()).toBe(201);
	const body = (await resp.json()) as RegisteredReader;
	return { access_token: body.access_token, email, reader: body.reader };
}

/** Sign an admin in through the /admin/login form and wait for the dashboard. */
export async function loginAdminViaUi(
	page: Page,
	username = "admin",
	password = "admin123",
): Promise<void> {
	await page.goto("/admin/login");
	await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
	await page.fill("#admin-username", username);
	await page.fill("#admin-password", password);
	await page.click('button[type="submit"]');
	await page.waitForURL("**/admin/posts");
}

/** Seed a reader session before the next navigation (addInitScript). */
export async function seedReaderSession(
	page: Page,
	session: { access_token: string; reader?: unknown },
): Promise<void> {
	await page.addInitScript((payload) => {
		localStorage.setItem("reader_token", payload.access_token);
		if (payload.reader !== undefined) {
			localStorage.setItem("reader_profile", JSON.stringify(payload.reader));
		}
	}, session);
}

/** Set/clear a reader session on the currently loaded origin. */
export async function setReaderSession(
	page: Page,
	session: { access_token: string; reader?: unknown },
): Promise<void> {
	await page.evaluate((payload) => {
		localStorage.setItem("reader_token", payload.access_token);
		if (payload.reader !== undefined) {
			localStorage.setItem("reader_profile", JSON.stringify(payload.reader));
		}
	}, session);
}

export async function clearReaderSession(page: Page): Promise<void> {
	await page.evaluate(() => {
		localStorage.removeItem("reader_token");
		localStorage.removeItem("reader_profile");
	});
}

/** Sign in through the reader login API and return the access token. */
export async function loginReader(
	request: APIRequestContext,
	email: string,
	password = E2E_PASSWORD,
): Promise<string> {
	const login = await request.post("/api/reader/login", { data: { email, password } });
	expect(login.status()).toBe(200);
	const body = (await login.json()) as { access_token: string };
	return body.access_token;
}

/** Sign in through the admin API (OAuth2 form endpoint) and return the token. */
export async function loginAdmin(
	request: APIRequestContext,
	username = "admin",
	password = "admin123",
): Promise<string> {
	const login = await request.post("/api/admin/login", {
		form: { username, password },
	});
	expect(login.ok()).toBe(true);
	const body = (await login.json()) as { access_token: string };
	return body.access_token;
}

export async function adminHeaders(
	request: APIRequestContext,
	username = "admin",
	password = "admin123",
): Promise<Record<string, string>> {
	return { Authorization: `Bearer ${await loginAdmin(request, username, password)}` };
}

/** Sign in a reader through the /login form and wait for /bookmarks. */
export async function loginReaderViaUi(
	page: Page,
	email: string,
	password = E2E_PASSWORD,
): Promise<void> {
	await page.goto("/login");
	await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
	await page.locator("main input[type='email']").fill(email);
	await page.locator('input[type="password"]').fill(password);
	await page.locator("main form").press("Enter");
	await page.waitForURL("**/bookmarks");
}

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
