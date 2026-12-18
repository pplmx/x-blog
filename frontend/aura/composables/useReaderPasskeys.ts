import {
	beginReaderPasskeyRegistration,
	type ReaderPasskey,
	verifyReaderPasskeyRegistration,
} from "~~/api/reader/passkeys";
import { createPasskeyCredential, passkeysSupported } from "~~/composables/usePasskeys";

/** Register a reader passkey after proving the current password. */
export async function registerReaderPasskey(
	name: string,
	currentPassword: string,
): Promise<ReaderPasskey> {
	if (!passkeysSupported()) throw new Error("PASSKEYS_UNSUPPORTED");
	const { challenge_id, options } = await beginReaderPasskeyRegistration(currentPassword);
	const credential = await createPasskeyCredential(options);
	return verifyReaderPasskeyRegistration(challenge_id, name, credential);
}
