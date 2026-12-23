/**
 * Shared validation for the /api and /static backend proxies.
 *
 * The captured route path is concatenated into a backend URL, so encoded
 * traversal (`%2e%2e`, `..%2F`, `%252e%252e`, …), backslashes, NULs and
 * escaped schemes/segments must all be rejected before the request is built.
 */

export type ProxyPathPrefix = "/api/" | "/static/";

const MAX_DECODE_PASSES = 4;

function reject(message: string): never {
	throw createError({ statusCode: 400, statusMessage: message, message });
}

/**
 * Validate a captured proxy path and return it unchanged when safe.
 * Rejects any decoding layer that contains traversal, encoded separators,
 * backslashes, NUL/control characters, schemes, query/fragment smuggling, or
 * a path that would normalize outside the required prefix.
 */
export function assertSafeProxyPath(
	path: string,
	prefix: ProxyPathPrefix,
	message: string,
): string {
	if (typeof path !== "string" || path.length === 0) reject(message);

	const layers: string[] = [path];
	let current = path;
	for (let pass = 0; pass < MAX_DECODE_PASSES; pass += 1) {
		if (!/%[0-9a-f]{2}/i.test(current)) break;
		let decoded: string;
		try {
			decoded = decodeURIComponent(current);
		} catch {
			reject(message);
		}
		if (decoded === current) break;
		layers.push(decoded);
		current = decoded;
	}
	// Still percent-encoded after bounded decoding: fail closed rather than
	// hand an unverified multi-encoded path to the backend.
	if (/%[0-9a-f]{2}/i.test(current)) reject(message);

	for (let index = 0; index < layers.length; index += 1) {
		const layer = layers[index] ?? "";
		if (/%(?![0-9a-f]{2})/i.test(layer)) reject(message);
		for (let i = 0; i < layer.length; i += 1) {
			const code = layer.charCodeAt(i);
			if (code <= 0x1f || code === 0x7f) reject(message);
		}
		if (layer.includes("\\")) reject(message);
		if (layer.includes(":")) reject(message);
		if (layer.includes("?") || layer.includes("#")) reject(message);
		if (layer.startsWith("/")) reject(message);
		if (layer.includes("..")) reject(message);
		if (index > 0) {
			// A decoded layer must not introduce extra path separators.
			const previous = layers[index - 1] ?? "";
			const previousSlashes = previous.split("/").length;
			const currentSlashes = layer.split("/").length;
			if (currentSlashes !== previousSlashes) reject(message);
		}
	}

	let normalized: URL;
	try {
		normalized = new URL(`${prefix}${current}`, "http://proxy.invalid");
	} catch {
		reject(message);
	}
	if (normalized.origin !== "http://proxy.invalid" || !normalized.pathname.startsWith(prefix)) {
		reject(message);
	}
	return path;
}
