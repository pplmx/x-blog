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
