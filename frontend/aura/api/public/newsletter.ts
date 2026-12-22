import { type MaybeRefOrGetter, toValue } from "vue";

import type { Schema } from "../generated";
import { command, query } from "../transport";

/**
 * Guest email newsletter.
 *
 * An anonymous visitor subscribes with an email address; the backend replies
 * with one generic message regardless of whether the address is new, already
 * subscribed, or previously unsubscribed (no email-existence oracle), and
 * emails a double opt-in confirmation link. The address receives no new-post
 * email until `confirmNewsletter` fires with the emailed token. All helpers
 * are imperative commands for onMounted / submit handlers — never
 * setup `useFetch` (see transport.ts notes).
 */

export type NewsletterSubscribeResult = Schema<"NewsletterSubscribeResponse">;

export type NewsletterDigestResult = Schema<"NewsletterDigestResponse">;

export type NewsletterConfirmResult = Schema<"NewsletterConfirmResponse">;

export type NewsletterUnsubscribeResult = Schema<"NewsletterUnsubscribeResponse">;

export type NewsletterArchiveResponse = Schema<"NewsletterArchiveResponse">;

export type NewsletterArchiveIssue = Schema<"NewsletterArchiveIssue">;

/** Public weekly newsletter archive, paged by Monday-Sunday issue. */
export function useNewsletterArchive(
	page: MaybeRefOrGetter<number> = 1,
	language?: MaybeRefOrGetter<string | undefined>,
) {
	const path = () => {
		const params = new URLSearchParams({
			page: String(toValue(page)),
			limit: "10",
		});
		const lang = toValue(language);
		if (lang) params.set("language", lang);
		return `/api/newsletter/archive?${params.toString()}`;
	};
	return query<NewsletterArchiveResponse>(path);
}

/** POST /api/newsletter/subscribe — record the address and (best effort) mail
 *  its double opt-in link. 202 regardless of prior state (no oracle).
 * `digestWeekly` (false default) opts the address into the
 *  weekly digest instead of per-post mail once confirmed. */
export function subscribeNewsletter(
	email: string,
	digestWeekly = false,
): Promise<NewsletterSubscribeResult> {
	return command<NewsletterSubscribeResult>("/api/newsletter/subscribe", {
		method: "POST",
		body: { email, digest_weekly: digestWeekly },
	});
}

/** POST /api/newsletter/digest — flip one address's cadence between per-post
 * mail and the weekly digest via its emailed token.
 *  200 idempotent; 404 for an unknown token (indistinguishable from a spam
 *  guess, mirroring confirm/unsubscribe). */
export function setNewsletterDigest(
	token: string,
	enabled: boolean,
): Promise<NewsletterDigestResult> {
	return command<NewsletterDigestResult>("/api/newsletter/digest", {
		method: "POST",
		body: { token, enabled },
	});
}

/** POST /api/newsletter/confirm — activate an address via its emailed token.
 *  200 idempotent; 404 for an unknown token (indistinguishable from a spam
 *  guess, mirroring reply-notify unsubscribe). `digest_weekly` reflects the
 * address's real cadence so the confirm page can show it. */
export function confirmNewsletter(token: string): Promise<NewsletterConfirmResult> {
	return command<NewsletterConfirmResult>("/api/newsletter/confirm", {
		method: "POST",
		body: { token },
	});
}

/** POST /api/newsletter/unsubscribe — flip an address's consent off via its
 *  emailed token. 200 idempotent; 404 for an unknown token. */
export function unsubscribeNewsletter(token: string): Promise<NewsletterUnsubscribeResult> {
	return command<NewsletterUnsubscribeResult>("/api/newsletter/unsubscribe", {
		method: "POST",
		body: { token },
	});
}
