import { adminAuthHeaders } from "../auth";
import { command } from "../transport";
import type { Schema } from "../generated";

/** Push notification body accepted by POST /api/push/notify. */
export type PushNotifyPayload = Schema<"NotifyRequest">;

/** Broadcast a notification to every push subscriber (superuser only). */
export type PushNotifyResult = Schema<"PushNotifyResponse">;

export function notifyPushSubscribers(payload: PushNotifyPayload): Promise<PushNotifyResult> {
	return command<PushNotifyResult>("/api/push/notify", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: payload,
	});
}
