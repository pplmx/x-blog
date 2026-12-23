import { randomUUID } from "node:crypto";

export const REQUEST_ID_HEADER = "X-Request-ID";
const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{8,64}$/;

/** True for bounded, log-safe correlation IDs that can be echoed end to end. */
export function isValidRequestId(value: string | null | undefined): value is string {
	return typeof value === "string" && REQUEST_ID_PATTERN.test(value);
}

/** Reuse a valid inbound request ID or mint a fresh 8-character one. */
export function resolveRequestId(incoming: string | null | undefined): string {
	const trimmed = (incoming ?? "").trim();
	return isValidRequestId(trimmed) ? trimmed : randomUUID().slice(0, 8);
}

/** Mask preview tokens before logging a proxied API path. */
export function redactProxyPath(path: string): string {
	return path.replace(
		/(^|\/)(preview\/(?:posts|pages)\/)([^/?#]+)/gi,
		(_match, prefix: string, marker: string) => `${prefix}${marker}<redacted>`,
	);
}
