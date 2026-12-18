import { expect, test } from "@playwright/test";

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
		await page.goto("/admin/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		const passkeyButton = page.getByTestId("passkey-login");
		await expect(passkeyButton).toBeVisible();
		await passkeyButton.click();
		await page.waitForURL("**/admin/posts", { timeout: 15000 });
		const token = await page.evaluate(() => localStorage.getItem("admin_token"));
		expect(token).toBeTruthy();
	});
});
