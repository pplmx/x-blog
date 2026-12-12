/**
 * Admin TOTP recovery-code regeneration journey.
 *
 * A throwaway editor account enrolls 2FA, signs in through the real two-step
 * admin login, then regenerates its recovery codes from /admin/security. This
 * covers the UI path that the backend/vitest tests cannot: the login TOTP step,
 * the per-form password+code submission, and the replaced code batch.
 */

import { createHmac } from "node:crypto";

import { expect, test } from "@playwright/test";

const API = "http://localhost:18888";
const PASSWORD = "e2e2fa-pass-123";
const BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function base32Decode(input: string): Buffer {
	const clean = input.replace(/[=\s]/g, "").toUpperCase();
	let bits = 0;
	let value = 0;
	const out: number[] = [];
	for (const ch of clean) {
		value = (value << 5) | BASE32.indexOf(ch);
		bits += 5;
		if (bits >= 8) {
			out.push((value >>> (bits - 8)) & 0xff);
			bits -= 8;
		}
	}
	return Buffer.from(out);
}

function currentTotp(secret: string): string {
	const counter = Math.floor(Date.now() / 1000 / 30);
	const buf = Buffer.alloc(8);
	buf.writeBigUInt64BE(BigInt(counter));
	const digest = createHmac("sha1", base32Decode(secret)).update(buf).digest();
	const offset = digest[digest.length - 1]! & 0x0f;
	return ((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).toString().padStart(6, "0");
}

async function adminLogin(username: string, password: string) {
	const response = await fetch(`${API}/api/admin/login`, {
		method: "POST",
		headers: { "Content-Type": "application/x-www-form-urlencoded" },
		body: new URLSearchParams({ username, password }),
	});
	if (!response.ok) throw new Error(`admin login failed: ${response.status}`);
	return (await response.json()) as {
		access_token?: string;
		two_factor_required?: boolean;
		mfa_token?: string;
	};
}

async function api(path: string, token: string, body?: object) {
	const response = await fetch(`${API}${path}`, {
		method: body === undefined ? "GET" : "POST",
		headers: {
			Authorization: `Bearer ${token}`,
			...(body === undefined ? {} : { "Content-Type": "application/json" }),
		},
		body: body === undefined ? undefined : JSON.stringify(body),
	});
	if (!response.ok) throw new Error(`${path} failed: ${response.status}`);
	return response;
}

test("an admin regenerates recovery codes after the TOTP login step", async ({ page }) => {
	test.setTimeout(60_000);
	const username = `e2e2fa-${Date.now()}`;
	let superToken = "";
	let adminToken = "";
	let secret = "";
	let oldCodes: string[] = [];

	try {
		const superLogin = await adminLogin("admin", "admin123");
		superToken = superLogin.access_token ?? "";
		if (!superToken) throw new Error("superuser login returned no token");

		const created = await fetch(`${API}/api/admin/users`, {
			method: "POST",
			headers: { Authorization: `Bearer ${superToken}`, "Content-Type": "application/json" },
			body: JSON.stringify({ username, password: PASSWORD }),
		});
		if (!created.ok) throw new Error(`create editor failed: ${created.status}`);
		const editor = (await created.json()) as { id: number };

		const firstLogin = await adminLogin(username, PASSWORD);
		adminToken = firstLogin.access_token ?? "";
		if (!adminToken) throw new Error("pre-2FA editor login returned no token");

		const setupResponse = await fetch(`${API}/api/admin/me/2fa/setup`, {
			method: "POST",
			headers: { Authorization: `Bearer ${adminToken}` },
		});
		if (!setupResponse.ok) throw new Error(`2FA setup failed: ${setupResponse.status}`);
		const setup = (await setupResponse.json()) as { secret: string };
		secret = setup.secret;
		const enabled = (await (
			await api("/api/admin/me/2fa/enable", adminToken, {
				current_password: PASSWORD,
				code: currentTotp(secret),
			})
		).json()) as { recovery_codes: string[] };
		oldCodes = enabled.recovery_codes;

		// Real UI login, including the second factor step.
		await page.goto("/admin/login");
		await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
		await page.locator('input[type="text"]').fill(username);
		await page.locator('input[type="password"]').fill(PASSWORD);
		await page.locator('button[type="submit"]').click();
		const codeInput = page.locator('input[autocomplete="one-time-code"]');
		await expect(codeInput).toBeVisible();
		await codeInput.fill(currentTotp(secret));
		await page.locator('button[type="submit"]').click();
		await page.waitForURL("**/admin/posts");

		await page.goto("/admin/security");
		const start = page.getByRole("button", { name: "重新生成恢复码" });
		await expect(start).toBeVisible();
		await start.click();

		const form = page
			.locator("form")
			.filter({ has: page.getByRole("button", { name: "生成新恢复码" }) });
		await form.locator('input[autocomplete="current-password"]').fill(PASSWORD);
		await form.locator('input[autocomplete="one-time-code"]').fill(currentTotp(secret));
		await form.getByRole("button", { name: "生成新恢复码" }).click();

		const codeSpans = page.locator("code span");
		await expect(codeSpans.first()).toBeVisible();
		const newCodes = await codeSpans.allTextContents();
		expect(newCodes.length).toBe(oldCodes.length);
		expect(new Set(newCodes)).not.toEqual(new Set(oldCodes));

		// The account is disposable, but disable first so the delete path does
		// not depend on the regenerated codes.
		const afterRegenerate = await adminLogin(username, PASSWORD);
		if (afterRegenerate.mfa_token) {
			const second = await fetch(`${API}/api/admin/login/2fa`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					mfa_token: afterRegenerate.mfa_token,
					code: currentTotp(secret),
				}),
			});
			if (second.ok)
				adminToken =
					((await second.json()) as { access_token?: string }).access_token ?? adminToken;
		}
		await api("/api/admin/me/2fa/disable", adminToken, {
			current_password: PASSWORD,
			code: currentTotp(secret),
		});
		await fetch(`${API}/api/admin/users/${editor.id}`, {
			method: "DELETE",
			headers: { Authorization: `Bearer ${superToken}` },
		});
	} finally {
		// Best-effort cleanup if an assertion failed before the normal cleanup.
		if (secret && adminToken) {
			await fetch(`${API}/api/admin/me/2fa/disable`, {
				method: "POST",
				headers: { Authorization: `Bearer ${adminToken}`, "Content-Type": "application/json" },
				body: JSON.stringify({ current_password: PASSWORD, code: currentTotp(secret) }),
			}).catch(() => undefined);
		}
	}
});
