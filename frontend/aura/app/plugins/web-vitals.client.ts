/**
 * Privacy-safe Core Web Vitals beacon.
 *
 * Measurements are sent once per page as aggregate metric/rating values; the
 * URL, query string, reader identity and element selectors are never included.
 * Uses sendBeacon when available so a pagehide flush is not cancelled by SPA
 * navigation.
 */
import {
	updateCls,
	webVitalPayload,
	webVitalRoute,
	type ClsSession,
	type WebVitalName,
} from "~~/utils/webVitals";

export default defineNuxtPlugin(() => {
	if (typeof window === "undefined" || typeof PerformanceObserver === "undefined") return;

	const sent = new Set<WebVitalName>();
	const observers: PerformanceObserver[] = [];
	let lcp = 0;
	let inp = 0;
	let cls: ClsSession = { value: 0, session: 0, first: 0, last: 0 };

	function send(name: WebVitalName, value: number): void {
		if (sent.has(name)) return;
		sent.add(name);
		const body = JSON.stringify(webVitalPayload(name, value, webVitalRoute(location.pathname)));
		try {
			if (navigator.sendBeacon) {
				navigator.sendBeacon("/api/vitals", new Blob([body], { type: "application/json" }));
			} else {
				void fetch("/api/vitals", {
					method: "POST",
					body,
					headers: { "Content-Type": "application/json" },
					keepalive: true,
				});
			}
		} catch {
			// Telemetry must never affect the reader experience.
		}
	}

	function observe(
		type: string,
		callback: (entry: PerformanceEntry & Record<string, any>) => void,
	): void {
		try {
			const observer = new PerformanceObserver((list) => {
				for (const entry of list.getEntries())
					callback(entry as PerformanceEntry & Record<string, any>);
			});
			observer.observe({ type, buffered: true });
			observers.push(observer);
		} catch {
			// Unsupported entry type: keep the remaining metrics working.
		}
	}

	observe("largest-contentful-paint", (entry) => {
		const value =
			Number(entry.renderTime) || Number(entry.loadTime) || Number(entry.startTime) || 0;
		lcp = Math.max(lcp, value);
	});
	observe("layout-shift", (entry) => {
		if (!entry.hadRecentInput) {
			cls = updateCls(cls, Number(entry.startTime) || 0, Number(entry.value) || 0);
		}
	});
	observe("event", (entry) => {
		if (entry.interactionId) inp = Math.max(inp, Number(entry.duration) || 0);
	});

	const navigation = performance.getEntriesByType("navigation")[0] as
		| PerformanceNavigationTiming
		| undefined;
	if (navigation) send("TTFB", Math.max(0, navigation.responseStart - navigation.startTime));

	const flush = () => {
		if (lcp > 0) send("LCP", lcp);
		send("CLS", cls.value);
		if (inp > 0) send("INP", inp);
		for (const observer of observers) observer.disconnect();
		observers.length = 0;
	};

	addEventListener("pagehide", flush, { once: true });
	addEventListener("visibilitychange", () => {
		if (document.visibilityState === "hidden") flush();
	});
});
