/**
 * Real browser file-input upload in the admin editor.
 *
 * The library's copy/delete/search/batch states are covered by
 * tests/pages/admin-media.spec.ts; this keeps only the browser-only leg:
 * a real FileList through the hidden input must insert markdown into the
 * editor and serve the uploaded asset.
 */

import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const stamp = Date.now();
// A 1×1 PNG (valid Pillow-decodable image).
const PNG_BASE64 =
	"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

async function login(page: Page) {
	await page.goto("/admin/login");
	await page.waitForFunction(() => document.documentElement.dataset.hydrated === "1");
	await page.fill('input[type="text"]', "admin");
	await page.fill('input[type="password"]', "admin123");
	await page.click('button[type="submit"]');
	await page.waitForURL("**/admin/posts");
}

test.describe("Admin media library", () => {
	test("uploads an image through the real file input and embeds it in the editor", async ({
		page,
		request,
	}) => {
		await login(page);
		await page.goto("/admin/posts/new");

		const fileInput = page.locator("#image-upload-input");
		await fileInput.setInputFiles({
			name: `media-${stamp}.png`,
			mimeType: "image/png",
			buffer: Buffer.from(PNG_BASE64, "base64"),
		});

		const textarea = page.locator("textarea[placeholder*='编写文章内容']");
		await expect(textarea).toHaveValue(
			/!\[image\]\(\/static\/uploads\/\d{4}\/\d{2}\/.*\.png(?:\?[^)]*)?\)/,
			{ timeout: 10_000 },
		);
		const content = (await textarea.inputValue()) ?? "";
		const url = content.match(/\]\((\/static\/uploads\/[^)]+\.png(?:\?[^)]*)?)\)/)?.[1];
		expect(url).toBeTruthy();
		if (!url) throw new Error("editor content did not embed the uploaded image URL");

		// The asset is served (not just a markdown string).
		const image = await request.get(url);
		expect(image.status()).toBe(200);
	});
});
