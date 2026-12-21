/**
 * Reader self-service account deletion journey.
 *
 * A signed-in reader deletes their account from /account with their password.
 * Afterwards the account can't authenticate and the reader's past comment
 * remains public but anonymized (identity detached).
 */

import { expect, test } from "@playwright/test";
import type { APIRequestContext } from "@playwright/test";

import { freshEmail, loginAdmin, loginReader, loginReaderViaUi, registerReader } from "./helpers";

const PASSWORD = "readerpass123";

async function firstPost(request: APIRequestContext): Promise<{ id: number; slug: string }> {
	const resp = await request.get("/api/posts?limit=1");
	expect(resp.status()).toBe(200);
	return ((await resp.json()) as { items: Array<{ id: number; slug: string }> }).items[0];
}

test.describe("Reader account deletion ", () => {
	test("deleting the account anonymizes the reader's comment and removes login", async ({
		page,
		request,
	}) => {
		const post = await firstPost(request);
		const email = freshEmail("delacct");
		await registerReader(request, email, { password: PASSWORD, displayName: "Delete E2E" });
		const token = await loginReader(request, email, PASSWORD);

		// Post a reader-attributed comment and approve it so it's public.
		const created = await request.post(`/api/comments/post/${post.id}`, {
			data: { nickname: "x", email: "x@x.com", content: "account deletion e2e" },
			headers: { Authorization: `Bearer ${token}` },
		});
		expect(created.status()).toBe(201);
		const commentId = (await created.json()).id as number;
		await request.patch(`/api/comments/${commentId}/approve`, {
			data: { approved: true },
			headers: { Authorization: `Bearer ${await loginAdmin(request)}` },
		});

		// Sign in and open the account page.
		await loginReaderViaUi(page, email, PASSWORD);
		await page.goto("/account");

		const section = page.locator("section", { hasText: "删除账号" });
		page.once("dialog", (d) => d.accept());
		await section.locator('input[type="password"]').fill(PASSWORD);
		await section.locator("button", { hasText: "删除我的账号" }).click();

		// The reader token is cleared (logged out / redirected away).
		await expect.poll(() => page.evaluate(() => localStorage.getItem("reader_token"))).toBeNull();

		// The old token can no longer authenticate (account deleted).
		const me = await request.get("/api/reader/me", {
			headers: { Authorization: `Bearer ${token}` },
		});
		expect(me.status()).toBe(401);

		// The comment is still public but anonymized (reader is null).
		const listed = await request.get(`/api/comments/post/${post.id}`);
		// The public list endpoint responds { items, total, ... }, not a bare array.
		const { items } = (await listed.json()) as { items: Array<{ id: number; reader: unknown }> };
		const item = items.find((c) => c.id === commentId);
		expect(item).toBeDefined();
		expect(item?.reader).toBeNull();
	});
});
