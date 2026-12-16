import { adminAuthHeaders } from "../auth";
import { command, query } from "../transport";
import type { Schema } from "../generated";

export type AdminLoginResult = {
	access_token?: string | null;
	token_type?: string | null;
	two_factor_required?: boolean;
	mfa_token?: string | null;
};

/**
 * Admin login — POST /api/admin/login (OAuth2-style form body).
 *
 * Kept on the reactive query seam (useFetch) because the login page reads the
 * `{ data, error }` refs to distinguish invalid credentials from network
 * failures; converting to a Promise is a separate behavior change.
 */
export function adminLogin(username: string, password: string) {
	const formData = new URLSearchParams();
	formData.set("username", username);
	formData.set("password", password);

	return query<AdminLoginResult>("/api/admin/login", {
		method: "POST",
		headers: { "Content-Type": "application/x-www-form-urlencoded" },
		body: formData,
	});
}

export function adminLogin2FA(mfaToken: string, code: string): Promise<AdminLoginResult> {
	return command<AdminLoginResult>("/api/admin/login/2fa", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { mfa_token: mfaToken, code },
	});
}

export function setupAdmin2FA(): Promise<{ secret: string; otpauth_uri: string }> {
	return command<{ secret: string; otpauth_uri: string }>("/api/admin/me/2fa/setup", {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Change the signed-in admin's password (current password required). */
export function changeAdminPassword(currentPassword: string, newPassword: string): Promise<void> {
	return command<void>("/api/admin/password", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { current_password: currentPassword, new_password: newPassword },
	});
}

export type AdminTwoFactorEnableResponse = Schema<"AdminTwoFactorEnableResponse">;

export function enableAdmin2FA(
	currentPassword: string,
	code: string,
): Promise<AdminTwoFactorEnableResponse> {
	return command<AdminTwoFactorEnableResponse>("/api/admin/me/2fa/enable", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { current_password: currentPassword, code },
	});
}

export function regenerateAdminRecoveryCodes(
	currentPassword: string,
	code: string,
): Promise<{ recovery_codes: string[] }> {
	return command<{ recovery_codes: string[] }>("/api/admin/me/2fa/recovery-codes", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { current_password: currentPassword, code },
	});
}

export function disableAdmin2FA(
	currentPassword: string,
	code: string,
): Promise<Schema<"UserResponse">> {
	return command<Schema<"UserResponse">>("/api/admin/me/2fa/disable", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { current_password: currentPassword, code },
	});
}
