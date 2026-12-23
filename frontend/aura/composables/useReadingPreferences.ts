/**
 * Device-local long-form reading preferences (line height, measure width,
 * palette, reduced motion, focus mode), persisted to localStorage and applied
 * to <html> CSS vars/data attributes so every page shares the choice and SSR
 * output stays at the defaults until client hydration applies storage.
 */

import { ref } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";
import { whenClientReady } from "./useHydrated";

export const READING_LEADING_STEPS = ["compact", "standard", "relaxed"] as const;
export type ReadingLeading = (typeof READING_LEADING_STEPS)[number];
export const READING_LEADING_FACTORS: Record<ReadingLeading, number> = {
	compact: 0.92,
	standard: 1,
	relaxed: 1.12,
};

export const READING_WIDTH_STEPS = ["standard", "wide"] as const;
export type ReadingWidth = (typeof READING_WIDTH_STEPS)[number];
export const READING_WIDTH_VALUES: Record<ReadingWidth, string> = {
	standard: "56rem",
	wide: "72rem",
};

export const READING_PALETTE_STEPS = ["default", "warm", "contrast"] as const;
export type ReadingPalette = (typeof READING_PALETTE_STEPS)[number];

export interface ReadingPreferences {
	leading: ReadingLeading;
	width: ReadingWidth;
	palette: ReadingPalette;
	reduceMotion: boolean;
	focusMode: boolean;
}

const STORAGE_KEY = "xblog_reading_preferences_v1";
const DEFAULTS: ReadingPreferences = {
	leading: "standard",
	width: "standard",
	palette: "default",
	reduceMotion: false,
	focusMode: false,
};

function loadPreferences(): ReadingPreferences {
	const raw = readStoredValue(STORAGE_KEY);
	if (!raw) return { ...DEFAULTS };
	try {
		const parsed = JSON.parse(raw) as Partial<Record<keyof ReadingPreferences, unknown>>;
		return {
			leading: (READING_LEADING_STEPS as readonly unknown[]).includes(parsed.leading)
				? (parsed.leading as ReadingLeading)
				: DEFAULTS.leading,
			width: (READING_WIDTH_STEPS as readonly unknown[]).includes(parsed.width)
				? (parsed.width as ReadingWidth)
				: DEFAULTS.width,
			palette: (READING_PALETTE_STEPS as readonly unknown[]).includes(parsed.palette)
				? (parsed.palette as ReadingPalette)
				: DEFAULTS.palette,
			reduceMotion:
				typeof parsed.reduceMotion === "boolean" ? parsed.reduceMotion : DEFAULTS.reduceMotion,
			focusMode: typeof parsed.focusMode === "boolean" ? parsed.focusMode : DEFAULTS.focusMode,
		};
	} catch {
		return { ...DEFAULTS };
	}
}

// Module-scoped so the app boot plugin and the article page share one ref.
// Starts at defaults so SSR + the first client render agree; persisted values
// are applied once the client has hydrated.
const preferences = ref<ReadingPreferences>({ ...DEFAULTS });

function applyToRoot(prefs: ReadingPreferences): void {
	if (typeof document === "undefined") return;
	const root = document.documentElement;
	root.style.setProperty("--reader-leading", String(READING_LEADING_FACTORS[prefs.leading]));
	root.style.setProperty("--reader-measure", READING_WIDTH_VALUES[prefs.width]);
	if (prefs.palette === "default") delete root.dataset.readerPalette;
	else root.dataset.readerPalette = prefs.palette;
	if (prefs.reduceMotion) root.dataset.readerMotion = "reduce";
	else delete root.dataset.readerMotion;
	if (prefs.focusMode) root.dataset.readerFocus = "true";
	else delete root.dataset.readerFocus;
}

export function useReadingPreferences() {
	// Re-sync on every call, mirroring useReadingDensity/useReaderAuth. The
	// initial hydration pass stays at defaults until mount to avoid mismatches.
	whenClientReady(() => {
		preferences.value = loadPreferences();
		applyToRoot(preferences.value);
	});

	const save = (next: ReadingPreferences): void => {
		preferences.value = next;
		applyToRoot(next);
		writeStoredValue(STORAGE_KEY, JSON.stringify(next));
	};

	return {
		prefs: preferences,
		setLeading: (leading: ReadingLeading) => save({ ...preferences.value, leading }),
		setWidth: (width: ReadingWidth) => save({ ...preferences.value, width }),
		setPalette: (palette: ReadingPalette) => save({ ...preferences.value, palette }),
		toggleReduceMotion: () =>
			save({ ...preferences.value, reduceMotion: !preferences.value.reduceMotion }),
		toggleFocusMode: () => save({ ...preferences.value, focusMode: !preferences.value.focusMode }),
	};
}
