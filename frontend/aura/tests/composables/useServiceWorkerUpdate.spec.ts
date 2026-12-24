/** Service-worker update detection, throttling, and explicit activation tests. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

type Listener = () => void;

function fakeWorker(initialState: string = "installing") {
	const listeners: Record<string, Listener[]> = {};
	const worker = {
		state: initialState,
		postMessage: vi.fn(),
		addEventListener: vi.fn((type: string, listener: Listener) => {
			(listeners[type] ??= []).push(listener);
		}),
		setState(state: string) {
			worker.state = state;
			for (const listener of listeners.statechange ?? []) listener();
		},
	};
	return worker;
}

function fakeRegistration(overrides: Record<string, unknown> = {}) {
	const listeners: Record<string, Listener[]> = {};
	const registration = {
		waiting: null as ReturnType<typeof fakeWorker> | null,
		installing: null as ReturnType<typeof fakeWorker> | null,
		update: vi.fn().mockResolvedValue(undefined),
		addEventListener: vi.fn((type: string, listener: Listener) => {
			(listeners[type] ??= []).push(listener);
		}),
		emitUpdateFound(nextInstalling: ReturnType<typeof fakeWorker>) {
			registration.installing = nextInstalling;
			for (const listener of listeners.updatefound ?? []) listener();
		},
		...overrides,
	};
	return registration;
}

function installServiceWorkerStack(registration: ReturnType<typeof fakeRegistration>) {
	const controllerPostMessage = vi.fn();
	const controllerListeners: Record<string, Listener[]> = {};
	const serviceWorker = {
		controller: { postMessage: controllerPostMessage },
		getRegistration: vi.fn().mockResolvedValue(registration),
		addEventListener: vi.fn((type: string, listener: Listener) => {
			(controllerListeners[type] ??= []).push(listener);
		}),
		emitControllerChange() {
			for (const listener of controllerListeners.controllerchange ?? []) listener();
		},
	};
	Object.defineProperty(navigator, "serviceWorker", {
		value: serviceWorker,
		configurable: true,
	});
	return serviceWorker;
}

beforeEach(() => {
	vi.restoreAllMocks();
	vi.useRealTimers();
	vi.resetModules();
	Reflect.deleteProperty(navigator, "serviceWorker");
});

afterEach(() => {
	vi.useRealTimers();
	Reflect.deleteProperty(navigator, "serviceWorker");
	vi.unstubAllGlobals();
});

describe("useServiceWorkerUpdate", () => {
	it("is SSR-safe without a service worker", async () => {
		const { useServiceWorkerUpdate, checkForServiceWorkerUpdate, applyServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		const { updateAvailable, applyingUpdate } = useServiceWorkerUpdate();
		await checkForServiceWorkerUpdate({ force: true });
		await applyServiceWorkerUpdate();
		expect(updateAvailable.value).toBe(false);
		expect(applyingUpdate.value).toBe(false);
	});

	it("marks an existing waiting worker as available when a controller exists", async () => {
		const waiting = fakeWorker("installed");
		const registration = fakeRegistration({ waiting });
		installServiceWorkerStack(registration);
		const { watchServiceWorkerRegistration, useServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		watchServiceWorkerRegistration(registration);
		expect(useServiceWorkerUpdate().updateAvailable.value).toBe(true);
	});

	it("does not show the update banner for a first install without a controller", async () => {
		const waiting = fakeWorker("installed");
		const registration = fakeRegistration({ waiting });
		const serviceWorker = installServiceWorkerStack(registration);
		serviceWorker.controller = null as unknown as {
			postMessage: typeof serviceWorker.controller.postMessage;
		};
		const { watchServiceWorkerRegistration, useServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		watchServiceWorkerRegistration(registration);
		expect(useServiceWorkerUpdate().updateAvailable.value).toBe(false);
	});

	it("detects a newly installed worker through updatefound/statechange", async () => {
		const registration = fakeRegistration();
		installServiceWorkerStack(registration);
		const { watchServiceWorkerRegistration, useServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		watchServiceWorkerRegistration(registration);
		const installing = fakeWorker();
		registration.emitUpdateFound(installing);
		installing.setState("installed");
		expect(useServiceWorkerUpdate().updateAvailable.value).toBe(true);
	});

	it("throttles visibility checks and resolves an updated waiting worker", async () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date("2026-12-19T00:00:00Z"));
		const waiting = fakeWorker("installed");
		const registration = fakeRegistration({ waiting });
		const serviceWorker = installServiceWorkerStack(registration);
		const { checkForServiceWorkerUpdate, useServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		await checkForServiceWorkerUpdate({ force: true });
		expect(serviceWorker.getRegistration).toHaveBeenCalledWith("/sw.js");
		expect(registration.update).toHaveBeenCalledTimes(1);
		expect(useServiceWorkerUpdate().updateAvailable.value).toBe(true);

		await checkForServiceWorkerUpdate();
		expect(registration.update).toHaveBeenCalledTimes(1);

		vi.advanceTimersByTime(31 * 60 * 1000);
		await checkForServiceWorkerUpdate();
		expect(registration.update).toHaveBeenCalledTimes(2);
	});

	it("posts skip-waiting and reloads once after controllerchange", async () => {
		const reload = vi.spyOn(window.location, "reload").mockImplementation(() => undefined);
		const waiting = fakeWorker("installed");
		const registration = fakeRegistration({ waiting });
		const serviceWorker = installServiceWorkerStack(registration);
		const { watchServiceWorkerRegistration, applyServiceWorkerUpdate, useServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		watchServiceWorkerRegistration(registration);
		await applyServiceWorkerUpdate();
		expect(waiting.postMessage).toHaveBeenCalledWith({ type: "skip-waiting" });
		expect(useServiceWorkerUpdate().applyingUpdate.value).toBe(true);
		expect(reload).not.toHaveBeenCalled();

		serviceWorker.emitControllerChange();
		serviceWorker.emitControllerChange();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it("reloads safely when the waiting worker already activated", async () => {
		const reload = vi.spyOn(window.location, "reload").mockImplementation(() => undefined);
		const registration = fakeRegistration({ waiting: null });
		installServiceWorkerStack(registration);
		const { applyServiceWorkerUpdate } = await import("~~/composables/useServiceWorkerUpdate");
		await applyServiceWorkerUpdate();
		expect(reload).toHaveBeenCalledTimes(1);
	});

	it("retries immediately after a failed check instead of throttling it", async () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date("2026-12-19T00:00:00Z"));
		const registration = fakeRegistration();
		registration.update
			.mockRejectedValueOnce(new Error("offline"))
			.mockResolvedValueOnce(undefined);
		installServiceWorkerStack(registration);
		const { checkForServiceWorkerUpdate } = await import("~~/composables/useServiceWorkerUpdate");
		await checkForServiceWorkerUpdate({ force: true });
		expect(registration.update).toHaveBeenCalledTimes(1);

		await checkForServiceWorkerUpdate();
		expect(registration.update).toHaveBeenCalledTimes(2);

		await checkForServiceWorkerUpdate();
		expect(registration.update).toHaveBeenCalledTimes(2);
	});

	it("single-flights concurrent checks and never throws on a failed update", async () => {
		const registration = fakeRegistration();
		let resolveUpdate!: () => void;
		registration.update.mockReturnValue(
			new Promise<void>((resolve) => {
				resolveUpdate = resolve;
			}),
		);
		const serviceWorker = installServiceWorkerStack(registration);
		const { checkForServiceWorkerUpdate } = await import("~~/composables/useServiceWorkerUpdate");
		const first = checkForServiceWorkerUpdate({ force: true });
		const second = checkForServiceWorkerUpdate({ force: true });
		resolveUpdate();
		await Promise.all([first, second]);
		expect(serviceWorker.getRegistration).toHaveBeenCalledTimes(1);
		expect(registration.update).toHaveBeenCalledTimes(1);
	});

	it("reloads after the activation timeout when controllerchange never fires", async () => {
		vi.useFakeTimers();
		const reload = vi.spyOn(window.location, "reload").mockImplementation(() => undefined);
		const waiting = fakeWorker("installed");
		const registration = fakeRegistration({ waiting });
		installServiceWorkerStack(registration);
		const { watchServiceWorkerRegistration, applyServiceWorkerUpdate } =
			await import("~~/composables/useServiceWorkerUpdate");
		const { SERVICE_WORKER_APPLY_TIMEOUT_MS } =
			await import("~~/composables/useServiceWorkerUpdate");
		watchServiceWorkerRegistration(registration);
		await applyServiceWorkerUpdate();
		expect(reload).not.toHaveBeenCalled();
		vi.advanceTimersByTime(SERVICE_WORKER_APPLY_TIMEOUT_MS);
		expect(reload).toHaveBeenCalledTimes(1);
	});
});
