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
	delete root.dataset.readerPalette;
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
			palette: "default",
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
		expect(document.documentElement.dataset.readerPalette).toBeUndefined();
	});

	it("persists and restores line height, width, palette, motion, and focus preferences", () => {
		const first = useReadingPreferences();
		first.setLeading("relaxed");
		first.setWidth("wide");
		first.setPalette("warm");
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
		expect(document.documentElement.dataset.readerPalette).toBe("warm");
		expect(localStorage.getItem("xblog_reading_preferences_v1")).toContain('"leading":"relaxed"');

		resetRoot();
		const fresh = useReadingPreferences();
		expect(fresh.prefs.value).toEqual({
			leading: "relaxed",
			width: "wide",
			palette: "warm",
			reduceMotion: true,
			focusMode: true,
		});
		expect(document.documentElement.dataset.readerMotion).toBe("reduce");
		expect(document.documentElement.dataset.readerFocus).toBe("true");
		expect(document.documentElement.dataset.readerPalette).toBe("warm");

		fresh.toggleReduceMotion();
		fresh.toggleFocusMode();
		fresh.setPalette("contrast");
		expect(document.documentElement.dataset.readerMotion).toBeUndefined();
		expect(document.documentElement.dataset.readerFocus).toBeUndefined();
		expect(document.documentElement.dataset.readerPalette).toBe("contrast");
		fresh.setPalette("default");
		expect(document.documentElement.dataset.readerPalette).toBeUndefined();
	});

	it("falls back to defaults for corrupt or invalid stored values", () => {
		localStorage.setItem("xblog_reading_preferences_v1", "not json");
		expect(useReadingPreferences().prefs.value.leading).toBe("standard");

		localStorage.setItem(
			"xblog_reading_preferences_v1",
			JSON.stringify({
				leading: "huge",
				width: "ultrawide",
				palette: "neon",
				reduceMotion: "yes",
				focusMode: 1,
			}),
		);
		expect(useReadingPreferences().prefs.value).toEqual({
			leading: "standard",
			width: "standard",
			palette: "default",
			reduceMotion: false,
			focusMode: false,
		});
	});
});
