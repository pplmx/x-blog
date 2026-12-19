/** OfflineSaveButton tests: explicit save/remove/resave states and error feedback. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import OfflineSaveButton from "~~/components/OfflineSaveButton.vue";
import { OFFLINE_POSTS_STORAGE_KEY, useOfflinePosts } from "~~/composables/useOfflinePosts";

interface FakePort {
	onmessage: ((event: { data: unknown }) => void) | null;
	close: () => void;
}
let lastPort: FakePort | undefined;
class FakeMessageChannel {
	port1: FakePort;
	port2 = {};
	constructor() {
		this.port1 = { onmessage: null, close: vi.fn() };
		lastPort = this.port1;
	}
}

const stubs = {
	Icon: {
		props: ["icon"],
		template: '<svg class="icon-stub" :data-icon="icon"></svg>',
	},
};

function installCaches(available: Set<string>) {
	Object.defineProperty(window, "caches", {
		value: {
			open: vi.fn(async () => ({
				match: vi.fn(async (url: string) =>
					available.has(new URL(url).pathname) ? new Response("cached") : undefined,
				),
			})),
		},
		configurable: true,
	});
}

function installServiceWorker(respond: (message: Record<string, unknown>, port: FakePort) => void) {
	const postMessage = vi.fn((message: Record<string, unknown>) => {
		if (lastPort) respond(message, lastPort);
	});
	Object.defineProperty(navigator, "serviceWorker", {
		value: { controller: { postMessage }, ready: Promise.resolve({ active: null }) },
		configurable: true,
	});
	return postMessage;
}

function seedStored(slug: string, title: string) {
	localStorage.setItem(
		OFFLINE_POSTS_STORAGE_KEY,
		JSON.stringify([{ slug, title, path: `/posts/${slug}`, saved_at: "2026-01-02T03:04:05Z" }]),
	);
}

beforeEach(async () => {
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	lastPort = undefined;
	vi.stubGlobal("MessageChannel", FakeMessageChannel);
	await useOfflinePosts().refreshOfflineStatus();
});

afterEach(() => {
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	vi.unstubAllGlobals();
});

describe("OfflineSaveButton", () => {
	it("saves the article, switches to the ready state, and removes on second click", async () => {
		const available = new Set<string>();
		installCaches(available);
		const postMessage = installServiceWorker((message, port) => {
			if (message.type === "offline-save-posts") {
				available.add("/posts/hello");
				port.onmessage?.({ data: { ok: true, cached: ["/posts/hello"], failed: [] } });
			} else if (message.type === "offline-remove-posts") {
				available.delete("/posts/hello");
				port.onmessage?.({ data: { ok: true, removed: ["/posts/hello"] } });
			}
		});
		const wrapper = mount(OfflineSaveButton, {
			props: { slug: "hello", title: "Hello" },
			global: { stubs },
		});
		await flushPromises();
		const button = wrapper.find('[data-testid="offline-save-button"]');
		expect(button.text()).toContain("离线保存");
		expect(button.attributes("aria-pressed")).toBe("false");

		await button.trigger("click");
		await flushPromises();
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-save-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(button.text()).toContain("已离线");
		expect(button.attributes("aria-pressed")).toBe("true");
		expect(button.find(".icon-stub").attributes("data-icon")).toBe("lucide:wifi-off");

		await button.trigger("click");
		await flushPromises();
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-remove-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(button.text()).toContain("离线保存");
		expect(wrapper.find('[role="alert"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("shows an inline alert when saving fails", async () => {
		installCaches(new Set());
		installServiceWorker((_message, port) => {
			port.onmessage?.({ data: { ok: true, cached: [], failed: ["/posts/hello"] } });
		});
		const wrapper = mount(OfflineSaveButton, {
			props: { slug: "hello", title: "Hello" },
			global: { stubs },
		});
		await flushPromises();
		await wrapper.find('[data-testid="offline-save-button"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("离线保存失败");
		expect(wrapper.find('[data-testid="offline-save-button"]').text()).toContain("离线保存");
		wrapper.unmount();
	});

	it("re-saves an unavailable offline copy instead of removing it", async () => {
		seedStored("hello", "Hello");
		const available = new Set<string>();
		installCaches(available);
		const postMessage = installServiceWorker((message, port) => {
			if (message.type === "offline-save-posts") {
				available.add("/posts/hello");
				port.onmessage?.({ data: { ok: true, cached: ["/posts/hello"], failed: [] } });
			}
		});
		const wrapper = mount(OfflineSaveButton, {
			props: { slug: "hello", title: "Hello" },
			global: { stubs },
		});
		await flushPromises();
		const button = wrapper.find('[data-testid="offline-save-button"]');
		expect(button.text()).toContain("重新离线保存");

		await button.trigger("click");
		await flushPromises();
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-save-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(button.text()).toContain("已离线");
		wrapper.unmount();
	});

	it("respects the disabled prop and does not message the SW", async () => {
		installCaches(new Set());
		const postMessage = installServiceWorker(() => {});
		const wrapper = mount(OfflineSaveButton, {
			props: { slug: "hello", title: "Hello", disabled: true },
			global: { stubs },
		});
		await flushPromises();
		const button = wrapper.find('[data-testid="offline-save-button"]');
		expect(button.attributes("disabled")).toBeDefined();
		await button.trigger("click");
		expect(postMessage).not.toHaveBeenCalled();
		wrapper.unmount();
	});
});
