import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

export type PublicationLedgerEntryEnvelope = Schema<"PublicationLedgerEntryEnvelope">;

export type PublicationLedgerResponse = Schema<"PublicationLedgerResponse">;

export type PublicationLedgerBackfillResponse = Schema<"PublicationLedgerBackfillResponse">;

/** Local signed publication ledger entries (oldest first). */
export function getPublicationLedger(): Promise<PublicationLedgerResponse> {
	return command<PublicationLedgerResponse>("/api/publication-manifests/ledger", {
		headers: adminAuthHeaders(),
	});
}

/** Backfill existing manifests into an empty local ledger. */
export function backfillPublicationLedger(): Promise<PublicationLedgerBackfillResponse> {
	return command<PublicationLedgerBackfillResponse>(
		"/api/admin/publication-manifests/ledger/backfill",
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}
