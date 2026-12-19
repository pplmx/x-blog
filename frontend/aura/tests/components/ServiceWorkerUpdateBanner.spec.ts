/** Service-worker update banner: hidden by default, explicit apply/dismiss. */

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { nextTick } from "vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
};

type Listener = () => void;

function fakeWaitingWorker() {
	return { postMessage: vi.fn() };
}

function installController(waiting: ReturnType<typeof fakeWaitingWorker> | null) {
	const listeners: Record<string, Listener[]> = {};
	const registration = {
		waiting,
		installing: null,
		update: vi.fn().mockResolvedValue(undefined),
		addEventListener: vi.fn(),
	};
	const serviceWorker = {
		controller: { postMessage: vi.fn() },
		getRegistration: vi.fn().mockResolvedValue(registration),
		addEventListener: vi.fn((type: string, listener: Listener) => {
			(listeners[type] ??= []).push(listener);
		}),
		emitControllerChange() {
			for (const listener of listeners.controllerchange ?? []) listener();
		},
	};
	Object.defineProperty(navigator, "serviceWorker", {
		value: serviceWorker,
		configurable: true,
	});
	return { registration, serviceWorker };
}

async function setupUpdateAvailable() {
	const waiting = fakeWaitingWorker();
	const { registration, serviceWorker } = installController(waiting);
	const mod = await import("~~/composables/useServiceWorkerUpdate");
	mod.watchServiceWorkerRegistration(registration as unknown as ServiceWorkerRegistration);
	return { mod, waiting, serviceWorker };
}

async function loadBanner() {
	const { default: Banner } = await import("~~/components/ServiceWorkerUpdateBanner.vue");
	return Banner;
}

let wrapper: VueWrapper | undefined;

function mountBanner(Banner: Awaited<ReturnType<typeof loadBanner>>) {
	wrapper = mount(Banner, {
		global: { stubs },
		attachTo: document.body,
	});
}

function banner(): HTMLElement | null {
	return document.body.querySelector('[data-testid="sw-update-banner"]');
}

beforeEach(() => {
	vi.restoreAllMocks();
	vi.resetModules();
	Reflect.deleteProperty(navigator, "serviceWorker");
});

afterEach(async () => {
	wrapper?.unmount();
	wrapper = undefined;
	Reflect.deleteProperty(navigator, "serviceWorker");
	await nextTick();
	document.body.innerHTML = "";
	vi.unstubAllGlobals();
});

describe("ServiceWorkerUpdateBanner", () => {
	it("stays hidden until an update is available", async () => {
		const Banner = await loadBanner();
		mountBanner(Banner);
		expect(banner()).toBe(null);
	});

	it("shows the banner and applies the update on click", async () => {
		const reload = vi.spyOn(window.location, "reload").mockImplementation(() => undefined);
		const { waiting, serviceWorker } = await setupUpdateAvailable();
		const Banner = await loadBanner();
		mountBanner(Banner);
		await nextTick();
		expect(banner()).not.toBe(null);
		expect(banner()?.textContent).toContain("发现新版本");

		(document.body.querySelector('[data-testid="sw-update-apply"]') as HTMLButtonElement).click();
		await flushPromises();
		expect(waiting.postMessage).toHaveBeenCalledWith({ type: "skip-waiting" });
		expect(banner()?.textContent).toContain("正在更新");
		serviceWorker.emitControllerChange();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it("disables both actions while applying", async () => {
		const { mod } = await setupUpdateAvailable();
		mod.useServiceWorkerUpdate().applyingUpdate.value = true;
		const Banner = await loadBanner();
		mountBanner(Banner);
		await nextTick();
		const apply = document.body.querySelector(
			'[data-testid="sw-update-apply"]',
		) as HTMLButtonElement;
		const dismiss = document.body.querySelector(
			'[data-testid="sw-update-dismiss"]',
		) as HTMLButtonElement;
		expect(apply.disabled).toBe(true);
		expect(dismiss.disabled).toBe(true);
		expect(banner()?.textContent).toContain("正在更新");
	});

	it("can be dismissed until the next update signal", async () => {
		const { mod } = await setupUpdateAvailable();
		const Banner = await loadBanner();
		mountBanner(Banner);
		await nextTick();
		(document.body.querySelector('[data-testid="sw-update-dismiss"]') as HTMLButtonElement).click();
		await nextTick();
		expect(banner()).toBe(null);

		const { updateAvailable } = mod.useServiceWorkerUpdate();
		updateAvailable.value = false;
		await nextTick();
		updateAvailable.value = true;
		await nextTick();
		expect(banner()).not.toBe(null);
	});

	it("announces politely without claiming the generic status role", async () => {
		await setupUpdateAvailable();
		const Banner = await loadBanner();
		mountBanner(Banner);
		await nextTick();
		expect(banner()?.getAttribute("aria-live")).toBe("polite");
		expect(document.body.querySelector('[role="status"]')).toBe(null);
	});
});
