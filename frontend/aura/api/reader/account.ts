import { readerAuthHeaders } from "../auth";
import { command, query } from "../transport";
import type { ReaderLoginResponse } from "./auth";
import type { Schema } from "../generated";

export type ReaderProfile = Schema<"ReaderProfile">;

/** Current reader profile for setup usage (requires reader token). */
export function useCurrentReader() {
	return query<ReaderProfile>("/api/reader/me", {
		headers: readerAuthHeaders(),
		server: false,
	});
}

/** Upload (or replace) the reader's profile picture. */
export function uploadReaderAvatar(file: File): Promise<ReaderProfile> {
	const formData = new FormData();
	formData.append("file", file);
	return command<ReaderProfile>("/api/reader/me/avatar", {
		method: "POST",
		headers: readerAuthHeaders(),
		body: formData,
	});
}

/** Remove the reader's profile picture. */
export function removeReaderAvatar(): Promise<ReaderProfile> {
	return command<ReaderProfile>("/api/reader/me/avatar", {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** Download the signed-in reader's portable data bundle. */
export function getReaderDataExport(): Promise<Record<string, unknown>> {
	return command<Record<string, unknown>>("/api/reader/me/export", {
		headers: readerAuthHeaders(),
	});
}

/** Update the reader's own profile (display_name, bio, public_likes,
 * public_bookmarks; email immutable — explicit null bio clears it). */
export function updateReaderProfile(body: {
	display_name?: string;
	bio?: string | null;
	/** Opt-in publishing of the public "Liked posts" profile tab. */
	public_likes?: boolean;
	/** Opt-in publishing of the public "Saved posts" profile tab. */
	public_bookmarks?: boolean;
}): Promise<ReaderProfile> {
	return command<ReaderProfile>("/api/reader/me", {
		method: "PATCH",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body,
	});
}

/**
 * TOTP 2FA management. setup returns the base32 secret +
 * otpauth URI (nothing is enabled yet); enable proves possession with one
 * 6-digit code and flips the flag; disable requires the current password AND a
 * valid code. The flag rides the returned ReaderProfile so /account can adopt
 * the fresh state; the secret itself is never returned after setup.
 */
export type TwoFactorSetup = Schema<"TwoFactorSetupResponse">;

export function setupReader2FA(): Promise<TwoFactorSetup> {
	return command<TwoFactorSetup>("/api/reader/me/2fa/setup", {
		method: "POST",
		headers: readerAuthHeaders(),
	});
}

export type ReaderTwoFactorEnableResponse = Schema<"ReaderTwoFactorEnableResponse">;

export function enableReader2FA(
	current_password: string,
	code: string,
): Promise<ReaderTwoFactorEnableResponse> {
	return command<ReaderTwoFactorEnableResponse>("/api/reader/me/2fa/enable", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { current_password, code },
	});
}

export function regenerateReaderRecoveryCodes(
	current_password: string,
	code: string,
): Promise<{ recovery_codes: string[] }> {
	return command<{ recovery_codes: string[] }>("/api/reader/me/2fa/recovery-codes", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { current_password, code },
	});
}

export function disableReader2FA(current_password: string, code: string): Promise<ReaderProfile> {
	return command<ReaderProfile>("/api/reader/me/2fa/disable", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { current_password, code },
	});
}

/** Persist the reader's notification-copy language: the
 * durable inbox titles and emails are generated with this locale once the
 * language switcher calls it for a signed-in reader. */
export function setReaderLocale(locale: "en" | "zh"): Promise<{ locale: "en" | "zh" }> {
	return command<{ locale: "en" | "zh" }>("/api/reader/me/locale", {
		method: "PUT",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { locale },
	});
}

/** Change the reader's password (verifies current). Returns a fresh session
 * whose token supersedes the stored one (token_version bump). */
export function changeReaderPassword(body: {
	current_password: string;
	new_password: string;
}): Promise<ReaderLoginResponse> {
	return command<ReaderLoginResponse>("/api/reader/me/password", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body,
	});
}

/** Permanently delete the reader's own account (204 on success; 401 when the
 * password is wrong). Past comments are anonymized, not deleted. */
export function deleteReaderAccount(password: string): Promise<void> {
	return command<void>("/api/reader/me/account", {
		method: "DELETE",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { password },
	});
}
