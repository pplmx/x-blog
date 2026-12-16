import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

/** The portable `x-blog-backup` v1 snapshot. */
export type AdminBackupSnapshot = Schema<"BackupRestoreRequest">;

/** Per-entity created/updated/skipped counts returned by restore. */
export type AdminBackupRestoreCounts = Record<string, number>;

/** Download the whole blog as a portable JSON snapshot (superuser only). */
export function getAdminBackup(): Promise<Record<string, unknown>> {
	return command<Record<string, unknown>>("/api/admin/backup", {
		headers: adminAuthHeaders(),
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
