import { readerAuthHeaders } from "../auth";
import { command } from "../transport";
import type { ReaderLoginResponse } from "./auth";

export type ReaderPasskey = {
	id: number;
	name: string;
	created_at: string;
	last_used_at: string | null;
	transports: string[];
};

export type ReaderPasskeyChallenge = {
	challenge_id: string;
	options: Record<string, unknown>;
};

export function getReaderPasskeys(): Promise<ReaderPasskey[]> {
	return command<ReaderPasskey[]>("/api/reader/me/passkeys", {
		method: "GET",
		headers: readerAuthHeaders(),
	});
}

export function beginReaderPasskeyRegistration(
	currentPassword: string,
): Promise<ReaderPasskeyChallenge> {
	return command<ReaderPasskeyChallenge>("/api/reader/me/passkeys/register/options", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { current_password: currentPassword },
	});
}

export function verifyReaderPasskeyRegistration(
	challengeId: string,
	name: string,
	credential: Record<string, unknown>,
): Promise<ReaderPasskey> {
	return command<ReaderPasskey>("/api/reader/me/passkeys/register/verify", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { challenge_id: challengeId, name, credential },
	});
}

export function deleteReaderPasskey(id: number, currentPassword: string): Promise<void> {
	return command<void>(`/api/reader/me/passkeys/${id}`, {
		method: "DELETE",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { current_password: currentPassword },
	});
}

export function beginReaderPasskeyLogin(): Promise<ReaderPasskeyChallenge> {
	return command<ReaderPasskeyChallenge>("/api/reader/login/passkey/options", {
		method: "POST",
	});
}

export function verifyReaderPasskeyLogin(
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<ReaderLoginResponse> {
	return command<ReaderLoginResponse>("/api/reader/login/passkey/verify", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { challenge_id: challengeId, credential },
	});
}

export function beginReaderPasskeyLogin2FA(mfaToken: string): Promise<ReaderPasskeyChallenge> {
	return command<ReaderPasskeyChallenge>("/api/reader/login/2fa/passkey/options", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { mfa_token: mfaToken },
	});
}

export function verifyReaderPasskeyLogin2FA(
	mfaToken: string,
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<ReaderLoginResponse> {
	return command<ReaderLoginResponse>("/api/reader/login/2fa/passkey/verify", {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { mfa_token: mfaToken, challenge_id: challengeId, credential },
	});
}
