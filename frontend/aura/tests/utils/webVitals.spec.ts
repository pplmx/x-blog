import { describe, expect, it } from "vite-plus/test";
import { updateCls, webVitalPayload, webVitalRating, webVitalRoute } from "~~/utils/webVitals";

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
		expect(webVitalPayload("LCP", 1234.567, "post")).toEqual({
			name: "LCP",
			value: 1234.57,
			rating: "good",
			route: "post",
		});
		expect(webVitalPayload("INP", Number.NaN)).toEqual({
			name: "INP",
			value: 0,
			rating: "good",
			route: "other",
		});
		expect(webVitalPayload("CLS", -1)).toEqual({
			name: "CLS",
			value: 0,
			rating: "good",
			route: "other",
		});
	});
});

describe("web vital route buckets", () => {
	it("maps known paths without retaining ids or query strings", () => {
		expect(webVitalRoute("/")).toBe("home");
		expect(webVitalRoute("/posts/hello")).toBe("post");
		expect(webVitalRoute("/preview/posts/42")).toBe("post");
		expect(webVitalRoute("/search")).toBe("search");
		expect(webVitalRoute("/admin/posts")).toBe("admin");
		expect(webVitalRoute("/account/settings")).toBe("reader");
		expect(webVitalRoute("/series/rust")).toBe("content");
		expect(webVitalRoute("/unknown/123")).toBe("other");
	});

	it("keeps CLS to the maximum 1s session, not the lifetime sum", () => {
		let state = { value: 0, session: 0, first: 0, last: 0 };
		state = updateCls(state, 100, 0.05);
		state = updateCls(state, 300, 0.08);
		expect(state.value).toBeCloseTo(0.13);
		// A gap over 1s starts a new session; the older 0.13 remains the max.
		state = updateCls(state, 1_500, 0.02);
		expect(state.value).toBeCloseTo(0.13);
		expect(state.session).toBeCloseTo(0.02);
		// A session separated by more than 5s also resets.
		state = updateCls(state, 7_000, 0.01);
		expect(state.session).toBeCloseTo(0.01);
	});
});
