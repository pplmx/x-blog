/**
 * Safe localStorage access for auth/session state.
 *
 * Accessing `localStorage` can throw before any method call (Safari private
 * mode / blocked third-party storage), and getItem/setItem can throw later
 * (quota, revoked storage). Auth flows already completed server-side must
 * degrade to in-memory state instead of crashing a nav bar or admin layout.
 */

export function getSafeStorage(): Storage | null {
	try {
		if (
			typeof window === "undefined" ||
			typeof localStorage === "undefined" ||
			typeof localStorage.getItem !== "function"
		) {
			return null;
		}
		return localStorage;
	} catch {
		return null;
	}
}

export function readStoredValue(key: string): string | null {
	try {
		return getSafeStorage()?.getItem(key) ?? null;
	} catch {
		return null;
	}
}

export function writeStoredValue(key: string, value: string): boolean {
	const storage = getSafeStorage();
	if (!storage) return false;
	try {
		storage.setItem(key, value);
		return true;
	} catch {
		/* in-memory state still holds the session for this tab */
		return false;
	}
}

export function removeStoredValue(key: string): void {
	const storage = getSafeStorage();
	if (!storage) return;
	try {
		storage.removeItem(key);
	} catch {
		/* no-op: nothing persisted to clear */
	}
}
