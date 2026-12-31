import { readerAuthHeaders, readerJsonHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";
import type { ReaderLoginResponse } from "./auth";

export type ReaderPasskey = Schema<"ReaderPasskeyCredentialView">;

export type ReaderPasskeyChallenge = Schema<"ReaderPasskeyChallengeResponse">;

export function getReaderPasskeys(): Promise<ReaderPasskey[]> {
	return command<ReaderPasskey[]>("/api/reader/me/passkeys", {
		method: "GET",
		headers: readerAuthHeaders(),
	});
}

export function beginReaderPasskeyRegistration(
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<ReaderPasskeyChallenge> {
	const body: { current_password: string; code?: string; step_up_token?: string } = {
		current_password: currentPassword,
	};
	if (code) body.code = code;
	if (stepUpToken) body.step_up_token = stepUpToken;
	return command<ReaderPasskeyChallenge>("/api/reader/me/passkeys/register/options", {
		method: "POST",
		headers: readerJsonHeaders(),
		body,
	});
}

export function verifyReaderPasskeyRegistration(
	challengeId: string,
	name: string,
	credential: Record<string, unknown>,
): Promise<ReaderPasskey> {
	return command<ReaderPasskey>("/api/reader/me/passkeys/register/verify", {
		method: "POST",
		headers: readerJsonHeaders(),
		body: { challenge_id: challengeId, name, credential },
	});
}

export function deleteReaderPasskey(
	id: number,
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<void> {
	const body: { current_password: string; code?: string; step_up_token?: string } = {
		current_password: currentPassword,
	};
	if (code) body.code = code;
	if (stepUpToken) body.step_up_token = stepUpToken;
	return command<void>(`/api/reader/me/passkeys/${id}`, {
		method: "DELETE",
		headers: readerJsonHeaders(),
		body,
	});
}

export function beginReaderPasskeyStepUp(): Promise<ReaderPasskeyChallenge> {
	return command<ReaderPasskeyChallenge>("/api/reader/me/passkeys/step-up/options", {
		method: "POST",
		headers: readerJsonHeaders(),
	});
}

export type ReaderPasskeyStepUpResponse = Schema<"ReaderPasskeyStepUpResponse">;

export function verifyReaderPasskeyStepUp(
	challengeId: string,
	credential: Record<string, unknown>,
): Promise<ReaderPasskeyStepUpResponse> {
	return command<ReaderPasskeyStepUpResponse>("/api/reader/me/passkeys/step-up/verify", {
		method: "POST",
		headers: readerJsonHeaders(),
		body: { challenge_id: challengeId, credential },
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
