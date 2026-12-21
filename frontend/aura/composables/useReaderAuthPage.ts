/**
 * Shared auth gate for reader-only pages.
 *
 * Every private reader page (follows, liked, highlights, notifications) must
 * behave the same: guests go to `/login` with a return path, a stale 401 drops
 * the dead token and heads to the same place, and signing out in the header
 * clears the shown state before redirecting. Centralizing those transitions
 * keeps the pages from drifting on the deep-link and session-expiry paths.
 */
import { watch } from "vue";
import { useReaderAuth } from "./useReaderAuth";

export interface ReaderAuthPageOptions {
	/** Runs on mount only when a session is present (initial page load). */
	onReady?: () => void | Promise<void>;
	/** Clear page-owned state when the reader signs out while mounted. */
	onSignedOut?: () => void;
}

export function useReaderAuthPage(redirectPath: string, options: ReaderAuthPageOptions = {}) {
	const router = useRouter();
	const { isAuthenticated, logout, isStaleSession } = useReaderAuth();
	const loginTarget = { path: "/login", query: { redirect: redirectPath } } as const;

	function redirectToLogin() {
		void router.replace(loginTarget);
	}

	/** Drop a stale session and redirect; returns false for unrelated errors. */
	function handleStaleSession(cause: unknown): boolean {
		if (!isStaleSession(cause)) return false;
		logout();
		redirectToLogin();
		return true;
	}

	onMounted(() => {
		if (!isAuthenticated.value) {
			redirectToLogin();
			return;
		}
		void options.onReady?.();
	});

	watch(isAuthenticated, (authed) => {
		if (authed) return;
		options.onSignedOut?.();
		redirectToLogin();
	});

	return { isAuthenticated, loginTarget, handleStaleSession, redirectToLogin };
}
