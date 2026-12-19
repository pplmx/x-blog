/** PWA install prompt capture, explicit invocation, and installed-state tests. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import type { BeforeInstallPromptEvent } from "~~/composables/usePwaInstall";

let cleanup: (() => void) | undefined;

function stubMatchMedia(matches = false) {
	return vi.spyOn(window, "matchMedia").mockReturnValue({
		matches,
		media: "(display-mode: standalone)",
		onchange: null,
		addListener: vi.fn(),
		removeListener: vi.fn(),
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
		dispatchEvent: vi.fn(),
	} as unknown as MediaQueryList);
}

function installPromptEvent(outcome: "accepted" | "dismissed" = "accepted") {
	const event = new Event("beforeinstallprompt", { cancelable: true });
	const prompt = vi.fn().mockResolvedValue(undefined);
	const userChoice = Promise.resolve({ outcome });
	Object.defineProperties(event, {
		prompt: { value: prompt },
		userChoice: { value: userChoice },
	});
	return { event: event as BeforeInstallPromptEvent, prompt };
}

beforeEach(() => {
	vi.resetModules();
});

afterEach(() => {
	cleanup?.();
	cleanup = undefined;
	vi.restoreAllMocks();
});

describe("usePwaInstall", () => {
	it("is unavailable without a captured browser prompt", async () => {
		const mod = await import("~~/composables/usePwaInstall");
		expect(mod.usePwaInstall().deferredPrompt.value).toBe(null);
		await expect(mod.promptPwaInstall()).resolves.toBe("unavailable");
	});

	it("captures beforeinstallprompt, invokes the native prompt once, and clears", async () => {
		stubMatchMedia(false);
		const mod = await import("~~/composables/usePwaInstall");
		cleanup = mod.initPwaInstall();
		const { event, prompt } = installPromptEvent("accepted");
		window.dispatchEvent(event);
		expect(event.defaultPrevented).toBe(true);
		expect(mod.usePwaInstall().deferredPrompt.value).toBe(event);
		expect(mod.usePwaInstall().canInstall()).toBe(true);

		await expect(mod.promptPwaInstall()).resolves.toBe("accepted");
		expect(prompt).toHaveBeenCalledTimes(1);
		expect(mod.usePwaInstall().deferredPrompt.value).toBe(null);
		expect(mod.usePwaInstall().canInstall()).toBe(false);
		await expect(mod.promptPwaInstall()).resolves.toBe("unavailable");
	});

	it("returns dismissed and hides the prompt after the user declines", async () => {
		stubMatchMedia(false);
		const mod = await import("~~/composables/usePwaInstall");
		cleanup = mod.initPwaInstall();
		const { event } = installPromptEvent("dismissed");
		window.dispatchEvent(event);
		await expect(mod.promptPwaInstall()).resolves.toBe("dismissed");
		expect(mod.usePwaInstall().canInstall()).toBe(false);
	});

	it("marks installed and clears the prompt on appinstalled", async () => {
		stubMatchMedia(false);
		const mod = await import("~~/composables/usePwaInstall");
		cleanup = mod.initPwaInstall();
		window.dispatchEvent(installPromptEvent().event);
		expect(mod.usePwaInstall().canInstall()).toBe(true);
		window.dispatchEvent(new Event("appinstalled"));
		expect(mod.usePwaInstall().installed.value).toBe(true);
		expect(mod.usePwaInstall().canInstall()).toBe(false);
	});

	it("treats standalone display mode as already installed", async () => {
		stubMatchMedia(true);
		const mod = await import("~~/composables/usePwaInstall");
		cleanup = mod.initPwaInstall();
		expect(mod.usePwaInstall().installed.value).toBe(true);
		window.dispatchEvent(installPromptEvent().event);
		expect(mod.usePwaInstall().canInstall()).toBe(false);
	});

	it("removes listeners on cleanup", async () => {
		stubMatchMedia(false);
		const mod = await import("~~/composables/usePwaInstall");
		const stop = mod.initPwaInstall();
		stop();
		window.dispatchEvent(installPromptEvent().event);
		expect(mod.usePwaInstall().deferredPrompt.value).toBe(null);
	});
});
