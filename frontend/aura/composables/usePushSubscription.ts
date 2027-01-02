/** Reader Web Push opt-in: fetch VAPID key, register `/sw.js`, persist subscription, expose SSR-safe status. */

import { ref } from "vue";
import { base64urlToBytes, bytesToBase64url } from "~~/utils/base64url";
import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";

export type PushStatus =
	| "unsupported"
	| "unconfigured"
	| "idle"
	| "denied"
	| "subscribed"
	| "subscribing"
	| "unsubscribing";

// New-post notification preference for THIS browser: whether
// it wants new-post pushes and, if so, whether narrowed to one followed
// category (null = all new posts). Kept in module scope so the category-page
// follow button and later subscribes share one source of truth.
interface NewPostPrefs {
	want: boolean;
	categoryId: number | null;
}

const PUSH_PREFS_KEY = "push_new_post_prefs_v1";

function loadNewPostPrefs(): NewPostPrefs {
	const raw = readStoredValue(PUSH_PREFS_KEY);
	if (!raw) return { want: false, categoryId: null };
	try {
		const parsed = JSON.parse(raw) as Partial<NewPostPrefs> | null;
		const want = parsed?.want === true;
		const categoryId =
			typeof parsed?.categoryId === "number" && Number.isInteger(parsed.categoryId)
				? parsed.categoryId
				: null;
		return { want, categoryId };
	} catch {
		return { want: false, categoryId: null };
	}
}

function saveNewPostPrefs(prefs: NewPostPrefs): void {
	newPostPrefs.value = prefs;
	writeStoredValue(PUSH_PREFS_KEY, JSON.stringify(prefs));
}

const newPostPrefs = ref<NewPostPrefs>(loadNewPostPrefs());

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

export interface PushSubscriptionBody {
	endpoint: string;
	keys: { p256dh: string; auth: string };
}

/** Serialize a browser PushSubscription into the backend's wire shape. */
export function serializePushSubscription(sub: PushSubscription): PushSubscriptionBody {
	return {
		endpoint: sub.endpoint,
		keys: {
			p256dh: bytesToBase64url(sub.getKey("p256dh")),
			auth: bytesToBase64url(sub.getKey("auth")),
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
	const registration = await navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" });
	await navigator.serviceWorker.ready;
	if (Notification.permission !== "granted") {
		const permission = await Notification.requestPermission();
		if (permission !== "granted") return null;
	}
	let sub = await registration.pushManager.getSubscription();
	if (!sub) {
		sub = await registration.pushManager.subscribe({
			userVisibleOnly: true,
			applicationServerKey: base64urlToBytes(publicKey),
		});
	}
	return sub;
}

let cachedVapidKey: string | null = null;
let vapidKeyInFlight: Promise<string | null> | null = null;

export async function fetchBackendPublicKey(): Promise<string | null> {
	if (cachedVapidKey) return cachedVapidKey;
	if (vapidKeyInFlight) return vapidKeyInFlight;
	const request = Promise.resolve()
		.then(async () => {
			try {
				const res = await fetch(`${apiBase()}/api/push/vapid-public-key`);
				if (!res.ok) return null;
				const data = await res.json().catch(() => null);
				if (typeof data?.public_key !== "string") return null;
				cachedVapidKey = data.public_key;
				return data.public_key;
			} catch {
				return null;
			}
		})
		.finally(() => {
			if (vapidKeyInFlight === request) vapidKeyInFlight = null;
		});
	vapidKeyInFlight = request;
	return request;
}

export interface PushSubscriptionControllerConfig {
	/** After the key/permission checks, decide whether the browser is opted in. */
	isSubscribed: (browserSub: PushSubscription | null) => boolean | Promise<boolean>;
	/** Persist or remove this browser's subscription in the target backend surface. */
	sync: (sub: PushSubscription, path: "subscribe" | "unsubscribe") => Promise<void>;
	/** Whether unsubscribe also destroys the shared browser subscription (reader yes; admin no). */
	unsubscribeBrowser?: boolean;
}

/**
 * Shared browser-push state machine for reader and admin subscriptions.
 *
 * Both surfaces fetch the VAPID key, request permission once, persist the
 * subscription, and expose the same status values. Only the backend sync call
 * and whether local `sub.unsubscribe()` runs differ. Keeping one controller also
 * gives both paths the same single-flight subscribe guard (a double-click while
 * the VAPID key round-trip is still pending must not run two permission flows).
 */
export function createPushSubscriptionController(config: PushSubscriptionControllerConfig) {
	const status = ref<PushStatus>("unsupported");
	let inFlight: Promise<void> | null = null;
	let initInFlight: Promise<void> | null = null;

	async function init(): Promise<void> {
		if (!isSupported()) {
			status.value = "unsupported";
			return;
		}
		// Two SubscribeButton instances (desktop + mobile nav) mount on the
		// same page; share one init flow instead of racing two key/status reads.
		if (initInFlight) return initInFlight;
		const run = Promise.resolve()
			.then(async () => {
				if (Notification.permission === "denied") {
					status.value = "denied";
					return;
				}
				if (!(await fetchBackendPublicKey())) {
					status.value = "unconfigured";
					return;
				}
				const browserSub = await getActiveSubscription();
				status.value = (await config.isSubscribed(browserSub)) ? "subscribed" : "idle";
			})
			.finally(() => {
				if (initInFlight === run) initInFlight = null;
			});
		initInFlight = run;
		return run;
	}

	async function subscribe(): Promise<void> {
		if (!isSupported() || status.value === "denied") return;
		if (inFlight) return inFlight; // single-flight: join the running subscribe
		const flow = (async () => {
			if (Notification.permission === "denied") {
				status.value = "denied";
				return;
			}
			const publicKey = await fetchBackendPublicKey();
			if (!publicKey) {
				status.value = "unconfigured";
				return;
			}
			status.value = "subscribing";
			let sub: PushSubscription | null = null;
			try {
				sub = await ensurePushSubscription(publicKey);
				if (!sub) {
					status.value = "denied";
					return;
				}
				await config.sync(sub, "subscribe");
				status.value = "subscribed";
			} catch (err) {
				// Do not leave a browser subscription alive when the backend upsert
				// failed; otherwise reload init() sees it and reports "subscribed"
				// forever without any deliverable endpoint row.
				if (sub && typeof sub.unsubscribe === "function") {
					await sub.unsubscribe().catch(() => undefined);
				}
				status.value = "idle";
				throw err;
			}
		})();
		inFlight = flow;
		try {
			return await flow;
		} finally {
			if (inFlight === flow) inFlight = null;
		}
	}

	async function unsubscribe(): Promise<void> {
		if (!isSupported()) return;
		status.value = "unsubscribing";
		try {
			const sub = await getActiveSubscription();
			if (sub) {
				// Best-effort backend removal (the endpoint may already be gone).
				await config.sync(sub, "unsubscribe").catch(() => {});
				if (config.unsubscribeBrowser) await sub.unsubscribe();
			}
			status.value = "idle";
		} catch (err) {
			status.value = "subscribed";
			throw err;
		}
	}

	return { status, init, subscribe, unsubscribe };
}
let lastSyncedBindingKey = "";

async function syncBackend(
	sub: PushSubscription,
	path: "subscribe" | "unsubscribe",
	prefs?: NewPostPrefs,
	includePrefs = true,
): Promise<void> {
	// Send the reader JWT when present so the backend binds this subscription
	// to the reader account (targeted reply notifications).
	// Anonymous browsers subscribe without it and only receive broadcasts.
	const headers: Record<string, string> = { "Content-Type": "application/json" };
	const token = readStoredValue("reader_token");
	if (token) headers.Authorization = `Bearer ${token}`;
	const bodyPrefs = path === "subscribe" ? (prefs ?? newPostPrefs.value) : newPostPrefs.value;
	const payload: Record<string, unknown> = { ...serializePushSubscription(sub) };
	if (includePrefs) {
		payload.want_new_posts = bodyPrefs.want;
		payload.new_post_category_id = bodyPrefs.categoryId;
	}
	const res = await fetch(`${apiBase()}/api/push/${path}`, {
		method: "POST",
		headers,
		// On unsubscribe the backend only needs the endpoint; prefs ride along
		// on subscribe (and resubscribe-with-prefs) to upsert the opt-in.
		body: JSON.stringify(payload),
	});
	if (!res.ok) throw new Error(`push ${path} failed (${res.status})`);
	if (path === "subscribe") {
		lastSyncedBindingKey = `${sub.endpoint}|${readStoredValue("reader_token") ?? ""}`;
	} else {
		// The row is gone; force the next login/subscribe to re-sync its binding.
		lastSyncedBindingKey = "";
	}
}

const pushController = createPushSubscriptionController({
	isSubscribed: (browserSub) => browserSub !== null,
	sync: (sub, path) => syncBackend(sub, path),
	unsubscribeBrowser: true,
});
const { status } = pushController;

/** Opt this browser in: remember prefs and join the shared single-flight flow. */
async function subscribe(prefs?: NewPostPrefs): Promise<void> {
	if (prefs) saveNewPostPrefs(prefs);
	return pushController.subscribe();
}

async function unsubscribe(): Promise<void> {
	await pushController.unsubscribe();
	saveNewPostPrefs({ want: false, categoryId: null });
}

/**
 * Re-stamp the reader on an existing subscription after an auth change (e.g.
 * he just signed in). A browser that subscribed while anonymous stays
 * anonymous-bound until this runs; reply notifications are only
 * delivered to reader-bound subscriptions. Anonymous re-stamp is a no-op on
 * the backend (reader_id preserved), matching the conservative opt-in model.
 */
let bindingSyncInFlight: Promise<void> | null = null;

async function syncReaderBinding(): Promise<void> {
	if (!isSupported() || status.value !== "subscribed") return;
	if (bindingSyncInFlight) return bindingSyncInFlight;
	const run = Promise.resolve()
		.then(async () => {
			const sub = await getActiveSubscription();
			if (!sub) return;
			const key = `${sub.endpoint}|${readStoredValue("reader_token") ?? ""}`;
			if (key === lastSyncedBindingKey) return;
			// Module prefs reset on reload; omit them so binding re-stamp keeps
			// the backend's recorded new-post preferences intact.
			await syncBackend(sub, "subscribe", undefined, false).catch(() => {});
		})
		.finally(() => {
			if (bindingSyncInFlight === run) bindingSyncInFlight = null;
		});
	bindingSyncInFlight = run;
	return run;
}

/**
 * Set this browser's new-post notification prefs. When
 * already subscribed the prefs are upserted on the backend immediately
 * (subscribe is an endpoint-keyed upsert); otherwise they are remembered so
 * the next subscribe carries them.
 */
async function setNewPostPrefs(prefs: NewPostPrefs): Promise<void> {
	saveNewPostPrefs(prefs);
	if (!isSupported() || status.value !== "subscribed") return;
	const sub = await getActiveSubscription();
	if (sub) await syncBackend(sub, "subscribe", prefs);
}

export function usePushSubscription() {
	return {
		status,
		init: pushController.init,
		subscribe,
		unsubscribe,
		syncReaderBinding,
		setNewPostPrefs,
		newPostPrefs,
	};
}
