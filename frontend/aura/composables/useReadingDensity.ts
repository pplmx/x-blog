/** Device-local reading density (3 steps) applied via `--reader-density` on `documentElement`. */

import { computed, ref, watchEffect } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";
import { whenClientReady } from "./useHydrated";

export const DENSITY_STEPS = [0.9375, 1, 1.1875] as const;
export type DensityStep = (typeof DENSITY_STEPS)[number];

const DENSITY_KEY = "xblog_reading_density";
// Module-scoped so every caller observes the same step (and the root var is
// only ever set once per document load).
const DENSITY_VAR = "--reader-density";

function loadStep(): DensityStep {
	const raw = Number(readStoredValue(DENSITY_KEY));
	return (DENSITY_STEPS as readonly number[]).includes(raw) ? (raw as DensityStep) : 1;
}

const step = ref<DensityStep>(1);

function applyToRoot() {
	if (typeof document !== "undefined") {
		document.documentElement.style.setProperty(DENSITY_VAR, String(step.value));
	}
}

export function useReadingDensity() {
	// Imperatively push the current step onto <html>; SSR never runs this (no
	// document), and post-hydration it applies the persisted value regardless
	// of how the server rendered the page.
	watchEffect(applyToRoot);
	// Re-sync from the store on every call (mirrors useReaderAuth); initial
	// client hydration defers until mount so the first render matches SSR.
	whenClientReady(() => {
		step.value = loadStep();
		applyToRoot();
	});

	const save = (next: DensityStep) => {
		step.value = next;
		applyToRoot();
		writeStoredValue(DENSITY_KEY, String(next));
	};

	const increase = () => {
		const idx = DENSITY_STEPS.indexOf(step.value);
		const next = DENSITY_STEPS[idx + 1];
		if (next !== undefined) save(next);
	};
	const decrease = () => {
		const idx = DENSITY_STEPS.indexOf(step.value);
		const prev = DENSITY_STEPS[idx - 1];
		if (prev !== undefined) save(prev);
	};

	const isMin = computed(() => step.value === DENSITY_STEPS[0]);
	const isMax = computed(() => step.value === DENSITY_STEPS[DENSITY_STEPS.length - 1]);

	const wrapperStyle = computed(
		() => ({ [DENSITY_VAR]: String(step.value) }) as Record<string, string>,
	);

	return { DENSITY_STEPS, step, increase, decrease, isMin, isMax, wrapperStyle };
}
