import { describe, expect, it } from "vite-plus/test";

import { formatAudioDuration } from "~~/utils/duration";

describe("formatAudioDuration", () => {
	it("formats minutes/seconds and hours/seconds", () => {
		expect(formatAudioDuration(65)).toBe("1:05");
		expect(formatAudioDuration(3600)).toBe("1:00:00");
		expect(formatAudioDuration(3725)).toBe("1:02:05");
	});

	it("returns empty string for missing or invalid durations", () => {
		expect(formatAudioDuration(null)).toBe("");
		expect(formatAudioDuration(undefined)).toBe("");
		expect(formatAudioDuration(0)).toBe("");
		expect(formatAudioDuration(-5)).toBe("");
		expect(formatAudioDuration(Number.NaN)).toBe("");
	});
});
