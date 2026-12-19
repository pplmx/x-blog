/** Shared service-worker update state and explicit activation. */
import { ref } from "vue";

export const SERVICE_WORKER_UPDATE_CHECK_INTERVAL_MS = 30 * 60 * 1000;

const updateAvailable = ref(false);
const applyingUpdate = ref(false);
const watchedRegistrations = new WeakSet<object>();
let watchedRegistration: ServiceWorkerRegistration | null = null;
let lastUpdateCheck = 0;
let reloadRequested = false;

function serviceWorkerAvailable(): boolean {
	return typeof navigator !== "undefined" && "serviceWorker" in navigator;
}

function waitingWorkerFor(registration: ServiceWorkerRegistration): ServiceWorker | null {
	if (registration.waiting) return registration.waiting;
	const installing = registration.installing;
	if (installing && installing.state === "installed") return installing;
	return null;
}

function markWaitingWorker(registration: ServiceWorkerRegistration): void {
	if (waitingWorkerFor(registration) && navigator.serviceWorker.controller) {
		watchedRegistration = registration;
		updateAvailable.value = true;
	}
}

/**
 * Track a registration for updates. A waiting/installed worker only counts as
 * an update when a controller already exists — a first install activates
 * automatically and must not show the refresh banner.
 */
export function watchServiceWorkerRegistration(registration: ServiceWorkerRegistration): void {
	if (!registration) return;
	watchedRegistration = registration;
	markWaitingWorker(registration);
	if (watchedRegistrations.has(registration)) return;
	watchedRegistrations.add(registration);
	registration.addEventListener("updatefound", () => {
		const installing = registration.installing;
		if (!installing) return;
		installing.addEventListener("statechange", () => {
			if (installing.state === "installed") markWaitingWorker(registration);
		});
	});
}

/** Ask the browser to check for an updated worker, throttled on tab visibility. */
export async function checkForServiceWorkerUpdate(
	options: { force?: boolean } = {},
): Promise<void> {
	if (!serviceWorkerAvailable()) return;
	const now = Date.now();
	if (!options.force && now - lastUpdateCheck < SERVICE_WORKER_UPDATE_CHECK_INTERVAL_MS) return;
	lastUpdateCheck = now;
	try {
		const registration =
			watchedRegistration ?? (await navigator.serviceWorker.getRegistration("/sw.js"));
		if (!registration) return;
		watchServiceWorkerRegistration(registration);
		await registration.update();
		markWaitingWorker(registration);
	} catch {
		// Best-effort background check; offline or restricted contexts stay quiet.
	}
}

function reloadPage(): void {
	if (reloadRequested) return;
	reloadRequested = true;
	if (typeof window !== "undefined") window.location.reload();
}

/**
 * Activate a waiting worker on explicit user action. The page reloads once the
 * new worker takes control so all open assets and requests belong to the same
 * version; without a waiting worker a plain reload is still safe.
 */
export async function applyServiceWorkerUpdate(): Promise<void> {
	if (!serviceWorkerAvailable() || applyingUpdate.value) return;
	applyingUpdate.value = true;
	try {
		const registration =
			watchedRegistration ?? (await navigator.serviceWorker.getRegistration("/sw.js"));
		if (!registration) {
			applyingUpdate.value = false;
			return;
		}
		const waiting = waitingWorkerFor(registration);
		if (!waiting) {
			reloadPage();
			return;
		}
		navigator.serviceWorker.addEventListener("controllerchange", reloadPage, { once: true });
		waiting.postMessage({ type: "skip-waiting" });
	} catch {
		applyingUpdate.value = false;
	}
}

export function useServiceWorkerUpdate() {
	return {
		updateAvailable,
		applyingUpdate,
		applyUpdate: applyServiceWorkerUpdate,
		checkForUpdate: checkForServiceWorkerUpdate,
	};
}
