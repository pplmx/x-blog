/** Feature/experiment flag parser. */

import { describe, expect, it } from "vite-plus/test";

import { experimentEnabled } from "~~/utils/experiments";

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
