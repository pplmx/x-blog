/**
 * Reader authentication composable.
 *
 * Manages the reader JWT ("reader_token" in localStorage) + the profile for
 * the signed-in reader, mirroring useAdminAuth. Distinct from admin auth: a
 * reader token is audience-separated from admin (aud=x-blog-reader) and must
 * never be reused against admin endpoints, so it lives in its own store key.
 *
 * Usage:
 *   const { isAuthenticated, reader, login, register, resetPassword, logout } = useReaderAuth();
 */

import { apiErrorMessage } from "~~/api/errors";
import { clearBookmarksForLogout } from "./useBookmarks";
import { whenClientReady } from "./useHydrated";
import { clearLikesForLogout } from "./useLikes";
import { resetNotificationBadge } from "./useNotificationBadge";
import { usePushSubscription } from "./usePushSubscription";
import { useRecentlyViewed } from "./useRecentlyViewed";
import {
	getSafeStorage,
	readStoredValue,
	removeStoredValue,
	writeStoredValue,
} from "~~/utils/safeStorage";
import type {
	ReaderLoginResponse,
	ReaderPasswordChangeResponse,
	ReaderProfile,
} from "~~/api/reader/auth";

const READER_TOKEN_KEY = "reader_token";

function loadProfile(): ReaderProfile | null {
	try {
		const raw = readStoredValue("reader_profile");
		return raw ? (JSON.parse(raw) as ReaderProfile) : null;
	} catch {
		return null;
	}
}

function saveProfile(profile: ReaderProfile | null): void {
	if (profile) writeStoredValue("reader_profile", JSON.stringify(profile));
	else removeStoredValue("reader_profile");
}

/**
 * Drop browser-local reader activity and the push binding when leaving or
 * switching accounts: bookmarks/likes/history are merged into whichever reader
 * signs in next, so leftovers from a previous account would leak its reading
 * list into the new one (and push notifications stay bound to the old reader).
 */
function clearReaderLocalState(): void {
	resetNotificationBadge();
	clearBookmarksForLogout();
	clearLikesForLogout();
	useRecentlyViewed().clear();
	void usePushSubscription()
		.unsubscribe()
		.catch(() => {});
}

// Shared singleton state (mirrors useBookmarks/useAdminAuth): every caller
// (layout nav, /login page, bookmark sync) observes the same refs.
const isAuthenticated = ref(false);
const reader = ref<ReaderProfile | null>(null);

/**
 * True when a rejected reader API call means an expired/invalid reader session
 * — NOT a business-level 401. The backend uses the same status for
 * two different conditions: the auth dependency raises 401 (detail "Could not
 * validate credentials") on an expired/revoked token, while /me/password and
 * /me/account raise 401 ("Incorrect current password") on a genuinely wrong
 * current password. Conflating the two made the account page report "wrong
 * password" for a dead session (and, via the wrong status shape, sometimes
 * show a generic error). Distinguish by the error body's detail.
 */
export function isStaleSession(cause: unknown): boolean {
	const status =
		(cause as { statusCode?: number } | undefined)?.statusCode ??
		(cause as { response?: { status?: number } } | undefined)?.response?.status;
	if (status !== 401) return false;
	// The backend wraps reader rejections in {"error":{"message":...}}, surfaced
	// by command() on `error.data` / `error.response._data`. /me/password and
	// /me/account raise 401 for both a dead session and a wrong current password;
	// inspect the envelope message so a wrong password is a form error, not a
	// silent sign-out.
	const data =
		(cause as { response?: { _data?: unknown } } | undefined)?.response?._data ??
		(cause as { data?: unknown } | undefined)?.data;
	const message = (data as { error?: { message?: string } } | undefined)?.error?.message;
	// Form-level 401s (wrong current password or wrong second-factor code for
	// passkey step-up) are not dead sessions.
	if (
		typeof message === "string" &&
		/(?:password|authentication code|one-time|recovery code|passkey verification)/i.test(message)
	) {
		return false;
	}
	return true;
}

export function useReaderAuth() {
	// Re-read the store so a reused module instance picks up the persisted
	// token/profile. During initial client hydration this is deferred to mount:
	// the server rendered the guest state, so flipping auth before hydration
	// would mismatch every auth-gated node on a signed-in reload.
	whenClientReady(() => {
		if (!getSafeStorage()) return;
		isAuthenticated.value = !!readStoredValue(READER_TOKEN_KEY);
		reader.value = loadProfile();
	});

	/** Store the auth session from a /api/reader/{login,register} response. */
	const setSession = (session: ReaderLoginResponse): void => {
		// A complete session (token + reader) is the whole contract; a 2FA
		// challenge response never reaches here — login() short-
		// circuits on two_factor_required before it is passed.
		if (!session.access_token || !session.reader) return;
		const previousId = reader.value?.id ?? loadProfile()?.id;
		if (previousId !== undefined && previousId !== session.reader.id) {
			clearReaderLocalState();
		}
		writeStoredValue(READER_TOKEN_KEY, session.access_token);
		reader.value = session.reader;
		saveProfile(session.reader);
		isAuthenticated.value = true;
	};

	/**
	 * Turn a failed reader-auth query into a thrown Error that preserves BOTH
	 * the human message AND the HTTP status. apiErrorMessage picks the backend's
	 * envelope text (or a safe fallback), and the status rides along (a 401 is a
	 * business-level rejection — wrong email/password or a bad authenticator
	 * code, both deliberately one indistinguishable 401 — that the login page
	 * must map to a localized line, NOT a generic network failure). Mirror of
	 * the resetPassword pattern below; before this, login/login2FA/register
	 * dropped the status so every failure read as "network".
	 */
	function toAuthError(err: unknown, fallback: string): Error & { statusCode?: number } {
		const status =
			(err as { statusCode?: number } | undefined)?.statusCode ??
			(err as { status?: number } | undefined)?.status;
		const thrown = new Error(apiErrorMessage(err, fallback)) as Error & { statusCode?: number };
		if (status !== undefined) thrown.statusCode = status;
		return thrown;
	}

	const login = async (email: string, password: string): Promise<ReaderLoginResponse> => {
		const { readerLogin } = await import("~~/api/reader/auth");
		const { data, error } = await readerLogin({ email, password });
		if (error.value) {
			throw toAuthError(error.value, "Login failed");
		}
		// 2FA readers: the first step only proves the
		// password, so no session is stored here — the caller sees
		// two_factor_required and drives the second step via login2FA().
		if (data.value?.two_factor_required) {
			return data.value;
		}
		if (!data.value?.access_token) {
			throw new Error("Login failed");
		}
		setSession(data.value);
		return data.value;
	};

	/** Complete a 2FA login: exchange the challenge token + authenticator code
	 * for the real session. Caller must hold an mfa_token
	 *  from a prior `login()` that reported `two_factor_required`. */
	const login2FA = async (mfaToken: string, code: string): Promise<ReaderLoginResponse> => {
		const { readerLogin2FA } = await import("~~/api/reader/auth");
		const { data, error } = await readerLogin2FA({ mfa_token: mfaToken, code });
		if (error.value || !data.value?.access_token) {
			throw toAuthError(error.value, "Login failed");
		}
		setSession(data.value);
		return data.value;
	};

	/** Sign in with a discoverable passkey (no email or password) and store the session. */
	const loginWithPasskey = async (
		requestOptions: { mediation?: CredentialMediationRequirement; signal?: AbortSignal } = {},
	): Promise<ReaderLoginResponse> => {
		const { beginReaderPasskeyLogin, verifyReaderPasskeyLogin } =
			await import("~~/api/reader/passkeys");
		const { getPasskeyAssertion } = await import("~~/composables/usePasskeys");
		try {
			const { challenge_id, options } = await beginReaderPasskeyLogin();
			const credential =
				requestOptions.mediation || requestOptions.signal
					? await getPasskeyAssertion(options, requestOptions)
					: await getPasskeyAssertion(options);
			const session = await verifyReaderPasskeyLogin(challenge_id, credential);
			if (!session.access_token) {
				throw new Error("Login failed");
			}
			setSession(session);
			return session;
		} catch (err) {
			// Preserve browser cancellations / unsupported errors so the login
			// page can show the localized "cancelled" line instead of a generic
			// network failure.
			if (
				err instanceof Error &&
				(err.name === "NotAllowedError" ||
					err.name === "AbortError" ||
					err.message === "PASSKEY_CANCELLED" ||
					err.message === "PASSKEYS_UNSUPPORTED")
			) {
				throw err;
			}
			throw toAuthError(err, "Login failed");
		}
	};

	/** Complete a 2FA login with a passkey assertion instead of a TOTP code. */
	const login2FAPasskey = async (mfaToken: string): Promise<ReaderLoginResponse> => {
		const { beginReaderPasskeyLogin2FA, verifyReaderPasskeyLogin2FA } =
			await import("~~/api/reader/passkeys");
		const { getPasskeyAssertion } = await import("~~/composables/usePasskeys");
		try {
			const { challenge_id, options } = await beginReaderPasskeyLogin2FA(mfaToken);
			const credential = await getPasskeyAssertion(options);
			const data = await verifyReaderPasskeyLogin2FA(mfaToken, challenge_id, credential);
			if (!data.access_token) {
				throw new Error("Login failed");
			}
			setSession(data);
			return data;
		} catch (err) {
			// Preserve browser cancellations / unsupported errors so the login
			// page can show the localized "cancelled" line instead of a generic
			// network failure.
			if (
				err instanceof Error &&
				(err.name === "NotAllowedError" ||
					err.name === "AbortError" ||
					err.message === "PASSKEY_CANCELLED" ||
					err.message === "PASSKEYS_UNSUPPORTED")
			) {
				throw err;
			}
			throw toAuthError(err, "Login failed");
		}
	};

	const register = async (
		email: string,
		password: string,
		displayName?: string,
	): Promise<ReaderLoginResponse> => {
		const { readerRegister } = await import("~~/api/reader/auth");
		const { data, error } = await readerRegister({ email, password, display_name: displayName });
		if (error.value || !data.value?.access_token) {
			throw toAuthError(error.value, "Registration failed");
		}
		setSession(data.value);
		return data.value;
	};

	const logout = (): void => {
		clearReaderLocalState();
		removeStoredValue(READER_TOKEN_KEY);
		reader.value = null;
		saveProfile(null);
		isAuthenticated.value = false;
	};

	/**
	 * Redeem a password-reset token. The backend bumps token_version on reset,
	 * so a returned token supersedes any previously stored one. A 2FA-enabled
	 * reader intentionally gets no access token: they must sign in with the new
	 * password and complete the TOTP step.
	 */
	const resetPassword = async (
		token: string,
		newPassword: string,
	): Promise<ReaderPasswordChangeResponse> => {
		const { confirmPasswordReset } = await import("~~/api/reader/auth");
		const { data, error } = await confirmPasswordReset({ token, new_password: newPassword });
		if (error.value || !data.value?.reader) {
			// Status preserved (a 400 = used/expired reset token, i.e. a
			// business-level rejection, NOT a network failure) so the reset page
			// can tell "invalid link" from "network".
			throw toAuthError(error.value, "Password reset failed");
		}
		if (data.value.access_token) {
			updateToken(data.value);
		} else {
			// The reset revoked every old session; do not retain a stale token
			// or the previous account's bookmarks/likes/history for the next
			// reader that signs in on this browser.
			clearReaderLocalState();
			removeStoredValue(READER_TOKEN_KEY);
			saveProfile(null);
			reader.value = null;
			isAuthenticated.value = false;
		}
		return data.value;
	};

	/**
	 * Redeem an emailed email-change token and adopt the fresh session
	 *. The backend swaps the email and bumps token_version,
	 * so the returned token supersedes the stored one — updateToken (like
	 * password reset / change) is the right persistence path. Business-level
	 * rejection statuses (400 = used/expired/invalid link, 409 = target taken
	 * while pending) ride the thrown error so the page can distinguish an
	 * invalid link from a network failure.
	 */
	const confirmEmailChange = async (token: string): Promise<ReaderLoginResponse> => {
		const { completeEmailChange } = await import("~~/api/reader/auth");
		// command() rethrows the FetchError (statusCode/status preserved).
		const session = await completeEmailChange(token);
		if (session.access_token) {
			updateToken(session);
		} else {
			// A reader with TOTP/passkeys must sign in again with the new email
			// and second factor; drop every stale local session and reader-local
			// data (the backend already bumped token_version).
			clearReaderLocalState();
			removeStoredValue(READER_TOKEN_KEY);
			saveProfile(null);
			reader.value = null;
			isAuthenticated.value = false;
		}
		return session;
	};

	/**
	 * Persist a (possibly rotated) session without clearing the rest — used
	 * after a password change returns a fresh token whose version supersedes
	 * the stored one. Login/register use setSession.
	 */
	const updateToken = (session: Pick<ReaderLoginResponse, "access_token" | "reader">): void => {
		// Same completeness guard as setSession — a fresh rotated token is the
		// only path here (password change / email confirm), which always has one.
		if (!session.access_token || !session.reader) return;
		// A reset/email-change link can be redeemed in a browser signed in as a
		// different reader (shared device). Drop the previous account's local
		// bookmarks/likes/history/push binding before adopting the new session,
		// matching setSession's cross-account guard.
		const previousId = reader.value?.id ?? loadProfile()?.id;
		if (previousId !== undefined && previousId !== session.reader.id) {
			clearReaderLocalState();
		}
		writeStoredValue(READER_TOKEN_KEY, session.access_token);
		reader.value = session.reader;
		saveProfile(session.reader);
		isAuthenticated.value = true;
	};

	/** Refresh the in-memory profile after a display_name edit (no token change). */
	const setProfile = (profile: ReaderProfile): void => {
		reader.value = profile;
		saveProfile(profile);
	};

	return {
		isAuthenticated,
		reader,
		login,
		login2FA,
		login2FAPasskey,
		loginWithPasskey,
		register,
		resetPassword,
		confirmEmailChange,
		logout,
		updateToken,
		setProfile,
		isStaleSession,
	};
}
