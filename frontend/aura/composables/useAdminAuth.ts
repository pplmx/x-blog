/** Admin auth state backed by `localStorage`; SSR returns unauthenticated and expired JWT `exp` reads as logged out. */

const ADMIN_TOKEN_KEY = "admin_token";

function hasLocalStorage(): boolean {
	// typeof window guards SSR: on Node ≥22 with the webstorage flag the
	// localStorage global can exist without getItem being a function, which
	// crashed admin pages during SSR. Only browsers have a usable localStorage.
	return (
		typeof window !== "undefined" &&
		typeof localStorage !== "undefined" &&
		typeof localStorage.getItem === "function"
	);
}

/** The JWT `exp` claim in seconds since epoch, or null when absent/unparseable. */
function tokenExpirySeconds(token: string): number | null {
	try {
		const payload = token.split(".")[1];
		if (!payload) return null;
		const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
		const claims = JSON.parse(json) as { exp?: unknown };
		return typeof claims.exp === "number" ? claims.exp : null;
	} catch {
		return null; // malformed token — handled by the server as a 401
	}
}

/**
 * True when a usable admin session is stored: a token exists AND is not yet
 * expired. An expired token is dropped (so auth state reads logged-out and the
 * existing layout guard sends the admin back to /admin/login). A token without
 * an `exp` claim (legacy / malformed) is kept — the server still validates it,
 * and the 401 guard catches server-side rejection.
 */
function hasValidAdminToken(): boolean {
	if (!hasLocalStorage()) return false;
	const token = localStorage.getItem(ADMIN_TOKEN_KEY);
	if (!token) return false;
	const exp = tokenExpirySeconds(token);
	if (exp === null) return true;
	if (exp * 1000 <= Date.now()) {
		localStorage.removeItem(ADMIN_TOKEN_KEY);
		return false;
	}
	return true;
}

// Shared singleton state (mirrors useBookmarks/usePushSubscription): every
// useAdminAuth caller (the admin layout, login, logout buttons) observes the
// same ref. A per-call ref meant the layout's copy never saw login() setting
// it to true, leaving a blank page after SPA-navigating to /admin/posts.
// Safe on SSR: login/logout only ever run client-side, so the server's module
// copy stays false and each browser has its own client-bundle instance.
const isAuthenticated = ref(false);

export function useAdminAuth() {
	// Re-read the store on every call (client-side only). An expired-but-present
	// token is dropped here, so a return visit / SPA remount of an admin page
	// after the session lapsed reads as logged-out and the layout's unauth
	// redirect fires.
	if (hasLocalStorage()) {
		isAuthenticated.value = hasValidAdminToken();
	}

	const login = (token: string) => {
		if (hasLocalStorage()) {
			localStorage.setItem(ADMIN_TOKEN_KEY, token);
		}
		isAuthenticated.value = true;
	};

	const logout = () => {
		if (hasLocalStorage()) {
			localStorage.removeItem(ADMIN_TOKEN_KEY);
		}
		isAuthenticated.value = false;
		// Redirect to login page
		if (typeof navigateTo !== "undefined") {
			navigateTo("/admin/login", { replace: true });
		}
	};

	/** Drop the stale admin session on 401 and hard-redirect to login, preserving an internal `returnTo` path. */
	const handleAdminUnauthorized = (returnTo?: string): void => {
		if (hasLocalStorage()) {
			localStorage.removeItem(ADMIN_TOKEN_KEY);
		}
		isAuthenticated.value = false;
		if (typeof window !== "undefined") {
			const isInternalAdminPath =
				typeof returnTo === "string" &&
				returnTo.startsWith("/admin/") &&
				!returnTo.startsWith("//") &&
				!returnTo.includes("://");
			window.location.replace(
				isInternalAdminPath ? `/admin/login?next=${encodeURIComponent(returnTo)}` : "/admin/login",
			);
		}
	};

	return { isAuthenticated, login, logout, handleAdminUnauthorized };
}

/**
 * Check if the admin is authenticated (synchronous, client-side): a token must
 * exist AND not be expired. Expired tokens are dropped (see hasValidAdminToken).
 */
export function isAdminAuthenticated(): boolean {
	return hasValidAdminToken();
}

/**
 * Admin login — calls the backend login endpoint and stores the token.
 * Returns `{ data, pending, error }` from useFetch.
 */
export async function adminLoginRequest(username: string, password: string) {
	// `~~` = project rootDir (Nuxt 4: `~` is srcDir = app/, which broke the
	// production build — the import resolved to app/composables/useApi).
	const { adminLogin } = await import("~~/api/admin/auth");
	return adminLogin(username, password);
}
