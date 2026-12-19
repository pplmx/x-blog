/** Footer PWA install button: visible only after capture, disabled while prompting. */

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { nextTick } from "vue";

import type { BeforeInstallPromptEvent } from "~~/composables/usePwaInstall";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
};

let wrapper: VueWrapper | undefined;
let cleanup: (() => void) | undefined;

function stubMatchMedia() {
	return vi.spyOn(window, "matchMedia").mockReturnValue({
		matches: false,
		media: "(display-mode: standalone)",
		onchange: null,
		addListener: vi.fn(),
		removeListener: vi.fn(),
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
		dispatchEvent: vi.fn(),
	} as unknown as MediaQueryList);
}

function dispatchPrompt(outcome: Promise<{ outcome: "accepted" | "dismissed" }>) {
	const event = new Event("beforeinstallprompt", { cancelable: true });
	const prompt = vi.fn().mockResolvedValue(undefined);
	Object.defineProperties(event, {
		prompt: { value: prompt },
		userChoice: { value: outcome },
	});
	window.dispatchEvent(event);
	return { event: event as BeforeInstallPromptEvent, prompt };
}

async function mountButton() {
	const mod = await import("~~/composables/usePwaInstall");
	cleanup = mod.initPwaInstall();
	const { default: PwaInstallButton } = await import("~~/components/PwaInstallButton.vue");
	wrapper = mount(PwaInstallButton, { global: { stubs } });
	return { mod, button: () => wrapper?.find('[data-testid="pwa-install-button"]') };
}

beforeEach(() => {
	vi.resetModules();
	stubMatchMedia();
});

afterEach(() => {
	wrapper?.unmount();
	wrapper = undefined;
	cleanup?.();
	cleanup = undefined;
	vi.restoreAllMocks();
});

describe("PwaInstallButton", () => {
	it("stays hidden without a captured install prompt", async () => {
		const { button } = await mountButton();
		expect(button()?.exists()).toBe(false);
	});

	it("shows after beforeinstallprompt and calls prompt on click", async () => {
		let resolveChoice!: (value: { outcome: "accepted" | "dismissed" }) => void;
		const choice = new Promise<{ outcome: "accepted" | "dismissed" }>((resolve) => {
			resolveChoice = resolve;
		});
		const { button } = await mountButton();
		const { prompt } = dispatchPrompt(choice);
		await nextTick();
		expect(button()?.exists()).toBe(true);
		expect(button()?.text()).toContain("安装应用");

		await button()!.trigger("click");
		await nextTick();
		expect(prompt).toHaveBeenCalledTimes(1);
		expect(button()?.attributes("disabled")).toBeDefined();
		expect(button()?.text()).toContain("正在安装");

		resolveChoice({ outcome: "dismissed" });
		await flushPromises();
		await nextTick();
		expect(button()?.exists()).toBe(false);
	});

	it("hides again after the appinstalled event", async () => {
		const { button } = await mountButton();
		dispatchPrompt(Promise.resolve({ outcome: "accepted" }));
		await nextTick();
		expect(button()?.exists()).toBe(true);
		window.dispatchEvent(new Event("appinstalled"));
		await nextTick();
		expect(button()?.exists()).toBe(false);
	});
});
