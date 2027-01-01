import { adminAuthHeaders, adminJsonHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

export type AdminPasskey = Schema<"PasskeyCredentialView">;

export type PasskeyOptionsResponse = Schema<"PasskeyChallengeResponse">;

export type PasskeyLoginResult = Schema<"PasskeyLoginResponse">;

export function beginAdminPasskeyLogin(): Promise<PasskeyOptionsResponse> {
	return command<PasskeyOptionsResponse>("/api/admin/passkeys/login/options", {
		method: "POST",
	});
}

export function verifyAdminPasskeyLogin(
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<PasskeyLoginResult> {
	return command<PasskeyLoginResult>("/api/admin/passkeys/login/verify", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { challenge_id: challengeId, credential },
	});
}

export function beginAdminPasskeyRegistration(
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<PasskeyOptionsResponse> {
	const body: { current_password: string; code?: string; step_up_token?: string } = {
		current_password: currentPassword,
	};
	if (code?.trim()) body.code = code.trim();
	if (stepUpToken) body.step_up_token = stepUpToken;
	return command<PasskeyOptionsResponse>("/api/admin/passkeys/register/options", {
		method: "POST",
		headers: adminJsonHeaders(),
		body,
	});
}

export function verifyAdminPasskeyRegistration(
	challengeId: string,
	name: string,
	credential: Record<string, unknown>,
): Promise<AdminPasskey> {
	return command<AdminPasskey>("/api/admin/passkeys/register/verify", {
		method: "POST",
		headers: adminJsonHeaders(),
		body: { challenge_id: challengeId, name, credential },
	});
}

export function getAdminPasskeys(): Promise<AdminPasskey[]> {
	return command<AdminPasskey[]>("/api/admin/passkeys", {
		method: "GET",
		headers: adminAuthHeaders(),
	});
}

export function deleteAdminPasskey(
	id: number,
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<void> {
	const body: { current_password: string; code?: string; step_up_token?: string } = {
		current_password: currentPassword,
	};
	if (code?.trim()) body.code = code.trim();
	if (stepUpToken) body.step_up_token = stepUpToken;
	return command<void>(`/api/admin/passkeys/${id}`, {
		method: "DELETE",
		headers: adminJsonHeaders(),
		body,
	});
}

export function beginAdminPasskeyLogin2FA(mfaToken: string): Promise<PasskeyOptionsResponse> {
	return command<PasskeyOptionsResponse>("/api/admin/passkeys/login/2fa/options", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { mfa_token: mfaToken },
	});
}

export function verifyAdminPasskeyLogin2FA(
	mfaToken: string,
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<PasskeyLoginResult> {
	return command<PasskeyLoginResult>("/api/admin/passkeys/login/2fa/verify", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { mfa_token: mfaToken, challenge_id: challengeId, credential },
	});
}

export function beginAdminPasskeyStepUp(): Promise<PasskeyOptionsResponse> {
	return command<PasskeyOptionsResponse>("/api/admin/passkeys/step-up/options", {
		method: "POST",
		headers: adminJsonHeaders(),
	});
}

export function verifyAdminPasskeyStepUp(
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<{ step_up_token: string }> {
	return command<{ step_up_token: string }>("/api/admin/passkeys/step-up/verify", {
		method: "POST",
		headers: adminJsonHeaders(),
		body: { challenge_id: challengeId, credential },
	});
}
