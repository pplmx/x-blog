import { readStoredValue } from "~~/utils/safeStorage";

function authHeaders(tokenKey: "reader_token" | "admin_token"): HeadersInit {
	const token = readStoredValue(tokenKey);
	return token ? { Authorization: `Bearer ${token}` } : {};
}

export function readerAuthHeaders(): HeadersInit {
	return authHeaders("reader_token");
}

export function adminAuthHeaders(): HeadersInit {
	return authHeaders("admin_token");
}

/** JSON command headers for authenticated admin endpoints. */
export function adminJsonHeaders(): HeadersInit {
	return { "Content-Type": "application/json", ...adminAuthHeaders() };
}

/** JSON command headers for authenticated reader endpoints. */
export function readerJsonHeaders(): HeadersInit {
	return { "Content-Type": "application/json", ...readerAuthHeaders() };
}
