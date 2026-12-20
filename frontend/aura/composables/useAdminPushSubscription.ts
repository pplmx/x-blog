/**
 * Admin comment-moderation Web Push subscription state. Uses the shared
 * browser subscription but persists separately under `/api/admin/push/*`;
 * unsubscribe removes only the admin row. SSR-safe.
 */

import { ref } from "vue";
import { readStoredValue } from "~~/utils/safeStorage";
import {
	apiBase,
	ensurePushSubscription,
	fetchBackendPublicKey,
	getActiveSubscription,
	isSupported,
	serializePushSubscription,
} from "./usePushSubscription";

type AdminPushStatus =
	| "unsupported"
	| "unconfigured"
	| "idle"
	| "denied"
	| "subscribed"
	| "subscribing"
	| "unsubscribing";

// Singleton state shared by every consumer of the admin moderation toggle.
const status = ref<AdminPushStatus>("unsupported");

function adminHeaders(): Record<string, string> {
	const headers: Record<string, string> = { "Content-Type": "application/json" };
	const token = readStoredValue("admin_token");
	if (token) headers.Authorization = `Bearer ${token}`;
	return headers;
}

/** This admin's registered moderation endpoints from the backend ([] on error). */
async function fetchAdminSubscriptions(): Promise<string[]> {
	try {
		const res = await fetch(`${apiBase()}/api/admin/push/subscriptions`, {
			headers: adminHeaders(),
		});
		if (!res.ok) {
			// Session-expired/revoked admin token: route 401 → /admin/login?next=
			// like every other admin command (transport.ts flagAdminUnauthorized)
			// so the toggle doesn't misreport an expired session as "not
			// subscribed" (deep-dive finding class).
			if (res.status === 401) {
				useAdminAuth().handleAdminUnauthorized(window.location.pathname);
			}
			return [];
		}
		const data = await res.json().catch(() => null);
		const items: Array<{ endpoint: string }> = Array.isArray(data?.items) ? data.items : [];
		return items.map((item) => item.endpoint);
	} catch {
		return [];
	}
}

async function syncBackend(
	sub: PushSubscription,
	path: "subscribe" | "unsubscribe",
): Promise<void> {
	const res = await fetch(`${apiBase()}/api/admin/push/${path}`, {
		method: "POST",
		headers: adminHeaders(),
		body: JSON.stringify(serializePushSubscription(sub)),
	});
	if (!res.ok) {
		// Same session-expiry 401 → re-auth as fetchAdminSubscriptions: a dead
		// admin session must not surface as a generic push toggle failure.
		if (res.status === 401) {
			useAdminAuth().handleAdminUnauthorized(window.location.pathname);
		}
		throw new Error(`admin push ${path} failed (${res.status})`);
	}
}

/**
 * (Re)sync with the backend on mount: reloading a previously-opted-in admin
 * keeps the toggle in the "subscribed" state even though the browser push
 * subscription may also back reader notifications.
 */
async function init(): Promise<void> {
	if (!isSupported()) {
		status.value = "unsupported";
		return;
	}
	if (!(await fetchBackendPublicKey())) {
		status.value = "unconfigured";
		return;
	}
	if (Notification.permission === "denied") {
		status.value = "denied";
		return;
	}
	const browserSub = await getActiveSubscription();
	const registered = await fetchAdminSubscriptions();
	status.value = browserSub && registered.includes(browserSub.endpoint) ? "subscribed" : "idle";
}

/** Opt this browser into moderation alerts (reuses an existing push subscription). */
async function subscribe(): Promise<void> {
	if (!isSupported() || status.value === "denied") return;
	const publicKey = await fetchBackendPublicKey();
	if (!publicKey) {
		status.value = "unconfigured";
		return;
	}
	status.value = "subscribing";
	try {
		const sub = await ensurePushSubscription(publicKey);
		if (!sub) {
			status.value = "denied";
			return;
		}
		await syncBackend(sub, "subscribe");
		status.value = "subscribed";
	} catch (err) {
		// Rethrow so the initiating toggle surfaces the transient failure
		// (per-call-site feedback, matching the reader composable).
		status.value = "idle";
		throw err;
	}
}

/** Opt this browser out. Removes ONLY the backend admin row — never destroys
 * the shared browser subscription, so the reader's notifications survive. */
async function unsubscribe(): Promise<void> {
	if (!isSupported()) return;
	status.value = "unsubscribing";
	try {
		const sub = await getActiveSubscription();
		if (sub) {
			// Best-effort backend removal (the endpoint may already be gone).
			await syncBackend(sub, "unsubscribe").catch(() => {});
		}
		status.value = "idle";
	} catch (err) {
		status.value = "subscribed";
		throw err;
	}
}

export function useAdminPushSubscription() {
	return { status, init, subscribe, unsubscribe };
}
