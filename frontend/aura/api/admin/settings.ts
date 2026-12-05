import { adminAuthHeaders } from "../auth";
import { command, query } from "../transport";
import type { Schema } from "../generated";

/** A runtime site setting. `value` is a canonical string
 *  ("true"/"false" for boolean settings). */
export type SiteSetting = Schema<"SettingRead">;

/** Read a runtime site setting (reactive; meant for setup reads). */
export function useSiteSetting(key: string) {
	return query<SiteSetting>(`/api/admin/settings/${key}`, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/**
 * Read a runtime site setting imperatively. The settings page reloads from a
 * client-only admin shell where `await useFetch` resolves before the data ref
 * arrives; awaiting the real response is deterministic (cf.).
 */
export function getSiteSetting(key: string): Promise<SiteSetting> {
	return command<SiteSetting>(`/api/admin/settings/${key}`, {
		headers: adminAuthHeaders(),
	});
}

/** Persist a runtime site setting. */
export function updateSiteSetting(key: string, value: string): Promise<SiteSetting> {
	return command<SiteSetting>(`/api/admin/settings/${key}`, {
		method: "PUT",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { value },
	});
}
