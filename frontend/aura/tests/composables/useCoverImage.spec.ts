import { describe, expect, it } from "vite-plus/test";

import { coverGradient, coverTitle } from "~~/composables/useCoverImage";

describe("cover art", () => {
	it("returns deterministic six-digit hex gradient endpoints", () => {
		const first = coverGradient("Hello World");
		const second = coverGradient("Hello World");
		expect(first).toEqual(second);
		expect(first.start).toMatch(/^#[0-9a-f]{6}$/);
		expect(first.end).toMatch(/^#[0-9a-f]{6}$/);
		expect(coverGradient("Another title").start).not.toBe(first.start);
	});

	it("truncates only titles longer than the cover budget", () => {
		expect(coverTitle("short")).toBe("short");
		expect(coverTitle("x".repeat(28))).toBe("x".repeat(28));
		expect(coverTitle("x".repeat(29))).toBe(`${"x".repeat(28)}...`);
	});

	it("keeps XML metacharacters as text for the Vue text node", () => {
		expect(coverTitle("Rock & <Roll>")).toBe("Rock & <Roll>");
	});
});
