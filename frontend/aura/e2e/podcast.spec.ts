import { expect, test } from "@playwright/test";

import { adminHeaders } from "./helpers";

test.describe("Podcast page", () => {
	test("lists an audio episode with playable audio and subscribe links", async ({
		page,
		request,
	}) => {
		const headers = await adminHeaders(request);
		const stamp = Date.now();
		const slug = `podcast-e2e-${stamp}`;
		const title = `E2E 播客节目 ${stamp}`;
		const audioUrl = `/static/audio/2026/12/podcast-e2e-${stamp}.mp3`;
		const created = await request.post("/api/posts", {
			headers,
			data: {
				title,
				slug,
				content: "# Episode notes\n\nShort notes.",
				excerpt: "Playable episode for the podcast page.",
				published: true,
				audio_url: audioUrl,
				audio_transcript: "这是节目文字稿。",
				audio_duration_seconds: 65,
			},
		});
		expect(created.status()).toBe(201);
		const enTitle = `E2E Podcast Episode ${stamp}`;
		const createdEn = await request.post("/api/posts", {
			headers,
			data: {
				title: enTitle,
				slug: `podcast-e2e-en-${stamp}`,
				content: "# English episode notes",
				excerpt: "English episode for the language filter.",
				language: "en",
				published: true,
				audio_url: `/static/audio/2026/12/podcast-e2e-en-${stamp}.mp3`,
			},
		});
		expect(createdEn.status()).toBe(201);

		await page.goto("/podcast");
		await expect(page.locator("h1").first()).toBeVisible({ timeout: 10000 });
		const card = page.locator('[data-testid="podcast-episode"]').filter({ hasText: title });
		await expect(card).toBeVisible({ timeout: 10000 });
		await expect(card.locator("audio")).toHaveAttribute("src", audioUrl);
		await expect(card).toContainText("1:05");
		await expect(card).toContainText("查看文字稿");
		await expect(card.locator(`a[href="/posts/${slug}"]`).first()).toBeVisible();
		await expect(page.locator('[data-testid="podcast-subscribe"]')).toHaveAttribute(
			"href",
			"/rss/podcast.xml",
		);
		await expect(page.locator('[data-testid="podcast-subscribe-json"]')).toHaveAttribute(
			"href",
			"/rss/podcast.json",
		);

		const enCard = page.locator('[data-testid="podcast-episode"]').filter({ hasText: enTitle });
		await expect(enCard).toBeVisible({ timeout: 10000 });
		await page
			.getByRole("group", { name: "按内容语言筛选" })
			.getByRole("button", { name: "English", exact: true })
			.click();
		await expect(page).toHaveURL(/lang=en/);
		await expect(enCard).toBeVisible();
		await expect(card).toHaveCount(0);
		await expect(page.locator('[data-testid="podcast-subscribe"]')).toHaveAttribute(
			"href",
			"/rss/podcast.xml?lang=en",
		);
		await expect(page.locator('[data-testid="podcast-subscribe-json"]')).toHaveAttribute(
			"href",
			"/rss/podcast.json?lang=en",
		);
	});
});
