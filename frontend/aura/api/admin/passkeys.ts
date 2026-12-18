import { adminAuthHeaders } from "../auth";
import { command } from "../transport";

export type AdminPasskey = {
	id: number;
	name: string;
	created_at: string;
	last_used_at: string | null;
	transports: string[];
};

export type PasskeyOptionsResponse = {
	challenge_id: string;
	options: Record<string, unknown>;
};

export type PasskeyLoginResult = {
	access_token: string;
	token_type: string;
};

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

export function beginAdminPasskeyRegistration(): Promise<PasskeyOptionsResponse> {
	return command<PasskeyOptionsResponse>("/api/admin/passkeys/register/options", {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

export function verifyAdminPasskeyRegistration(
	challengeId: string,
	name: string,
	credential: Record<string, unknown>,
): Promise<AdminPasskey> {
	return command<AdminPasskey>("/api/admin/passkeys/register/verify", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { challenge_id: challengeId, name, credential },
	});
}

export function getAdminPasskeys(): Promise<AdminPasskey[]> {
	return command<AdminPasskey[]>("/api/admin/passkeys", {
		method: "GET",
		headers: adminAuthHeaders(),
	});
}

export function deleteAdminPasskey(id: number): Promise<void> {
	return command<void>(`/api/admin/passkeys/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}
