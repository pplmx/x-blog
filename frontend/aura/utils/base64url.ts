/**
 * Unpadded base64url codecs shared by WebAuthn and Web Push helpers.
 *
 * Decoding returns `Uint8Array<ArrayBuffer>` so browser APIs whose
 * `BufferSource` arguments reject `ArrayBufferLike` (TS 6 generic typed
 * arrays) accept the result directly.
 */
export function base64urlToBytes(value: string): Uint8Array<ArrayBuffer> {
	const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
	const padded = normalized + "=".repeat((4 - (normalized.length % 4)) % 4);
	const binary = atob(padded);
	const bytes = new Uint8Array(new ArrayBuffer(binary.length));
	for (let index = 0; index < binary.length; index += 1) {
		bytes[index] = binary.charCodeAt(index);
	}
	return bytes;
}

/** Encode raw bytes as unpadded base64url; null encodes as an empty string. */
export function bytesToBase64url(value: ArrayBuffer | ArrayBufferView | null): string {
	const bytes =
		value === null
			? new Uint8Array(0)
			: value instanceof ArrayBuffer
				? new Uint8Array(value)
				: new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
	let binary = "";
	const chunkSize = 0x8000;
	for (let offset = 0; offset < bytes.length; offset += chunkSize) {
		binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
	}
	return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
