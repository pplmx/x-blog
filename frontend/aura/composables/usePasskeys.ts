import {
	type AdminPasskey,
	beginAdminPasskeyLogin,
	beginAdminPasskeyLogin2FA,
	beginAdminPasskeyRegistration,
	beginAdminPasskeyStepUp,
	type PasskeyLoginResult,
	verifyAdminPasskeyLogin,
	verifyAdminPasskeyLogin2FA,
	verifyAdminPasskeyRegistration,
	verifyAdminPasskeyStepUp,
} from "~~/api/admin/passkeys";
import { base64urlToBytes, bytesToBase64url } from "~~/utils/base64url";

interface RawDescriptor {
	id: string;
	type?: PublicKeyCredentialType;
	transports?: AuthenticatorTransport[];
}

interface RawCreationOptions {
	challenge: string;
	rp: { id: string; name: string };
	user: { id: string; name: string; displayName?: string };
	pubKeyCredParams: PublicKeyCredentialParameters[];
	timeout?: number;
	excludeCredentials?: RawDescriptor[];
	authenticatorSelection?: AuthenticatorSelectionCriteria;
	attestation?: AttestationConveyancePreference;
	extensions?: AuthenticationExtensionsClientInputs;
}

interface RawRequestOptions {
	challenge: string;
	timeout?: number;
	rpId?: string;
	allowCredentials?: RawDescriptor[];
	userVerification?: UserVerificationRequirement;
	extensions?: AuthenticationExtensionsClientInputs;
}

export function buildCreationOptions(
	raw: Record<string, unknown>,
): PublicKeyCredentialCreationOptions {
	const source = raw as unknown as RawCreationOptions;
	return {
		...raw,
		challenge: base64urlToBytes(source.challenge),
		user: { ...source.user, id: base64urlToBytes(source.user.id) },
		excludeCredentials: (source.excludeCredentials ?? []).map((descriptor) => ({
			...descriptor,
			id: base64urlToBytes(descriptor.id),
		})),
	} as unknown as PublicKeyCredentialCreationOptions;
}

export function buildRequestOptions(
	raw: Record<string, unknown>,
): PublicKeyCredentialRequestOptions {
	const source = raw as unknown as RawRequestOptions;
	return {
		...raw,
		challenge: base64urlToBytes(source.challenge),
		allowCredentials: (source.allowCredentials ?? []).map((descriptor) => ({
			...descriptor,
			id: base64urlToBytes(descriptor.id),
		})),
	} as unknown as PublicKeyCredentialRequestOptions;
}

export function serializeAttestationCredential(
	credential: PublicKeyCredential,
): Record<string, unknown> {
	const response = credential.response as AuthenticatorAttestationResponse;
	const transports = typeof response.getTransports === "function" ? response.getTransports() : [];
	return {
		id: credential.id,
		rawId: bytesToBase64url(credential.rawId),
		type: credential.type,
		response: {
			clientDataJSON: bytesToBase64url(response.clientDataJSON),
			attestationObject: bytesToBase64url(response.attestationObject),
			transports,
		},
		authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
		clientExtensionResults: credential.getClientExtensionResults?.() ?? {},
	};
}

export function serializeAssertionCredential(
	credential: PublicKeyCredential,
): Record<string, unknown> {
	const response = credential.response as AuthenticatorAssertionResponse;
	const serializedResponse: Record<string, unknown> = {
		authenticatorData: bytesToBase64url(response.authenticatorData),
		clientDataJSON: bytesToBase64url(response.clientDataJSON),
		signature: bytesToBase64url(response.signature),
	};
	if (response.userHandle) serializedResponse.userHandle = bytesToBase64url(response.userHandle);
	return {
		id: credential.id,
		rawId: bytesToBase64url(credential.rawId),
		type: credential.type,
		response: serializedResponse,
		authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
		clientExtensionResults: credential.getClientExtensionResults?.() ?? {},
	};
}

export function passkeysSupported(): boolean {
	return (
		typeof window !== "undefined" &&
		typeof window.PublicKeyCredential !== "undefined" &&
		typeof navigator !== "undefined" &&
		typeof navigator.credentials !== "undefined" &&
		typeof navigator.credentials.create === "function" &&
		typeof navigator.credentials.get === "function"
	);
}

interface ConditionalCapablePublicKeyCredential {
	isConditionalMediationAvailable?: () => Promise<boolean>;
}

/** Feature-detect WebAuthn conditional mediation (passkey autofill) safely. */
export async function isConditionalPasskeySupported(): Promise<boolean> {
	if (!passkeysSupported()) return false;
	const ctor = window.PublicKeyCredential as unknown as ConditionalCapablePublicKeyCredential;
	if (typeof ctor.isConditionalMediationAvailable !== "function") return false;
	try {
		return await ctor.isConditionalMediationAvailable();
	} catch {
		return false;
	}
}

export function isPasskeyCancellation(error: unknown): boolean {
	if (!(error instanceof Error)) return false;
	return (
		error.name === "NotAllowedError" ||
		error.name === "AbortError" ||
		error.message === "PASSKEY_CANCELLED"
	);
}

export async function createPasskeyCredential(
	options: Record<string, unknown>,
): Promise<Record<string, unknown>> {
	const credential = await navigator.credentials.create({
		publicKey: buildCreationOptions(options),
	});
	if (!credential) throw new Error("PASSKEY_CANCELLED");
	return serializeAttestationCredential(credential as PublicKeyCredential);
}

export interface PasskeyAssertionRequestOptions {
	mediation?: CredentialMediationRequirement;
	signal?: AbortSignal;
}

export async function getPasskeyAssertion(
	options: Record<string, unknown>,
	requestOptions: PasskeyAssertionRequestOptions = {},
): Promise<Record<string, unknown>> {
	const credentialRequest: CredentialRequestOptions & { signal?: AbortSignal } = {
		publicKey: buildRequestOptions(options),
	};
	if (requestOptions.mediation) credentialRequest.mediation = requestOptions.mediation;
	if (requestOptions.signal) credentialRequest.signal = requestOptions.signal;
	const assertion = await navigator.credentials.get(credentialRequest);
	if (!assertion) throw new Error("PASSKEY_CANCELLED");
	return serializeAssertionCredential(assertion as PublicKeyCredential);
}

export async function stepUpAdminPasskey(): Promise<string> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = await beginAdminPasskeyStepUp();
	const assertion = await getPasskeyAssertion(options);
	const { step_up_token } = await verifyAdminPasskeyStepUp(challenge_id, assertion);
	return step_up_token;
}

export async function registerAdminPasskey(
	name: string,
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<AdminPasskey> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = stepUpToken
		? await beginAdminPasskeyRegistration(currentPassword, code, stepUpToken)
		: await beginAdminPasskeyRegistration(currentPassword, code);
	const credential = await createPasskeyCredential(options);
	return verifyAdminPasskeyRegistration(challenge_id, name, credential);
}

export async function loginWithPasskey(
	requestOptions: PasskeyAssertionRequestOptions = {},
): Promise<PasskeyLoginResult> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = await beginAdminPasskeyLogin();
	const assertion =
		requestOptions.mediation || requestOptions.signal
			? await getPasskeyAssertion(options, requestOptions)
			: await getPasskeyAssertion(options);
	return verifyAdminPasskeyLogin(challenge_id, assertion);
}

export async function loginWithPasskey2FA(mfaToken: string): Promise<PasskeyLoginResult> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = await beginAdminPasskeyLogin2FA(mfaToken);
	const assertion = await getPasskeyAssertion(options);
	return verifyAdminPasskeyLogin2FA(mfaToken, challenge_id, assertion);
}
