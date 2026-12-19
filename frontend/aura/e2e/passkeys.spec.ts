import { expect, test, type Page } from "@playwright/test";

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

		await page.goto("/admin/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		await page.fill('input[type="text"]', "admin");
		await page.fill('input[type="password"]', "admin123");
		await page.click('button[type="submit"]');
		await page.waitForURL("**/admin/posts");

		await page.goto("/admin/security");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const name = `E2E key ${Date.now()}`;
		await page.getByPlaceholder("例如：笔记本或 YubiKey").fill(name);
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
		const email = `reader-passkey-${Date.now()}@example.com`;
		const registered = await request.post("/api/reader/register", {
			data: { email, password: "readerpass123" },
		});
		expect(registered.status()).toBe(201);
		const session = await registered.json();
		await page.goto("/");
		await page.evaluate(
			({ token, profile }) => {
				localStorage.setItem("reader_token", token);
				localStorage.setItem("reader_profile", JSON.stringify(profile));
			},
			{ token: session.access_token, profile: session.reader },
		);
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

		await page.evaluate(() => {
			localStorage.removeItem("reader_token");
			localStorage.removeItem("reader_profile");
		});
		await page.goto("/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		// With conditional mediation available and the virtual authenticator
		// auto-confirming, the login page's autofill request signs in before any
		// click (the explicit button is covered with conditional disabled below).
		await page.waitForURL("**/bookmarks", { timeout: 15000 });
		expect(await page.evaluate(() => localStorage.getItem("reader_token"))).toBeTruthy();

		await page.evaluate(() => {
			localStorage.removeItem("reader_token");
			localStorage.removeItem("reader_profile");
		});
		await disableConditionalMediation(page);
		await page.goto("/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const explicitButton = page.getByTestId("reader-passkey-signin");
		await expect(explicitButton).toBeVisible({ timeout: 10000 });
		await explicitButton.click();
		await page.waitForURL("**/bookmarks", { timeout: 15000 });
		expect(await page.evaluate(() => localStorage.getItem("reader_token"))).toBeTruthy();

		await page.evaluate(() => {
			localStorage.removeItem("reader_token");
			localStorage.removeItem("reader_profile");
		});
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
