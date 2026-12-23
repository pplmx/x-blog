/**
 * Admin Settings page tests.
 *
 * Loads the current auto-approve setting from the admin endpoint and toggles it
 * back through PUT, showing a saved/error state.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

// Nuxt-only macros (`definePageMeta`, `useHead`) aren't defined under vitest;
// stub them as no-ops for this page test.
vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("useHead", vi.fn());

const mockFetchSiteSetting = vi.fn();
const mockUpdateSiteSetting = vi.fn();
const mockListBlockRules = vi.fn();
const mockCreateBlockRule = vi.fn();
const mockDeleteBlockRule = vi.fn();

vi.mock("../../api/admin/settings", () => ({
	getSiteSetting: mockFetchSiteSetting,
	updateSiteSetting: mockUpdateSiteSetting,
}));

vi.mock("../../api/admin/comment-block-rules", () => ({
	listCommentBlockRules: mockListBlockRules,
	createCommentBlockRule: mockCreateBlockRule,
	deleteCommentBlockRule: mockDeleteBlockRule,
}));

vi.mock("../../composables/useSeo", () => ({ useSeo: vi.fn(), useAdminTitle: vi.fn() }));

let SettingsPage: unknown;
async function mountPage() {
	SettingsPage = SettingsPage ?? (await import("../../app/pages/admin/settings.vue")).default;
	// The page awaits its initial load in <script setup>, so it needs a
	// Suspense boundary (same pattern as the other component/page specs).
	const SuspenseWrapper: any = {
		components: { SettingsPage },
		template:
			"<Suspense>" +
			`<template #default><SettingsPage /></template>` +
			"<template #fallback>Loading…</template>" +
			"</Suspense>",
	};
	const wrapper = mount(SuspenseWrapper, {
		global: {
			stubs: { Icon: { template: '<svg class="icon-stub" />' } },
		},
	});
	await flushPromises();
	return wrapper;
}

describe("Admin Settings page", () => {
	beforeEach(() => {
		mockListBlockRules.mockResolvedValue({ items: [], total: 0 });
	});

	afterEach(() => {
		vi.clearAllMocks();
	});

	it("loads and reflects the persisted true setting", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "true",
		});
		const wrapper = await mountPage();
		await flushPromises();
		const checkbox = wrapper.find('input[type="checkbox"]');
		expect((checkbox.element as HTMLInputElement).checked).toBe(true);
		expect(mockFetchSiteSetting).toHaveBeenCalledWith("auto_approve_reader_comments");
	});

	it("shows the checkbox unchecked when the setting is false", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		const wrapper = await mountPage();
		await flushPromises();
		const checkbox = wrapper.find('input[type="checkbox"]');
		expect((checkbox.element as HTMLInputElement).checked).toBe(false);
	});

	it("saves the toggled value", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockUpdateSiteSetting.mockResolvedValue({
			data: { value: { key: "auto_approve_reader_comments", value: "true" } },
			pending: false,
		});
		const wrapper = await mountPage();
		await flushPromises();

		const checkbox = wrapper.find('input[type="checkbox"]');
		await checkbox.setValue(true);
		await wrapper.find("button").trigger("click");
		await flushPromises();

		expect(mockUpdateSiteSetting).toHaveBeenCalledWith("auto_approve_reader_comments", "true");
		expect(wrapper.text()).toContain("设置已保存");
	});

	it("clears the saved banner when the toggle changes after saving", async () => {
		// "设置已保存" describes persisted state — flipping the checkbox after a
		// save makes it stale, so the banner must vanish until saved again
		//.
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockUpdateSiteSetting.mockResolvedValue({
			data: { value: { key: "auto_approve_reader_comments", value: "true" } },
			pending: false,
		});
		const wrapper = await mountPage();
		await flushPromises();

		const checkbox = wrapper.find('input[type="checkbox"]');
		await checkbox.setValue(true);
		await wrapper.find("button").trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("设置已保存");

		// Flip again without saving: the banner disappears immediately.
		await checkbox.setValue(false);
		await flushPromises();
		expect(wrapper.text()).not.toContain("设置已保存");
	});

	it("does not flash Saved when the toggle moved to the opposite value mid-save ", async () => {
		// Save persisted "true" while the operator flipped the toggle back to
		// false before the request resolved: the completion must not resurrect
		// the banner next to a control whose value was never persisted.
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		let resolveUpdate!: (v: unknown) => void;
		mockUpdateSiteSetting.mockImplementation(
			() =>
				new Promise((res) => {
					resolveUpdate = res;
				}),
		);
		const wrapper = await mountPage();
		await flushPromises();

		const checkbox = wrapper.find('input[type="checkbox"]');
		await checkbox.setValue(true);
		await wrapper.find("button").trigger("click"); // save starts, in flight (persists "true")
		await flushPromises();

		// Flip back while the save is still pending — this value was never sent.
		await checkbox.setValue(false);
		await flushPromises();
		resolveUpdate({
			data: { value: { key: "auto_approve_reader_comments", value: "true" } },
			pending: false,
		});
		await flushPromises();

		expect(wrapper.text()).not.toContain("设置已保存");
	});

	it("lists block rules with kind labels and counts", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockListBlockRules.mockResolvedValue({
			items: [
				{ id: 1, kind: "keyword", value: "casino", created_at: null },
				{ id: 2, kind: "domain", value: "spam.example.com", created_at: null },
			],
			total: 2,
		});
		const wrapper = await mountPage();
		await flushPromises();

		expect(wrapper.text()).toContain("casino");
		expect(wrapper.text()).toContain("spam.example.com");
		expect(wrapper.text()).toContain("关键词");
		expect(wrapper.text()).toContain("域名");
		expect(wrapper.text()).toContain("2 条规则");
	});

	it("adds a block rule from the form", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockCreateBlockRule.mockResolvedValue({
			id: 5,
			kind: "domain",
			value: "spam.example.com",
			created_at: null,
		});
		const wrapper = await mountPage();
		await flushPromises();

		const form = wrapper.find("form");
		await form.find("select").setValue("domain");
		await form.find('input[type="text"]').setValue("  Spam.Example.com ");
		await form.trigger("submit");
		await flushPromises();

		expect(mockCreateBlockRule).toHaveBeenCalledWith("domain", "Spam.Example.com");
		expect(wrapper.text()).toContain("spam.example.com");
		expect((form.find('input[type="text"]').element as HTMLInputElement).value).toBe("");
	});

	it("deletes a block rule", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockListBlockRules.mockResolvedValue({
			items: [{ id: 7, kind: "keyword", value: "casino", created_at: null }],
			total: 1,
		});
		mockDeleteBlockRule.mockResolvedValue(undefined);
		const wrapper = await mountPage();
		await flushPromises();

		const ruleList = wrapper.find("ul");
		await ruleList.find("button").trigger("click");
		await flushPromises();

		expect(mockDeleteBlockRule).toHaveBeenCalledWith(7);
		expect(wrapper.text()).not.toContain("casino");
		expect(wrapper.text()).toContain("暂无过滤规则。");
	});

	it("shows a load error for the blocklist and retries", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockListBlockRules.mockRejectedValueOnce(new Error("network"));
		const wrapper = await mountPage();
		await flushPromises();
		expect(wrapper.text()).toContain("加载过滤名单失败，请重试。");

		mockListBlockRules.mockResolvedValue({
			items: [{ id: 1, kind: "keyword", value: "casino", created_at: null }],
			total: 1,
		});
		const retry = wrapper.findAll("button").find((button) => button.text() === "重试");
		await retry?.trigger("click");
		await flushPromises();

		expect(wrapper.text()).not.toContain("加载过滤名单失败，请重试。");
		expect(wrapper.text()).toContain("casino");
	});

	it("surfaces an add error without clearing the input", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockCreateBlockRule.mockRejectedValue({
			status: 409,
			data: { error: { message: "Block rule already exists" } },
		});
		const wrapper = await mountPage();
		await flushPromises();

		const form = wrapper.find("form");
		const input = form.find('input[type="text"]');
		await input.setValue("casino");
		await form.trigger("submit");
		await flushPromises();

		expect(wrapper.text()).toContain("Block rule already exists");
		expect(wrapper.find("ul").exists()).toBe(false);
		expect((input.element as HTMLInputElement).value).toBe("casino");
	});

	it("surfaces a delete error and keeps the rule", async () => {
		mockFetchSiteSetting.mockResolvedValue({
			key: "auto_approve_reader_comments",
			value: "false",
		});
		mockListBlockRules.mockResolvedValue({
			items: [{ id: 3, kind: "keyword", value: "casino", created_at: null }],
			total: 1,
		});
		mockDeleteBlockRule.mockRejectedValue({ status: 500, data: {} });
		const wrapper = await mountPage();
		await flushPromises();

		await wrapper.find("ul").find("button").trigger("click");
		await flushPromises();

		expect(wrapper.text()).toContain("删除规则失败，请重试。");
		expect(wrapper.find("ul").text()).toContain("casino");
	});
});
