import { expect, test, type Page } from "@playwright/test";

import {
	clearReaderSession,
	freshEmail,
	loginAdminViaUi,
	registerReader,
	setReaderSession,
} from "./helpers";

async function disableConditionalMediation(page: Page) {
	await page.addInitScript(() => {
		const pkc = (
			window as unknown as {
				PublicKeyCredential?: { isConditionalMediationAvailable?: () => Promise<boolean> };
			}
		).PublicKeyCredential;
		if (pkc && typeof pkc.isConditionalMediationAvailable === "function") {
			Object.defineProperty(pkc, "isConditionalMediationAvailable", {
				value: () => Promise.resolve(false),
				configurable: true,
			});
		}
	});
}

test.describe("Admin passkeys", () => {
	test("registers a passkey and signs in without a password", async ({ page, context }) => {
		const cdp = await context.newCDPSession(page);
		await cdp.send("WebAuthn.enable");
		const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", {
			options: {
				protocol: "ctap2",
				transport: "internal",
				hasResidentKey: true,
				hasUserVerification: true,
				isUserVerified: true,
				automaticPresenceSimulation: true,
			},
		});
		expect(authenticatorId).toBeTruthy();

		await loginAdminViaUi(page);

		await page.goto("/admin/security");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const name = `E2E key ${Date.now()}`;
		await page.getByPlaceholder("例如：笔记本或 YubiKey").fill(name);
		await page.locator('[data-testid="passkey-password"]').fill("admin123");
		await page.getByRole("button", { name: "添加 Passkey" }).click();
		await expect(page.getByText("Passkey 已添加。")).toBeVisible({ timeout: 10000 });
		await expect(page.getByText(name)).toBeVisible();

		await page.evaluate(() => localStorage.removeItem("admin_token"));
		await disableConditionalMediation(page);
		await page.goto("/admin/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const passkeyButton = page.getByTestId("passkey-login");
		await expect(passkeyButton).toBeVisible();
		await passkeyButton.click();
		await page.waitForURL("**/admin/posts", { timeout: 15000 });
		const token = await page.evaluate(() => localStorage.getItem("admin_token"));
		expect(token).toBeTruthy();
	});

	test("registers a reader passkey and uses it as the second login factor", async ({
		page,
		context,
		request,
	}) => {
		const cdp = await context.newCDPSession(page);
		await cdp.send("WebAuthn.enable");
		await cdp.send("WebAuthn.addVirtualAuthenticator", {
			options: {
				protocol: "ctap2",
				transport: "internal",
				hasResidentKey: true,
				hasUserVerification: true,
				isUserVerified: true,
				automaticPresenceSimulation: true,
			},
		});
		const email = freshEmail("reader-passkey");
		const session = await registerReader(request, email, { password: "readerpass123" });
		await page.goto("/");
		await setReaderSession(page, session);
		await page.goto("/account");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const passkeysSection = page.locator("section", {
			has: page.getByRole("heading", { name: "Passkey", exact: true }),
		});
		await passkeysSection.scrollIntoViewIfNeeded();
		await passkeysSection.locator('input[type="password"]').fill("readerpass123");
		await passkeysSection.getByPlaceholder("例如：笔记本或 YubiKey").fill("Reader laptop");
		await passkeysSection.getByRole("button", { name: "添加 Passkey" }).click();
		await expect(passkeysSection.getByText("Passkey 已添加。")).toBeVisible({ timeout: 10000 });
		await expect(passkeysSection.getByText("Reader laptop")).toBeVisible();

		await clearReaderSession(page);
		await page.goto("/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		// With conditional mediation available and the virtual authenticator
		// auto-confirming, the login page's autofill request signs in before any
		// click (the explicit button is covered with conditional disabled below).
		await page.waitForURL("**/bookmarks", { timeout: 15000 });
		expect(await page.evaluate(() => localStorage.getItem("reader_token"))).toBeTruthy();

		await clearReaderSession(page);
		await disableConditionalMediation(page);
		await page.goto("/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const explicitButton = page.getByTestId("reader-passkey-signin");
		await expect(explicitButton).toBeVisible({ timeout: 10000 });
		await explicitButton.click();
		await page.waitForURL("**/bookmarks", { timeout: 15000 });
		expect(await page.evaluate(() => localStorage.getItem("reader_token"))).toBeTruthy();

		await clearReaderSession(page);
		await page.goto("/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		await page.fill("#reader-email", email);
		await page.fill("#reader-password", "readerpass123");
		await page.click('button[type="submit"]');
		const passkeyButton = page.getByTestId("reader-passkey-login");
		await expect(passkeyButton).toBeVisible({ timeout: 10000 });
		await expect(page.locator("#reader-totp-code")).toHaveCount(0);
		await passkeyButton.click();
		await page.waitForURL("**/bookmarks", { timeout: 15000 });
		expect(await page.evaluate(() => localStorage.getItem("reader_token"))).toBeTruthy();
	});
});
