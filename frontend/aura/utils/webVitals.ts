/** Core Web Vitals thresholds and beacon payload helpers. */
export type WebVitalName = "LCP" | "INP" | "CLS" | "TTFB";
export type WebVitalRating = "good" | "needs-improvement" | "poor";

export interface WebVitalPayload {
	name: WebVitalName;
	value: number;
	rating: WebVitalRating;
}

/**
 * Map a measured value to the standard Core Web Vitals rating.
 *
 * LCP/INP/TTFB are milliseconds; CLS is the unitless layout-shift score.
 */
export function webVitalRating(name: WebVitalName, value: number): WebVitalRating {
	const [good, poor] =
		name === "CLS"
			? [0.1, 0.25]
			: name === "INP"
				? [200, 500]
				: name === "TTFB"
					? [800, 1800]
					: [2500, 4000];
	if (value <= good) return "good";
	if (value <= poor) return "needs-improvement";
	return "poor";
}

export function webVitalPayload(name: WebVitalName, value: number): WebVitalPayload {
	const safe = Number.isFinite(value) && value >= 0 ? value : 0;
	return { name, value: Math.round(safe * 100) / 100, rating: webVitalRating(name, safe) };
}
