import { describe, expect, it } from "vite-plus/test";
import { webVitalPayload, webVitalRating } from "~~/utils/webVitals";

describe("web vital ratings", () => {
	it("uses the standard LCP, INP, CLS and TTFB thresholds", () => {
		expect(webVitalRating("LCP", 2500)).toBe("good");
		expect(webVitalRating("LCP", 2501)).toBe("needs-improvement");
		expect(webVitalRating("LCP", 4001)).toBe("poor");
		expect(webVitalRating("INP", 200)).toBe("good");
		expect(webVitalRating("INP", 500)).toBe("needs-improvement");
		expect(webVitalRating("CLS", 0.1)).toBe("good");
		expect(webVitalRating("CLS", 0.25)).toBe("needs-improvement");
		expect(webVitalRating("TTFB", 800)).toBe("good");
		expect(webVitalRating("TTFB", 1800)).toBe("needs-improvement");
	});

	it("rounds and clamps invalid measurements before sending", () => {
		expect(webVitalPayload("LCP", 1234.567)).toEqual({
			name: "LCP",
			value: 1234.57,
			rating: "good",
		});
		expect(webVitalPayload("INP", Number.NaN)).toEqual({ name: "INP", value: 0, rating: "good" });
		expect(webVitalPayload("CLS", -1)).toEqual({ name: "CLS", value: 0, rating: "good" });
	});
});
