import type { PushStatus } from "~~/composables/usePushSubscription";

/** Lucide icon name for a push subscription state. */
export function pushStatusIcon(status: PushStatus): string {
	switch (status) {
		case "subscribed":
			return "lucide:bell-ring";
		case "denied":
			return "lucide:bell-off";
		case "subscribing":
		case "unsubscribing":
			return "lucide:loader-2";
		default:
			return "lucide:bell";
	}
}
