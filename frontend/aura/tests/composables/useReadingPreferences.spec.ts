/** Reading preferences composable tests: persistence, CSS vars, html attrs. */

import { afterEach, beforeEach, describe, expect, it } from "vite-plus/test";

import {
	READING_LEADING_FACTORS,
	READING_WIDTH_VALUES,
	useReadingPreferences,
} from "~~/composables/useReadingPreferences";

function resetRoot(): void {
	const root = document.documentElement;
	root.style.removeProperty("--reader-leading");
	root.style.removeProperty("--reader-measure");
	delete root.dataset.readerMotion;
	delete root.dataset.readerFocus;
}

describe("useReadingPreferences", () => {
	beforeEach(() => {
		localStorage.clear();
		resetRoot();
	});

	afterEach(() => {
		resetRoot();
		localStorage.clear();
	});

	it("defaults to standard preferences and applies the base CSS variables", () => {
		const { prefs } = useReadingPreferences();

		expect(prefs.value).toEqual({
			leading: "standard",
			width: "standard",
			reduceMotion: false,
			focusMode: false,
		});
		expect(document.documentElement.style.getPropertyValue("--reader-leading")).toBe(
			String(READING_LEADING_FACTORS.standard),
		);
		expect(document.documentElement.style.getPropertyValue("--reader-measure")).toBe(
			READING_WIDTH_VALUES.standard,
		);
		expect(document.documentElement.dataset.readerMotion).toBeUndefined();
		expect(document.documentElement.dataset.readerFocus).toBeUndefined();
	});

	it("persists and restores line height, width, motion, and focus preferences", () => {
		const first = useReadingPreferences();
		first.setLeading("relaxed");
		first.setWidth("wide");
		first.toggleReduceMotion();
		first.toggleFocusMode();

		expect(document.documentElement.style.getPropertyValue("--reader-leading")).toBe(
			String(READING_LEADING_FACTORS.relaxed),
		);
		expect(document.documentElement.style.getPropertyValue("--reader-measure")).toBe(
			READING_WIDTH_VALUES.wide,
		);
		expect(document.documentElement.dataset.readerMotion).toBe("reduce");
		expect(document.documentElement.dataset.readerFocus).toBe("true");
		expect(localStorage.getItem("xblog_reading_preferences_v1")).toContain('"leading":"relaxed"');

		resetRoot();
		const fresh = useReadingPreferences();
		expect(fresh.prefs.value).toEqual({
			leading: "relaxed",
			width: "wide",
			reduceMotion: true,
			focusMode: true,
		});
		expect(document.documentElement.dataset.readerMotion).toBe("reduce");
		expect(document.documentElement.dataset.readerFocus).toBe("true");

		fresh.toggleReduceMotion();
		fresh.toggleFocusMode();
		expect(document.documentElement.dataset.readerMotion).toBeUndefined();
		expect(document.documentElement.dataset.readerFocus).toBeUndefined();
	});

	it("falls back to defaults for corrupt or invalid stored values", () => {
		localStorage.setItem("xblog_reading_preferences_v1", "not json");
		expect(useReadingPreferences().prefs.value.leading).toBe("standard");

		localStorage.setItem(
			"xblog_reading_preferences_v1",
			JSON.stringify({ leading: "huge", width: "ultrawide", reduceMotion: "yes", focusMode: 1 }),
		);
		expect(useReadingPreferences().prefs.value).toEqual({
			leading: "standard",
			width: "standard",
			reduceMotion: false,
			focusMode: false,
		});
	});
});
