/** Experiment flag parsing, runtime flag composable, and Speculation Rules. */

import { afterEach, describe, expect, it, vi } from "vite-plus/test";

import { useExperimentFlag } from "~~/composables/useExperiments";
import { experimentEnabled } from "~~/utils/experiments";
import {
	buildSpeculationRules,
	NAVIGATION_EXCLUDED_PATTERNS,
	NAVIGATION_PRERENDER_PATTERNS,
} from "~~/utils/navigationExperiment";

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("experimentEnabled", () => {
	it("accepts the documented truthy values and defaults off", () => {
		for (const value of ["1", "true", "TRUE", "on", "yes", " true "]) {
			expect(experimentEnabled(value)).toBe(true);
		}
		for (const value of ["", "0", "false", "off", "no", undefined, null, 0]) {
			expect(experimentEnabled(value)).toBe(false);
		}
		expect(experimentEnabled(true)).toBe(true);
		expect(experimentEnabled(1)).toBe(true);
	});
});

describe("useExperimentFlag", () => {
	it("reads the mapped runtime config key", () => {
		vi.stubGlobal("useRuntimeConfig", () => ({
			public: { experimentsNavigation: "1" },
		}));
		expect(useExperimentFlag("navigation").value).toBe(true);
	});

	it("defaults off when the key is absent/empty", () => {
		vi.stubGlobal("useRuntimeConfig", () => ({
			public: { experimentsNavigation: "" },
		}));
		expect(useExperimentFlag("navigation").value).toBe(false);
	});
});

describe("buildSpeculationRules", () => {
	it("prerenders allowlisted content paths with moderate eagerness and excludes private paths", () => {
		const rules = buildSpeculationRules();
		expect(rules.prerender).toHaveLength(1);
		const rule = rules.prerender[0];
		expect(rule.eagerness).toBe("moderate");

		const where = rule.where as { and: Array<Record<string, unknown>> };
		expect(Array.isArray(where.and)).toBe(true);
		const candidates = where.and[0] as { or: Array<{ href_matches: string }> };
		expect(candidates.or.map((item) => item.href_matches)).toEqual([
			...NAVIGATION_PRERENDER_PATTERNS,
		]);
		expect(candidates.or.map((item) => item.href_matches)).toEqual(
			expect.arrayContaining(["/posts/*", "/series/*"]),
		);

		const exclusionConditions = where.and.slice(1) as Array<{
			not: { href_matches: string };
		}>;
		expect(exclusionConditions.map((item) => item.not.href_matches)).toEqual([
			...NAVIGATION_EXCLUDED_PATTERNS,
		]);
		for (const privatePattern of [
			"/admin/*",
			"/account/*",
			"/login/*",
			"/search/*",
			"/preview/*",
			"/api/*",
		]) {
			expect(exclusionConditions.map((item) => item.not.href_matches)).toContain(privatePattern);
		}
		expect(() => JSON.stringify(rules)).not.toThrow();
	});
});
