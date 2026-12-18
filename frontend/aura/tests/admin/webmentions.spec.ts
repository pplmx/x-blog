/** Admin Webmention moderation page: queue states, filters, and moderation. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

const { mockGetAdminWebmentions, mockModerateAdminWebmention, state } = vi.hoisted(() => ({
	mockGetAdminWebmentions: vi.fn(),
	mockModerateAdminWebmention: vi.fn(),
	state: { enabled: true },
}));

vi.mock("~~/api/admin/webmentions", () => ({
	getAdminWebmentions: (...args: unknown[]) => mockGetAdminWebmentions(...args),
	moderateAdminWebmention: (...args: unknown[]) => mockModerateAdminWebmention(...args),
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { webmentionEnabled: state.enabled ? "1" : "" },
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("navigateTo", vi.fn());

import WebmentionsPage from "@/pages/admin/webmentions.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: { props: ["to"], template: '<a :href="to"><slot /></a>' },
};

const pendingRow = {
	id: 7,
	post_id: 3,
	post_slug: "hello-world",
	post_title: "Hello World",
	source_url: "https://friend.example/note",
	target_url: "https://blog.example/posts/hello-world",
	source_title: "A Friend's Note",
	source_ip: "203.0.113.5",
	status: "pending",
	reject_reason: null,
	created_at: "2026-12-18T10:00:00Z",
	reviewed_at: null,
};

const response = (items: unknown[], total = items.length, total_pages = 1) => ({
	items,
	total,
	page: 1,
	limit: 20,
	total_pages,
});

describe("admin Webmention page", () => {
	afterEach(() => {
		vi.clearAllMocks();
		state.enabled = true;
		mockGetAdminWebmentions.mockResolvedValue(response([pendingRow]));
		mockModerateAdminWebmention.mockResolvedValue({ ...pendingRow, status: "approved" });
	});

	it("shows the disabled notice without fetching when the flag is off", async () => {
		state.enabled = false;
		const wrapper = mount(WebmentionsPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("Webmention 接收未开启");
		expect(mockGetAdminWebmentions).not.toHaveBeenCalled();
	});

	it("loads the pending queue and renders post/source metadata", async () => {
		const wrapper = mount(WebmentionsPage, { global: { stubs } });
		await flushPromises();
		expect(mockGetAdminWebmentions).toHaveBeenCalledWith({
			status: "pending",
			page: 1,
			limit: 20,
		});
		expect(wrapper.text()).toContain("Hello World");
		expect(wrapper.text()).toContain("A Friend's Note");
		expect(wrapper.text()).toContain("friend.example");
		expect(wrapper.text()).toContain("203.0.113.5");
		expect(wrapper.find('a[href="/admin/posts/3"]').exists()).toBe(true);
		expect(wrapper.find('a[href="https://friend.example/note"]').attributes("rel")).toContain(
			"nofollow",
		);
	});

	it("approves and rejects with an optional reason, then reloads", async () => {
		const wrapper = mount(WebmentionsPage, { global: { stubs } });
		await flushPromises();

		await wrapper
			.findAll("button")
			.find((b) => b.text() === "通过")!
			.trigger("click");
		await flushPromises();
		expect(mockModerateAdminWebmention).toHaveBeenCalledWith(7, "approve", undefined);
		expect(wrapper.text()).toContain("已通过 Webmention #7");
		expect(mockGetAdminWebmentions).toHaveBeenCalledTimes(2);

		const input = wrapper.find('input[placeholder="拒绝原因（可选）"]');
		await input.setValue("  spam  ");
		await wrapper
			.findAll("button")
			.find((b) => b.text() === "拒绝")!
			.trigger("click");
		await flushPromises();
		expect(mockModerateAdminWebmention).toHaveBeenLastCalledWith(7, "reject", "spam");
	});

	it("switches status filters and pages", async () => {
		mockGetAdminWebmentions.mockResolvedValue(response([pendingRow], 45, 3));
		const wrapper = mount(WebmentionsPage, { global: { stubs } });
		await flushPromises();

		await wrapper
			.findAll("button")
			.find((b) => b.text() === "已通过")!
			.trigger("click");
		await flushPromises();
		expect(mockGetAdminWebmentions).toHaveBeenLastCalledWith({
			status: "approved",
			page: 1,
			limit: 20,
		});

		await wrapper
			.findAll("button")
			.find((b) => b.text() === "下一页")!
			.trigger("click");
		await flushPromises();
		expect(mockGetAdminWebmentions).toHaveBeenLastCalledWith({
			status: "approved",
			page: 2,
			limit: 20,
		});
	});

	it("shows the disabled hint when the API answers 404", async () => {
		mockGetAdminWebmentions.mockRejectedValue({ statusCode: 404 });
		const wrapper = mount(WebmentionsPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("Webmention 接收未开启");
	});
});
