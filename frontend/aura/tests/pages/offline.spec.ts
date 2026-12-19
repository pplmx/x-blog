/** /offline management page tests: local list, cache states, save/remove actions and empty/unsupported states. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import OfflinePage from "~/pages/offline.vue";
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
	NuxtLink: {
		props: ["to"],
		template: '<a :href="to"><slot /></a>',
	},
};

vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());
vi.mock("~~/composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

function installCaches(available: Set<string>) {
	const open = vi.fn(async () => ({
		match: vi.fn(async (url: string) =>
			available.has(new URL(url).pathname) ? new Response("cached") : undefined,
		),
	}));
	Object.defineProperty(window, "caches", {
		value: { open },
		configurable: true,
	});
	return open;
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

function seedPosts(items: Array<{ slug: string; title?: string; saved_at?: string }>) {
	localStorage.setItem(
		OFFLINE_POSTS_STORAGE_KEY,
		JSON.stringify(
			items.map((item) => ({
				slug: item.slug,
				title: item.title ?? item.slug,
				path: `/posts/${item.slug}`,
				saved_at: item.saved_at ?? "2026-01-02T03:04:05Z",
			})),
		),
	);
}

beforeEach(async () => {
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	Reflect.deleteProperty(navigator, "storage");
	lastPort = undefined;
	vi.stubGlobal("MessageChannel", FakeMessageChannel);
	await useOfflinePosts().refreshOfflineStatus();
});

afterEach(() => {
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	Reflect.deleteProperty(navigator, "storage");
	vi.unstubAllGlobals();
});

describe("/offline page", () => {
	it("renders the empty state when nothing is saved offline", async () => {
		installCaches(new Set());
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="offline-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("还没有离线保存的文章");
		wrapper.unmount();
	});

	it("lists saved posts with availability badges and summary counts", async () => {
		seedPosts([
			{ slug: "ready", title: "Ready Post" },
			{ slug: "missing", title: "Missing Post" },
		]);
		installCaches(new Set(["/posts/ready"]));
		installServiceWorker(() => {});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(2);
		expect(wrapper.text()).toContain("Ready Post");
		expect(wrapper.text()).toContain("Missing Post");
		expect(wrapper.text()).toContain("已离线 1 / 共 2 篇");
		expect(wrapper.text()).toContain("已离线");
		expect(wrapper.text()).toContain("需要重新保存");
		const readySave = wrapper.find('[data-testid="offline-save-ready"]');
		expect(readySave.text()).toContain("刷新离线副本");
		const missingSave = wrapper.find('[data-testid="offline-save-missing"]');
		expect(missingSave.text()).toContain("重新离线保存");
		wrapper.unmount();
	});

	it("re-saves an unavailable post and updates its badge", async () => {
		seedPosts([{ slug: "hello", title: "Hello" }]);
		const available = new Set<string>();
		installCaches(available);
		const postMessage = installServiceWorker((message, port) => {
			if (message.type === "offline-save-posts") {
				available.add("/posts/hello");
				port.onmessage?.({ data: { ok: true, cached: ["/posts/hello"], failed: [] } });
			}
		});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		const save = wrapper.find('[data-testid="offline-save-hello"]');
		expect(save.text()).toContain("重新离线保存");
		await save.trigger("click");
		await flushPromises();
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-save-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(wrapper.text()).toContain("已离线 1 / 共 1 篇");
		expect(wrapper.find('[data-testid="offline-save-hello"]').text()).toContain("刷新离线副本");
		wrapper.unmount();
	});

	it("surfaces save failure and removes a saved offline copy", async () => {
		seedPosts([{ slug: "hello", title: "Hello" }]);
		const available = new Set<string>(["/posts/hello"]);
		installCaches(available);
		installServiceWorker((message, port) => {
			if (message.type === "offline-save-posts") {
				port.onmessage?.({
					data: { ok: true, cached: [], failed: ["/posts/hello"] },
				});
			} else if (message.type === "offline-remove-posts") {
				available.delete("/posts/hello");
				port.onmessage?.({ data: { ok: true, removed: ["/posts/hello"] } });
			}
		});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		await wrapper.find('[data-testid="offline-save-hello"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="offline-action-error"]').text()).toContain("离线保存失败");

		await wrapper.find('[data-testid="offline-remove-hello"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="offline-card"]').exists()).toBe(false);
		expect(wrapper.find('[data-testid="offline-empty"]').exists()).toBe(true);
		wrapper.unmount();
	});

	it("shows cache entry counts and storage usage when StorageManager is available", async () => {
		seedPosts([{ slug: "hello", title: "Hello" }]);
		const cacheEntries: Record<string, string[]> = {
			"xblog-offline-posts-v1": ["/posts/hello"],
			"xblog-offline-v1": ["/", "/_nuxt/app.js"],
			"unrelated-cache": ["/ignored"],
		};
		Object.defineProperty(window, "caches", {
			value: {
				keys: vi.fn(async () => Object.keys(cacheEntries)),
				open: vi.fn(async (name: string) => ({
					match: vi.fn(async (url: string) =>
						new URL(url).pathname === "/posts/hello" ? new Response("cached") : undefined,
					),
					keys: vi.fn(async () => cacheEntries[name] ?? []),
				})),
			},
			configurable: true,
		});
		Object.defineProperty(navigator, "storage", {
			value: {
				estimate: vi.fn(async () => ({ usage: 2_097_152, quota: 100_000_000 })),
			},
			configurable: true,
		});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		const storage = wrapper.find('[data-testid="offline-storage"]');
		expect(storage.exists()).toBe(true);
		expect(storage.text()).toContain("已缓存 3 项");
		expect(storage.text()).toContain("2.0 MB");
		wrapper.unmount();
	});

	it("clears only the temporary runtime cache and updates the storage summary", async () => {
		const cacheEntries: Record<string, string[]> = {
			"xblog-offline-v1": ["/", "/_nuxt/app.js"],
			"xblog-offline-posts-v1": ["/posts/hello"],
		};
		const deleteCache = vi.fn(async (name: string) => {
			return delete cacheEntries[name];
		});
		Object.defineProperty(window, "caches", {
			value: {
				keys: vi.fn(async () => Object.keys(cacheEntries)),
				open: vi.fn(async (name: string) => ({
					match: vi.fn(async () => undefined),
					keys: vi.fn(async () => cacheEntries[name] ?? []),
				})),
				delete: deleteCache,
			},
			configurable: true,
		});
		installServiceWorker(() => {});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		const storage = wrapper.find('[data-testid="offline-storage"]');
		expect(storage.text()).toContain("临时缓存 2 项");
		const clear = wrapper.find('[data-testid="offline-clear-runtime"]');
		expect(clear.exists()).toBe(true);
		await clear.trigger("click");
		await flushPromises();

		expect(deleteCache).toHaveBeenCalledWith("xblog-offline-v1");
		expect(cacheEntries["xblog-offline-posts-v1"]).toEqual(["/posts/hello"]);
		expect(wrapper.find('[data-testid="offline-storage"]').text()).toContain("临时缓存 0 项");
		expect(wrapper.find('[data-testid="offline-clear-runtime"]').exists()).toBe(false);
		expect(wrapper.find('[data-testid="offline-action-error"]').exists()).toBe(false);

		cacheEntries["xblog-offline-v1"] = ["/"];
		deleteCache.mockRejectedValueOnce(new Error("blocked"));
		await wrapper.find('[data-testid="offline-refresh"]').trigger("click");
		await flushPromises();
		await wrapper.find('[data-testid="offline-clear-runtime"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="offline-action-error"]').text()).toContain(
			"清理临时缓存失败",
		);
		expect(wrapper.find('[data-testid="offline-clear-runtime"]').exists()).toBe(true);
		wrapper.unmount();
	});

	it("filters saved offline posts by title or slug and clears an empty search", async () => {
		seedPosts([
			{ slug: "vue-guide", title: "Vue Guide" },
			{ slug: "rust-guide", title: "Rust Guide" },
			{ slug: "nuxt-notes", title: "Nuxt Notes" },
		]);
		installCaches(new Set(["/posts/vue-guide", "/posts/rust-guide", "/posts/nuxt-notes"]));
		installServiceWorker(() => {});
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		const input = wrapper.find('[data-testid="offline-search"]');
		expect(input.exists()).toBe(true);
		await input.setValue("  RUST  ");
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(1);
		expect(wrapper.find('[data-testid="offline-card"]').text()).toContain("Rust Guide");
		expect(wrapper.find('[data-testid="offline-search-count"]').text()).toContain(
			"匹配 1 / 共 3 篇",
		);

		await input.setValue("Nuxt");
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(1);
		expect(wrapper.find('[data-testid="offline-card"]').text()).toContain("Nuxt Notes");

		await input.setValue("nuxt-notes");
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(1);
		expect(wrapper.find('[data-testid="offline-card"]').text()).toContain("Nuxt Notes");

		await input.setValue("does-not-exist");
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(0);
		expect(wrapper.find('[data-testid="offline-search-empty"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="offline-search-count"]').text()).toContain(
			"匹配 0 / 共 3 篇",
		);
		await wrapper.find('[data-testid="offline-search-clear"]').trigger("click");
		await flushPromises();
		expect((input.element as HTMLInputElement).value).toBe("");
		expect(wrapper.findAll('[data-testid="offline-card"]')).toHaveLength(3);
		expect(wrapper.find('[data-testid="offline-search-count"]').exists()).toBe(false);
		wrapper.unmount();
	});

	it("shows the unsupported notice and disables save actions without SW/cache support", async () => {
		seedPosts([{ slug: "hello", title: "Hello" }]);
		installCaches(new Set(["/posts/hello"]));
		Reflect.deleteProperty(navigator, "serviceWorker");
		const wrapper = mount(OfflinePage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="offline-unsupported"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="offline-save-hello"]').attributes("disabled")).toBeDefined();
		wrapper.unmount();
	});
});
