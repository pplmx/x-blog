import { readerAuthHeaders } from "../auth";
import { command } from "../transport";
import type { Schema } from "../generated";

export type ReaderNotification = Schema<"NotificationItem">;

export type ReaderNotificationListResponse = Schema<"NotificationListResponse">;

export type ReaderNotificationKind =
	| "new_post"
	| "series_new_part"
	| "reply"
	| "thread_comment"
	| "mention"
	| "reader_comment";

/** The signed-in reader's durable notification inbox, newest first. */
export function getReaderNotifications(
	page = 1,
	limit = 50,
	unreadOnly = false,
	kind: ReaderNotificationKind | null = null,
): Promise<ReaderNotificationListResponse> {
	return command<ReaderNotificationListResponse>("/api/reader/me/notifications", {
		query: {
			page,
			limit,
			unread: unreadOnly ? "true" : undefined,
			kind: kind ?? undefined,
		},
		headers: readerAuthHeaders(),
	});
}

/** Delete every read notification for the signed-in reader. */
export function clearReadReaderNotifications(): Promise<Schema<"NotificationClearReadResponse">> {
	return command<Schema<"NotificationClearReadResponse">>("/api/reader/me/notifications/read", {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** Mark one notification read (404 if it isn't the reader's). */
export function markReaderNotificationRead(notificationId: number): Promise<ReaderNotification> {
	return command<ReaderNotification>(`/api/reader/me/notifications/${notificationId}/read`, {
		method: "POST",
		headers: readerAuthHeaders(),
	});
}

/** Mark every unread notification read; returns the count updated. */
export function markAllReaderNotificationsRead(): Promise<Schema<"NotificationReadAllResponse">> {
	return command<Schema<"NotificationReadAllResponse">>("/api/reader/me/notifications/read-all", {
		method: "POST",
		headers: readerAuthHeaders(),
	});
}

/** Delete one inbox row (204; 404 if it isn't the reader's).. */
export function deleteReaderNotification(notificationId: number): Promise<void> {
	return command<void>(`/api/reader/me/notifications/${notificationId}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** A reader's per-kind notification opt-outs. Every true = all kinds on. */
export type ReaderNotificationPrefs = Schema<"NotificationPrefs">;

/** The signed-in reader's per-kind notification preferences (all-on default). */
export function getReaderNotificationPrefs(): Promise<ReaderNotificationPrefs> {
	return command<ReaderNotificationPrefs>("/api/reader/me/notification-preferences", {
		headers: readerAuthHeaders(),
	});
}

/** Toggle one boolean notification kind; returns the reader's full updated prefs. */
export type ReaderNotificationToggleKey = Exclude<keyof ReaderNotificationPrefs, "digest_language">;

export function updateReaderNotificationPref(
	kind: ReaderNotificationToggleKey,
	enabled: boolean,
): Promise<ReaderNotificationPrefs> {
	return command<ReaderNotificationPrefs>("/api/reader/me/notification-preferences", {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { kind, enabled },
	});
}

/** Set/clear the weekly-digest content-language filter (null = all languages). */
export function updateReaderDigestLanguage(
	language: "zh" | "en" | null,
): Promise<ReaderNotificationPrefs> {
	return command<ReaderNotificationPrefs>(
		"/api/reader/me/notification-preferences/digest-language",
		{
			method: "PUT",
			headers: readerAuthHeaders(),
			body: { language },
		},
	);
}

/** One push subscription bound to the reader account (device-management view;
 * encryption keys are never returned). */
export type ReaderPushSubscription = Schema<"ReaderPushSubscriptionItem">;

export type ReaderPushSubscriptionListResponse = Schema<"ReaderPushSubscriptionListResponse">;

/** The reader's push subscriptions (devices registered for notifications). */
export function getMyPushSubscriptions(): Promise<ReaderPushSubscriptionListResponse> {
	return command<ReaderPushSubscriptionListResponse>("/api/reader/me/push-subscriptions", {
		headers: readerAuthHeaders(),
	});
}

/** Revoke one of the reader's push subscriptions (204; 404 for another's). */
export function revokeMyPushSubscription(subscriptionId: number): Promise<void> {
	return command<void>(`/api/reader/me/push-subscriptions/${subscriptionId}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/**
 * Update the new-post notification prefs on one of the reader's devices
 *. `new_post_category_id` null = all new posts.
 */
export function updateMyPushSubscriptionPrefs(
	subscriptionId: number,
	prefs: { want_new_posts: boolean; new_post_category_id: number | null },
): Promise<ReaderPushSubscription> {
	return command<ReaderPushSubscription>(`/api/reader/me/push-subscriptions/${subscriptionId}`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: prefs,
	});
}
