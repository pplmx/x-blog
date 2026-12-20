/** Reader Web Push opt-in: fetch VAPID key, register `/sw.js`, persist subscription, expose SSR-safe status. */

import { ref } from "vue";
import { readStoredValue } from "~~/utils/safeStorage";

type PushStatus =
	| "unsupported"
	| "unconfigured"
	| "idle"
	| "denied"
	| "subscribed"
	| "subscribing"
	| "unsubscribing";

// Singleton state shared by every consumer (header button etc.) — mirrors the
// useBookmarks module-scoped-state pattern.
const status = ref<PushStatus>("unsupported");

// New-post notification preference for THIS browser: whether
// it wants new-post pushes and, if so, whether narrowed to one followed
// category (null = all new posts). Kept in module scope so the category-page
// follow button and later subscribes share one source of truth.
interface NewPostPrefs {
	want: boolean;
	categoryId: number | null;
}

const newPostPrefs = ref<NewPostPrefs>({ want: false, categoryId: null });

/** Decode the base64url VAPID public key into the bytes pushManager expects. */
export function urlBase64ToUint8Array(base64: string): Uint8Array<ArrayBuffer> {
	const padding = "=".repeat((4 - (base64.length % 4)) % 4);
	const normalized = (base64 + padding).replace(/-/g, "+").replace(/_/g, "/");
	const raw = window.atob(normalized);
	// new Uint8Array(new ArrayBuffer(n)) — TS 6 generic-typed arrays: a bare
	// `new Uint8Array(n)` is Uint8Array<ArrayBufferLike>, which PushManager's
	// applicationServerKey (BufferSource = ArrayBufferView<ArrayBuffer>) rejects.
	const bytes = new Uint8Array(new ArrayBuffer(raw.length));
	for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
	return bytes;
}

export function isSupported(): boolean {
	return (
		typeof window !== "undefined" &&
		"serviceWorker" in navigator &&
		"PushManager" in window &&
		"Notification" in window
	);
}

export function apiBase(): string {
	return useRuntimeConfig().public.apiUrl || "";
}

/** Encode raw subscription key bytes as unpadded base64url. */
export function bufferToBase64Url(buffer: ArrayBuffer | null): string {
	const bytes = new Uint8Array(buffer ?? new ArrayBuffer(0));
	let binary = "";
	bytes.forEach((byte) => {
		binary += String.fromCharCode(byte);
	});
	return window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export interface PushSubscriptionBody {
	endpoint: string;
	keys: { p256dh: string; auth: string };
}

/** Serialize a browser PushSubscription into the backend's wire shape. */
export function serializePushSubscription(sub: PushSubscription): PushSubscriptionBody {
	return {
		endpoint: sub.endpoint,
		keys: {
			p256dh: bufferToBase64Url(sub.getKey("p256dh")),
			auth: bufferToBase64Url(sub.getKey("auth")),
		},
	};
}

export async function getActiveSubscription(): Promise<PushSubscription | null> {
	const registration = await navigator.serviceWorker.getRegistration("/sw.js");
	if (!registration) return null;
	return registration.pushManager.getSubscription();
}

/**
 * Register the service worker, obtain notification permission, and return the
 * browser's push subscription (creating it if needed). Null when permission is
 * denied; throws on registration/subscription failures.
 */
export async function ensurePushSubscription(publicKey: string): Promise<PushSubscription | null> {
	const registration = await navigator.serviceWorker.register("/sw.js");
	await navigator.serviceWorker.ready;
	if (Notification.permission !== "granted") {
		const permission = await Notification.requestPermission();
		if (permission !== "granted") return null;
	}
	let sub = await registration.pushManager.getSubscription();
	if (!sub) {
		sub = await registration.pushManager.subscribe({
			userVisibleOnly: true,
			applicationServerKey: urlBase64ToUint8Array(publicKey),
		});
	}
	return sub;
}

export async function fetchBackendPublicKey(): Promise<string | null> {
	try {
		const res = await fetch(`${apiBase()}/api/push/vapid-public-key`);
		if (!res.ok) return null;
		const data = await res.json().catch(() => null);
		return typeof data?.public_key === "string" ? data.public_key : null;
	} catch {
		return null;
	}
}

async function syncBackend(
	sub: PushSubscription,
	path: "subscribe" | "unsubscribe",
	prefs?: NewPostPrefs,
): Promise<void> {
	// Send the reader JWT when present so the backend binds this subscription
	// to the reader account (targeted reply notifications).
	// Anonymous browsers subscribe without it and only receive broadcasts.
	const headers: Record<string, string> = { "Content-Type": "application/json" };
	const token = readStoredValue("reader_token");
	if (token) headers.Authorization = `Bearer ${token}`;
	const bodyPrefs = path === "subscribe" ? (prefs ?? newPostPrefs.value) : newPostPrefs.value;
	const res = await fetch(`${apiBase()}/api/push/${path}`, {
		method: "POST",
		headers,
		// On unsubscribe the backend only needs the endpoint; prefs ride along
		// on subscribe (and resubscribe-with-prefs) to upsert the opt-in.
		body: JSON.stringify({
			...serializePushSubscription(sub),
			want_new_posts: bodyPrefs.want,
			new_post_category_id: bodyPrefs.categoryId,
		}),
	});
	if (!res.ok) throw new Error(`push ${path} failed (${res.status})`);
}

/**
 * (Re)sync state with the browser on mount: re-detects an existing push
 * subscription so reloading a previously-opted-in visitor keeps the button in
 * the "subscribed" state without an extra backend round-trip.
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
	status.value = (await getActiveSubscription()) ? "subscribed" : "idle";
}

// In-flight single-flight: a second subscribe() call while one is pending must
// coalesce onto the running flow, not start its own. status flips to
// "subscribing" only AFTER the backend key round-trip, so a double-click (or
// the header bell + a thread/category follow in the same tick) used to slip
// two `Notification.requestPermission()` flows through that window — the
// browser rejects the second, and the loser's catch reverted the SHARED module
// status to a false "denied", disabling every push affordance app-wide until
// the reader resets browser settings (deep-dive finding).
let inFlight: Promise<void> | null = null;

/** Opt this browser in: register the SW, request permission once, subscribe. */
async function subscribe(prefs?: NewPostPrefs): Promise<void> {
	if (prefs) newPostPrefs.value = prefs;
	if (!isSupported() || status.value === "denied") return;
	if (inFlight) return inFlight; // single-flight: join the running subscribe
	const flow = (async () => {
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
			// Transient failure: the browser state reverts to a retryable "idle"
			// HERE, and the error is RETHROWN so the initiating caller surfaces it.
			// (A module-scoped error ref caused a comment-thread/category follow
			// failure to flash the header button — the wrong widget re-open.)
			status.value = "idle";
			throw err;
		}
	})();
	inFlight = flow;
	try {
		return await flow;
	} finally {
		// Clear only our own flow: if prefs changed between the coalesced call and
		// this one the guard still holds one in-flight subscribe at a time.
		if (inFlight === flow) inFlight = null;
	}
}

/** Opt this browser out: forget it on the backend, then unsubscribe locally. */
async function unsubscribe(): Promise<void> {
	if (!isSupported()) return;
	status.value = "unsubscribing";
	try {
		const sub = await getActiveSubscription();
		if (sub) {
			// Best-effort backend removal (the endpoint may already be gone).
			await syncBackend(sub, "unsubscribe").catch(() => {});
			await sub.unsubscribe();
		}
		status.value = "idle";
	} catch (err) {
		status.value = "subscribed";
		throw err;
	}
}

/**
 * Re-stamp the reader on an existing subscription after an auth change (e.g.
 * he just signed in). A browser that subscribed while anonymous stays
 * anonymous-bound until this runs; reply notifications are only
 * delivered to reader-bound subscriptions. Anonymous re-stamp is a no-op on
 * the backend (reader_id preserved), matching the conservative opt-in model.
 */
async function syncReaderBinding(): Promise<void> {
	if (!isSupported() || status.value !== "subscribed") return;
	const sub = await getActiveSubscription();
	if (sub) await syncBackend(sub, "subscribe").catch(() => {});
}

/**
 * Set this browser's new-post notification prefs. When
 * already subscribed the prefs are upserted on the backend immediately
 * (subscribe is an endpoint-keyed upsert); otherwise they are remembered so
 * the next subscribe carries them.
 */
async function setNewPostPrefs(prefs: NewPostPrefs): Promise<void> {
	newPostPrefs.value = prefs;
	if (!isSupported() || status.value !== "subscribed") return;
	const sub = await getActiveSubscription();
	if (sub) await syncBackend(sub, "subscribe", prefs);
}

export function usePushSubscription() {
	return {
		status,
		init,
		subscribe,
		unsubscribe,
		syncReaderBinding,
		setNewPostPrefs,
		newPostPrefs,
	};
}
