import { adminAuthHeaders } from "../auth";
import type { AuthorBrief } from "../contracts/shared";
import { command, query } from "../transport";
import type { Schema } from "../generated";

export type AdminUser = Schema<"UserResponse">;

export type CreateAdminUserInput = Schema<"UserCreate">;

/** The signed-in admin's profile (id, username, role) — drives role-aware UI. */
export function useCurrentAdmin() {
	return query<AdminUser>("/api/admin/me", {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Imperative role/profile probe for lifecycle-hook loaders. */
export function getCurrentAdmin(): Promise<AdminUser> {
	return command<AdminUser>("/api/admin/me", {
		headers: adminAuthHeaders(),
	});
}

/** All admin accounts (superuser-only on the backend). */
export function useAdminUsers() {
	return query<AdminUser[]>("/api/admin/users", {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Pen-named admins for the post editor's author picker.
 *  Any admin can read this — exposing pen names leaks nothing (they already
 *  appear on public bylines) — which is exactly why editors can assign posts
 *  to another public writer without touching the superuser-only /users. */
export function useAdminAuthors() {
	return query<AuthorBrief[]>("/api/admin/authors", {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Provision a new admin account (superuser only). */
export function createAdminUser(data: CreateAdminUserInput): Promise<AdminUser> {
	return command<AdminUser>("/api/admin/users", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}

/** Disable an admin account (superuser only; 404 for an unknown id). */
export function deleteAdminUser(id: number): Promise<void> {
	return command<void>(`/api/admin/users/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Upload (or replace) a writer's public profile picture (superuser only,
 *) — the face half of the admin/users identity row (pen name + bio
 * + avatar). Same multipart shape as the reader avatar. */
export function uploadAdminUserAvatar(id: number, file: File): Promise<AdminUser> {
	const formData = new FormData();
	formData.append("file", file);
	return command<AdminUser>(`/api/admin/users/${id}/avatar`, {
		method: "POST",
		headers: adminAuthHeaders(),
		body: formData,
	});
}

/** Remove the writer's public profile picture (superuser only). */
export function removeAdminUserAvatar(id: number): Promise<AdminUser> {
	return command<AdminUser>(`/api/admin/users/${id}/avatar`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Edit an admin user's public pen name and "about this writer" bio
 * (superuser only, bio). An explicit
 *  `display_name: null` / `bio: null` clears that field. */
export function updateAdminUser(
	id: number,
	data: { display_name?: string | null; bio?: string | null },
): Promise<AdminUser> {
	return command<AdminUser>(`/api/admin/users/${id}`, {
		method: "PATCH",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}
