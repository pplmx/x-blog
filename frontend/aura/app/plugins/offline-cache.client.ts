/** Register `/sw.js` on app boot in production for offline reading (best effort). */
import {
	SERVICE_WORKER_UPDATE_CHECK_INTERVAL_MS,
	checkForServiceWorkerUpdate,
	watchServiceWorkerRegistration,
} from "~~/composables/useServiceWorkerUpdate";

export default defineNuxtPlugin(() => {
	// import.meta.env.PROD (Vite) is replaced at build time; Nuxt's
	// import.meta.prod alias is not replaced in client-side bundles here.
	if (!import.meta.env.PROD) return;
	if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
	if (
		typeof window !== "undefined" &&
		!window.isSecureContext &&
		window.location.hostname !== "localhost" &&
		window.location.hostname !== "127.0.0.1"
	) {
		return;
	}
	void navigator.serviceWorker
		.register("/sw.js", { updateViaCache: "none" })
		.then((registration) => {
			watchServiceWorkerRegistration(registration);
		})
		.catch(() => {
			// Best-effort offline enhancement — a failed registration must not
			// break the page (e.g. unsupported storage / browser policy).
		});
	const checkWhenVisible = () => {
		if (document.visibilityState === "visible") void checkForServiceWorkerUpdate();
	};
	document.addEventListener("visibilitychange", checkWhenVisible);
	window.addEventListener("online", checkWhenVisible);
	window.addEventListener("focus", checkWhenVisible);
	window.setInterval(checkWhenVisible, SERVICE_WORKER_UPDATE_CHECK_INTERVAL_MS);
});
