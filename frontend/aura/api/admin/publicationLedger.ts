import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

export type PublicationLedgerEntryEnvelope = Schema<"PublicationLedgerEntryEnvelope">;

export type PublicationLedgerResponse = Schema<"PublicationLedgerResponse">;

export type PublicationLedgerBackfillResponse = Schema<"PublicationLedgerBackfillResponse">;

export type PublicationLedgerVerificationResponse = Schema<"PublicationLedgerVerificationResponse">;

export type PublicationManifestCoverageResponse = Schema<"PublicationManifestCoverageResponse">;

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

/** Verify the local signed ledger chain server-side. */
export function verifyPublicationLedger(): Promise<PublicationLedgerVerificationResponse> {
	return command<PublicationLedgerVerificationResponse>(
		"/api/publication-manifests/ledger/verify",
		{
			headers: adminAuthHeaders(),
		},
	);
}

/** Summarize whether published posts match their latest signed manifest. */
export function getPublicationManifestCoverage(): Promise<PublicationManifestCoverageResponse> {
	return command<PublicationManifestCoverageResponse>("/api/admin/publication-manifests/coverage", {
		headers: adminAuthHeaders(),
	});
}
