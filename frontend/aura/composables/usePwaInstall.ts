/** Capture the browser's deferred PWA install prompt for an explicit user action. */
import { ref, shallowRef } from "vue";

export interface BeforeInstallPromptEvent extends Event {
	prompt(): Promise<void>;
	userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const deferredPrompt = shallowRef<BeforeInstallPromptEvent | null>(null);
const installed = ref(false);
let initialized = false;

function isStandaloneDisplay(): boolean {
	if (typeof window === "undefined") return false;
	if (window.matchMedia?.("(display-mode: standalone)").matches) return true;
	return (navigator as Navigator & { standalone?: boolean }).standalone === true;
}

/**
 * Register browser install-prompt listeners once at app boot. Browsers without
 * beforeinstallprompt (notably iOS Safari) keep their native install flow and
 * never see the button because no deferred prompt is captured.
 */
export function initPwaInstall(): () => void {
	if (typeof window === "undefined") return () => {};
	installed.value = isStandaloneDisplay();
	if (initialized) {
		return () => {};
	}
	initialized = true;

	const onBeforeInstallPrompt = (event: Event) => {
		event.preventDefault();
		deferredPrompt.value = event as BeforeInstallPromptEvent;
	};
	const onAppInstalled = () => {
		deferredPrompt.value = null;
		installed.value = true;
	};
	const mediaQuery =
		typeof window.matchMedia === "function"
			? window.matchMedia("(display-mode: standalone)")
			: null;
	const onDisplayModeChange = (event: MediaQueryListEvent) => {
		if (event.matches) installed.value = true;
	};

	window.addEventListener("beforeinstallprompt", onBeforeInstallPrompt);
	window.addEventListener("appinstalled", onAppInstalled);
	mediaQuery?.addEventListener?.("change", onDisplayModeChange);
	return () => {
		window.removeEventListener("beforeinstallprompt", onBeforeInstallPrompt);
		window.removeEventListener("appinstalled", onAppInstalled);
		mediaQuery?.removeEventListener?.("change", onDisplayModeChange);
	};
}

export async function promptPwaInstall(): Promise<"accepted" | "dismissed" | "unavailable"> {
	const event = deferredPrompt.value;
	if (!event) return "unavailable";
	try {
		await event.prompt();
		const choice = await event.userChoice;
		if (deferredPrompt.value === event) deferredPrompt.value = null;
		return choice.outcome;
	} catch {
		if (deferredPrompt.value === event) deferredPrompt.value = null;
		return "unavailable";
	}
}

export function usePwaInstall() {
	return {
		canInstall: () => deferredPrompt.value !== null && !installed.value,
		deferredPrompt,
		installed,
		promptInstall: promptPwaInstall,
		init: initPwaInstall,
	};
}
