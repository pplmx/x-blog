import {
	beginReaderPasskeyRegistration,
	type ReaderPasskey,
	verifyReaderPasskeyRegistration,
} from "~~/api/reader/passkeys";
import { createPasskeyCredential, passkeysSupported } from "~~/composables/usePasskeys";

/** Register a reader passkey after proving the current password (+ TOTP code when enabled). */
export async function registerReaderPasskey(
	name: string,
	currentPassword: string,
	code?: string,
): Promise<ReaderPasskey> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = code
		? await beginReaderPasskeyRegistration(currentPassword, code)
		: await beginReaderPasskeyRegistration(currentPassword);
	const credential = await createPasskeyCredential(options);
	return verifyReaderPasskeyRegistration(challenge_id, name, credential);
}
