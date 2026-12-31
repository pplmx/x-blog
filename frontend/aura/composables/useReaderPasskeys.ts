import {
	beginReaderPasskeyRegistration,
	beginReaderPasskeyStepUp,
	type ReaderPasskey,
	verifyReaderPasskeyRegistration,
	verifyReaderPasskeyStepUp,
} from "~~/api/reader/passkeys";
import {
	createPasskeyCredential,
	getPasskeyAssertion,
	passkeysSupported,
} from "~~/composables/usePasskeys";

/** Prove an existing reader passkey and receive a short-lived step-up token. */
export async function stepUpReaderPasskey(): Promise<string> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = await beginReaderPasskeyStepUp();
	const credential = await getPasskeyAssertion(options);
	const { step_up_token } = await verifyReaderPasskeyStepUp(challenge_id, credential);
	return step_up_token;
}

/** Register a reader passkey after proving the current password (+ TOTP code or passkey step-up when required). */
export async function registerReaderPasskey(
	name: string,
	currentPassword: string,
	code?: string,
	stepUpToken?: string,
): Promise<ReaderPasskey> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = stepUpToken
		? await beginReaderPasskeyRegistration(currentPassword, code, stepUpToken)
		: code
			? await beginReaderPasskeyRegistration(currentPassword, code)
			: await beginReaderPasskeyRegistration(currentPassword);
	const credential = await createPasskeyCredential(options);
	return verifyReaderPasskeyRegistration(challenge_id, name, credential);
}
