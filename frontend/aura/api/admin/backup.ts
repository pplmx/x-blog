import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

/** The portable `x-blog-backup` v2 snapshot (v1 restore is supported). */
export type AdminBackupSnapshot = Schema<"BackupRestoreRequest">;

/** Per-entity created/updated/skipped counts returned by restore. */
export type AdminBackupRestoreCounts = Schema<"BackupRestoreCounts">;

/** Planned restore counts and preservation warnings from preview. */
export type AdminBackupRestorePreview = Schema<"BackupRestorePreviewResponse">;

/** Per-file outcome counts returned by a media archive restore. */
export type AdminMediaArchiveRestoreCounts = Schema<"MediaArchiveRestoreResponse">;

/** Download the whole blog as a portable JSON snapshot (superuser only). */
export function getAdminBackup(): Promise<Record<string, unknown>> {
	return command<Record<string, unknown>>("/api/admin/backup", {
		headers: adminAuthHeaders(),
	});
}

/** Validate a backup snapshot and return planned counts without writing. */
export function previewAdminBackup(
	snapshot: AdminBackupSnapshot,
): Promise<AdminBackupRestorePreview> {
	return command<AdminBackupRestorePreview>("/api/admin/backup/preview", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: snapshot,
	});
}

/** Import a backup snapshot with natural-key upserts (superuser only). */
export function restoreAdminBackup(
	snapshot: AdminBackupSnapshot,
): Promise<AdminBackupRestoreCounts> {
	return command<AdminBackupRestoreCounts>("/api/admin/backup/restore", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: snapshot,
	});
}

/** Download every managed upload (originals + responsive derivatives) as a ZIP archive. */
export function getAdminMediaArchive(): Promise<Blob> {
	return command<Blob>("/api/admin/backup/media", {
		headers: { Accept: "application/zip", ...adminAuthHeaders() },
		responseType: "blob",
	});
}

/** Restore a portable media archive (validated, staged, 409 on conflicts). */
export function restoreAdminMediaArchive(file: File): Promise<AdminMediaArchiveRestoreCounts> {
	const form = new FormData();
	form.append("file", file);
	return command<AdminMediaArchiveRestoreCounts>("/api/admin/backup/media/restore", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: form,
	});
}
