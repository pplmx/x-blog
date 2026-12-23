/** Shared helpers for talking to the offline service worker. */

export const SERVICE_WORKER_READY_TIMEOUT_MS = 5_000;

/** Resolve the active service worker without letting navigator.serviceWorker.ready
 *  hang forever when registration failed or the worker never activates. */
export async function getServiceWorkerClient(
	timeoutMs: number = SERVICE_WORKER_READY_TIMEOUT_MS,
): Promise<ServiceWorker | null> {
	if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return null;
	if (navigator.serviceWorker.controller) return navigator.serviceWorker.controller;
	const timeout = Promise.withResolvers<never>();
	const timer = window.setTimeout(
		() => timeout.reject(new Error("service worker ready timeout")),
		timeoutMs,
	);
	try {
		const registration = await Promise.race([navigator.serviceWorker.ready, timeout.promise]);
		return registration.active ?? null;
	} catch {
		return null;
	} finally {
		clearTimeout(timer);
	}
}

export interface ServiceWorkerMessageResult {
	/** True when a MessageChannel port was attached for an ack. */
	viaPort: boolean;
	ack: Record<string, unknown> | null;
}

/** Post a message to the worker and await its MessagePort ack when supported.
 *  Falls back to fire-and-forget when MessageChannel is unavailable. */
export function sendServiceWorkerMessage(
	sw: ServiceWorker | null,
	message: Record<string, unknown>,
	timeoutMs: number = 20_000,
): Promise<ServiceWorkerMessageResult> {
	if (!sw) return Promise.resolve({ viaPort: false, ack: null });
	if (typeof MessageChannel === "undefined") {
		try {
			sw.postMessage(message);
		} catch {
			// worker went away
		}
		return Promise.resolve({ viaPort: false, ack: null });
	}
	const deferred = Promise.withResolvers<ServiceWorkerMessageResult>();
	const channel = new MessageChannel();
	let settled = false;
	const timer = window.setTimeout(() => finish(null), timeoutMs);
	function finish(value: Record<string, unknown> | null) {
		if (settled) return;
		settled = true;
		clearTimeout(timer);
		try {
			channel.port1.close();
		} catch {
			// already closed
		}
		deferred.resolve({ viaPort: true, ack: value });
	}
	channel.port1.onmessage = (event) => {
		const data = event?.data;
		finish(data && typeof data === "object" ? (data as Record<string, unknown>) : null);
	};
	try {
		sw.postMessage(message, [channel.port2]);
	} catch {
		finish(null);
	}
	return deferred.promise;
}
