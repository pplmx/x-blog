/**
 * Manual microbenchmark for the bounded comment-HTML cache.
 *
 * Run with: pnpm bench:comment
 * Not part of the default Vitest include (`*.spec.ts`/`*.test.ts`), so CI does
 * not schedule a timing-sensitive test.
 */
import { it } from "vite-plus/test";

import { commentMarkdownToHtml } from "~~/composables/useMarkdown";

it("measures cold comment renders against cache hits", () => {
	const base = `**bold** and a [link](https://example.com) with \`code\`\n\n| a | b |\n| - | - |\n| 1 | 2 |\n`;
	const cold = Array.from({ length: 2000 }, (_, index) => `${base}cold-${index}`);
	const t0 = performance.now();
	for (const body of cold) commentMarkdownToHtml(body);
	const coldMs = performance.now() - t0;

	const hot = `${base}hot`;
	commentMarkdownToHtml(hot); // populate the entry
	const t1 = performance.now();
	for (let index = 0; index < 2000; index += 1) commentMarkdownToHtml(hot);
	const hotMs = performance.now() - t1;
	console.log(`RESULT ${JSON.stringify({ coldMs, hotMs, speedup: coldMs / hotMs })}`);
});
