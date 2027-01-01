import { adminAuthHeaders, adminJsonHeaders } from "../auth";
import { command, query } from "../transport";
import type { Schema } from "../generated";

export type AdminLoginResult = Schema<"LoginResponse">;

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

export function setupAdmin2FA(): Promise<Schema<"AdminTwoFactorSetupResponse">> {
	return command<Schema<"AdminTwoFactorSetupResponse">>("/api/admin/me/2fa/setup", {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Change the signed-in admin's password (current password required). */
export function changeAdminPassword(
	currentPassword: string,
	newPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<Schema<"MessageResponse">> {
	const body: {
		current_password: string;
		new_password: string;
		code?: string;
		step_up_token?: string;
	} = { current_password: currentPassword, new_password: newPassword };
	if (code?.trim()) body.code = code.trim();
	if (stepUpToken) body.step_up_token = stepUpToken;
	return command<Schema<"MessageResponse">>("/api/admin/password", {
		method: "POST",
		headers: adminJsonHeaders(),
		body,
	});
}

export type AdminTwoFactorEnableResponse = Schema<"AdminTwoFactorEnableResponse">;

export function enableAdmin2FA(
	currentPassword: string,
	code: string,
): Promise<AdminTwoFactorEnableResponse> {
	return command<AdminTwoFactorEnableResponse>("/api/admin/me/2fa/enable", {
		method: "POST",
		headers: adminJsonHeaders(),
		body: { current_password: currentPassword, code },
	});
}

export function regenerateAdminRecoveryCodes(
	currentPassword: string,
	code: string,
): Promise<Schema<"AdminRecoveryCodesResponse">> {
	return command<Schema<"AdminRecoveryCodesResponse">>("/api/admin/me/2fa/recovery-codes", {
		method: "POST",
		headers: adminJsonHeaders(),
		body: { current_password: currentPassword, code },
	});
}

export function disableAdmin2FA(
	currentPassword: string,
	code: string,
): Promise<Schema<"UserResponse">> {
	return command<Schema<"UserResponse">>("/api/admin/me/2fa/disable", {
		method: "POST",
		headers: adminJsonHeaders(),
		body: { current_password: currentPassword, code },
	});
}
