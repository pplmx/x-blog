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
): Promise<PasskeyOptionsResponse> {
	const body: { current_password: string; code?: string } = { current_password: currentPassword };
	if (code?.trim()) body.code = code.trim();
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
): Promise<void> {
	const body: { current_password: string; code?: string } = { current_password: currentPassword };
	if (code?.trim()) body.code = code.trim();
	return command<void>(`/api/admin/passkeys/${id}`, {
		method: "DELETE",
		headers: adminJsonHeaders(),
		body,
	});
}
