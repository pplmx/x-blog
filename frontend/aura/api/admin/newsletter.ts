import type { Ref } from "vue";
import { computed, ref } from "vue";

import { adminAuthHeaders } from "../auth";
import { command, query, withQuery } from "../transport";
import type { Schema } from "../generated";

/** One newsletter subscriber as the admin list serializes it. */
export type AdminNewsletterSubscriber = Schema<"AdminSubscriberItem">;

export type AdminNewsletterSubscriberListResponse = Schema<"AdminSubscriberListResponse">;

export type AdminNewsletterStatus = "all" | "confirmed" | "pending";

/**
 * Admin newsletter subscriber list (reactive). `page` and `status` accept
 * refs so pagination/filter changes auto-refetch via useFetch path-watching —
 * the same pattern as useAdminReaders. `q` is a ref too; an empty
 * value is omitted so an unfiltered call stays q-free.
 */
export function useAdminNewsletterSubscribers(
	page: Ref<number> | number = ref(1),
	pageSize = 20,
	status: Ref<AdminNewsletterStatus> = ref<AdminNewsletterStatus>("all"),
	q: Ref<string> = ref(""),
) {
	// Accept a bare number like the readers/media siblings (coerce once) so a
	// non-reactive caller can't silently produce an undefined page param.
	const pageRef = typeof page === "number" ? ref(page) : page;
	const path = computed(() =>
		withQuery("/api/admin/newsletter/subscribers", {
			page: pageRef.value,
			limit: pageSize,
			status: status.value === "all" ? undefined : status.value,
			q: q.value.trim() || undefined,
		}),
	);
	return query<AdminNewsletterSubscriberListResponse>(path, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Remove a newsletter subscriber (row + token) entirely. 204; 404 when gone. */
export function deleteNewsletterSubscriber(id: number): Promise<void> {
	return command<void>(`/api/admin/newsletter/subscribers/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Weekly-digest operator reading surface. */
export type AdminDigestOverview = Schema<"AdminDigestOverviewResponse">;

/** Digest job summary returned by the send-weekly endpoint (send or preview). */
export type AdminDigestSendSummary = Schema<"AdminDigestSendResponse">;

/**
 * GET /api/admin/newsletter/digest/overview — the digest's live state.
 * Reactive via useFetch path-watching (adminAuthHeaders are static), so a
 * recompute of `path` refetches.
 */
export function useAdminDigestOverview() {
	return query<AdminDigestOverview>("/api/admin/newsletter/digest/overview", {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/**
 * POST /api/admin/digests/send-weekly — trigger the digest job.
 * With `dryRun` it builds + reports without sending or stamping anything
 * (pure preview); otherwise it delivers (superuser broadcast).
 */
export function triggerWeeklyDigest(dryRun = false): Promise<AdminDigestSendSummary> {
	return command<AdminDigestSendSummary>(
		`/api/admin/digests/send-weekly${dryRun ? "?dry_run=true" : ""}`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}
