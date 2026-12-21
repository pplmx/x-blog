/**
 * Admin comment-moderation Web Push subscription state. Uses the shared
 * browser subscription but persists separately under `/api/admin/push/*`;
 * unsubscribe removes only the admin row. SSR-safe.
 */

import { readStoredValue } from "~~/utils/safeStorage";
import {
	apiBase,
	createPushSubscriptionController,
	serializePushSubscription,
} from "./usePushSubscription";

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
 * Singleton state shared by every consumer of the admin moderation toggle.
 * Init only reports subscribed when this browser's endpoint is registered in
 * the admin table; unsubscribe removes only that backend row and never destroys
 * the shared browser subscription (so reader notifications survive).
 */
const controller = createPushSubscriptionController({
	isSubscribed: async (browserSub) => {
		const registered = await fetchAdminSubscriptions();
		return browserSub !== null && registered.includes(browserSub.endpoint);
	},
	sync: (sub, path) => syncBackend(sub, path),
	unsubscribeBrowser: false,
});

export function useAdminPushSubscription() {
	return controller;
}
