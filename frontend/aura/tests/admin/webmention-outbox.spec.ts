/** Admin Webmention outbox page: explicit send gate, history, retries. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";

const {
	mockGetOutbox,
	mockSendWebmention,
	mockResendWebmentions,
	mockRetryFailedWebmentions,
	mockDeleteNotices,
	mockGetCandidates,
	mockDeleteWebmention,
	state,
} = vi.hoisted(() => ({
	mockGetOutbox: vi.fn(),
	mockSendWebmention: vi.fn(),
	mockResendWebmentions: vi.fn(),
	mockRetryFailedWebmentions: vi.fn(),
	mockDeleteNotices: vi.fn(),
	mockGetCandidates: vi.fn(),
	mockDeleteWebmention: vi.fn(),
	state: { enabled: true },
}));

vi.mock("~~/api/admin/webmentionOutbox", () => ({
	getAdminWebmentionOutbox: (...args: unknown[]) => mockGetOutbox(...args),
	getAdminWebmentionCandidates: (...args: unknown[]) => mockGetCandidates(...args),
	sendAdminWebmention: (...args: unknown[]) => mockSendWebmention(...args),
	sendAdminWebmentionDeleteNotices: (...args: unknown[]) => mockDeleteNotices(...args),
	resendAdminWebmentions: (...args: unknown[]) => mockResendWebmentions(...args),
	retryFailedAdminWebmentions: (...args: unknown[]) => mockRetryFailedWebmentions(...args),
	deleteAdminWebmention: (...args: unknown[]) => mockDeleteWebmention(...args),
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { webmentionOutboxEnabled: state.enabled ? "1" : "" },
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

import OutboxPage from "@/pages/admin/webmention-outbox.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: { props: ["to"], template: '<a :href="to"><slot /></a>' },
};

const failedRow = {
	id: 5,
	post_id: 3,
	post_slug: "hello-world",
	post_title: "Hello World",
	source_url: "https://blog.example/posts/hello-world",
	target_url: "https://target.example/article",
	endpoint_url: "https://target.example/wm",
	status: "failed",
	attempts: 1,
	response_status: null,
	last_error: "endpoint_rejected_410",
	last_attempt_at: "2026-12-19T10:00:00Z",
	created_at: "2026-12-19T10:00:00Z",
	updated_at: "2026-12-19T10:00:00Z",
};

const sentRow = {
	...failedRow,
	id: 6,
	status: "sent",
	attempts: 2,
	response_status: 202,
	last_error: null,
};

const response = (items: unknown[], total = items.length, total_pages = 1) => ({
	items,
	total,
	page: 1,
	limit: 20,
	total_pages,
});

async function fillForm(wrapper: ReturnType<typeof mount>) {
	await wrapper.find('[data-testid="outbox-post-id"]').setValue("3");
	await wrapper.find('[data-testid="outbox-target"]').setValue("https://target.example/article");
	await wrapper.find('input[type="checkbox"]').setValue(true);
}

describe("admin Webmention outbox page", () => {
	afterEach(() => {
		vi.clearAllMocks();
		state.enabled = true;
		mockGetOutbox.mockResolvedValue(response([sentRow]));
		mockSendWebmention.mockResolvedValue(sentRow);
		mockResendWebmentions.mockResolvedValue({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 0,
			sent: 0,
			failed: 0,
			items: [],
		});
		mockRetryFailedWebmentions.mockResolvedValue({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 0,
			sent: 0,
			failed: 0,
			items: [],
		});
		mockGetCandidates.mockResolvedValue({
			post_id: 3,
			post_slug: "hello-world",
			items: [],
		});
		mockDeleteWebmention.mockResolvedValue(undefined);
		mockDeleteNotices.mockResolvedValue({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 0,
			sent: 0,
			failed: 0,
			items: [],
		});
	});

	it("shows the disabled notice without fetching when off", async () => {
		state.enabled = false;
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("Webmention 发送未开启");
		expect(mockGetOutbox).not.toHaveBeenCalled();
	});

	it("requires explicit confirmation and valid inputs before sending", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		await wrapper.find('[data-testid="outbox-post-id"]').setValue("0");
		await wrapper.find('[data-testid="outbox-target"]').setValue("ftp://target.example/x");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("请输入有效的文章 ID。");
		expect(mockSendWebmention).not.toHaveBeenCalled();

		await wrapper.find('[data-testid="outbox-post-id"]').setValue("3");
		await wrapper.find('[data-testid="outbox-target"]').setValue("https://target.example/article");
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("请先勾选确认发送。");
		expect(mockSendWebmention).not.toHaveBeenCalled();
	});

	it("sends once confirmed, reports success, clears the form and reloads", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		await fillForm(wrapper);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(mockSendWebmention).toHaveBeenCalledWith(3, "https://target.example/article");
		expect(wrapper.text()).toContain("Webmention 已发送（响应 202）。");
		expect((wrapper.find('[data-testid="outbox-post-id"]').element as HTMLInputElement).value).toBe(
			"",
		);
		expect((wrapper.find('input[type="checkbox"]').element as HTMLInputElement).checked).toBe(
			false,
		);
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "all", page: 1, limit: 20 });
	});

	it("renders failed history, reports delivery failure and retries the same target", async () => {
		mockGetOutbox.mockResolvedValue(response([failedRow]));
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("Hello World");
		expect(wrapper.text()).toContain("endpoint_rejected_410");
		expect(wrapper.text()).toContain("失败");

		mockSendWebmention.mockResolvedValueOnce({ ...failedRow, attempts: 2 });
		await wrapper
			.findAll("button")
			.find((b) => b.text() === "重试")!
			.trigger("click");
		await flushPromises();
		expect(mockSendWebmention).toHaveBeenCalledWith(3, "https://target.example/article");
		expect(wrapper.text()).toContain("发送失败：endpoint_rejected_410");
	});

	it("scans post links and fills the target from a candidate", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		mockGetCandidates.mockResolvedValueOnce({
			post_id: 3,
			post_slug: "hello-world",
			items: [
				{ target_url: "https://one.example/a", outbox_status: "sent", attempts: 2 },
				{ target_url: "https://two.example/b", outbox_status: null, attempts: 0 },
			],
		});
		await wrapper.find('[data-testid="outbox-post-id"]').setValue("3");
		await wrapper.find('[data-testid="candidates-load"]').trigger("click");
		await flushPromises();
		expect(mockGetCandidates).toHaveBeenCalledWith(3);
		expect(wrapper.text()).toContain("文章「hello-world」发现 2 个外部链接");
		expect(wrapper.text()).toContain("已发送 · 2");
		const candidates = wrapper.findAll('[data-testid="candidate-target"]');
		expect(candidates).toHaveLength(2);
		await candidates[1]!.trigger("click");
		expect((wrapper.find('[data-testid="outbox-target"]').element as HTMLInputElement).value).toBe(
			"https://two.example/b",
		);

		mockGetCandidates.mockResolvedValueOnce({
			post_id: 3,
			post_slug: "hello-world",
			items: [],
		});
		await wrapper.find('[data-testid="candidates-load"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="candidates-empty"]').exists()).toBe(true);

		mockGetCandidates.mockRejectedValueOnce({ status: 500 });
		await wrapper.find('[data-testid="candidates-load"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="candidates-error"]').text()).toContain(
			"扫描文章外链失败，请重试。",
		);
	});

	it("filters history by post id and resets paging", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		const filter = wrapper.find('[data-testid="outbox-filter-post"]');
		await filter.setValue("3");
		await filter.trigger("change");
		await flushPromises();
		expect(mockGetOutbox).toHaveBeenLastCalledWith({
			status: "all",
			page: 1,
			limit: 20,
			post_id: 3,
		});

		await filter.setValue("0");
		await filter.trigger("change");
		await flushPromises();
		expect(mockGetOutbox).toHaveBeenLastCalledWith({
			status: "all",
			page: 1,
			limit: 20,
		});
	});

	it("sends deletion notices only after confirmation", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		const form = wrapper.find('[data-testid="delete-notices-form"]');
		await wrapper.find('[data-testid="delete-notices-post-id"]').setValue("3");
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("请先勾选确认发送删除通知。");
		expect(mockDeleteNotices).not.toHaveBeenCalled();

		await wrapper.find('[data-testid="delete-notices-confirm"]').setValue(true);
		mockDeleteNotices.mockResolvedValueOnce({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 1,
			sent: 1,
			failed: 0,
			items: [sentRow],
		});
		await form.trigger("submit");
		await flushPromises();
		expect(mockDeleteNotices).toHaveBeenCalledWith(3);
		expect(wrapper.text()).toContain("已发送删除通知：成功 1，失败 0。");
		expect(
			(wrapper.find('[data-testid="delete-notices-post-id"]').element as HTMLInputElement).value,
		).toBe("");
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "all", page: 1, limit: 20 });

		await wrapper.find('[data-testid="delete-notices-post-id"]').setValue("3");
		await wrapper.find('[data-testid="delete-notices-confirm"]').setValue(true);
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("该文章没有可通知删除的已发送目标。");
	});

	it("re-notifies previously sent targets only after confirmation", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		const form = wrapper.find('[data-testid="resend-form"]');
		await wrapper.find('[data-testid="resend-post-id"]').setValue("3");
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("请先勾选确认重新通知。");
		expect(mockResendWebmentions).not.toHaveBeenCalled();

		await wrapper.find('[data-testid="resend-confirm"]').setValue(true);
		mockResendWebmentions.mockResolvedValue({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 0,
			sent: 0,
			failed: 0,
			items: [],
		});
		mockResendWebmentions.mockResolvedValueOnce({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 2,
			sent: 1,
			failed: 1,
			items: [sentRow, failedRow],
		});
		await form.trigger("submit");
		await flushPromises();
		expect(mockResendWebmentions).toHaveBeenCalledWith(3);
		expect(wrapper.text()).toContain("已重新发送：成功 1，失败 1。");
		expect((wrapper.find('[data-testid="resend-post-id"]').element as HTMLInputElement).value).toBe(
			"",
		);
		expect(
			(wrapper.find('[data-testid="resend-confirm"]').element as HTMLInputElement).checked,
		).toBe(false);
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "all", page: 1, limit: 20 });

		await wrapper.find('[data-testid="resend-post-id"]').setValue("3");
		await wrapper.find('[data-testid="resend-confirm"]').setValue(true);
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("该文章没有可重新通知的已发送目标。");
	});

	it("bulk retries failed targets only after confirmation", async () => {
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		const form = wrapper.find('[data-testid="retry-failed-form"]');
		await wrapper.find('[data-testid="retry-failed-post-id"]').setValue("3");
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("请先勾选确认重试。");
		expect(mockRetryFailedWebmentions).not.toHaveBeenCalled();

		await wrapper.find('[data-testid="retry-failed-confirm"]').setValue(true);
		mockRetryFailedWebmentions.mockResolvedValueOnce({
			post_id: 3,
			post_slug: "hello-world",
			attempted: 2,
			sent: 1,
			failed: 1,
			items: [sentRow, failedRow],
		});
		await form.trigger("submit");
		await flushPromises();
		expect(mockRetryFailedWebmentions).toHaveBeenCalledWith(3);
		expect(wrapper.text()).toContain("已重试失败目标：成功 1，失败 1。");
		expect(
			(wrapper.find('[data-testid="retry-failed-post-id"]').element as HTMLInputElement).value,
		).toBe("");
		expect(
			(wrapper.find('[data-testid="retry-failed-confirm"]').element as HTMLInputElement).checked,
		).toBe(false);
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "all", page: 1, limit: 20 });

		await wrapper.find('[data-testid="retry-failed-post-id"]').setValue("3");
		await wrapper.find('[data-testid="retry-failed-confirm"]').setValue(true);
		await form.trigger("submit");
		await flushPromises();
		expect(wrapper.text()).toContain("该文章没有可重试的失败目标。");
	});

	it("removes a history row only after confirmation and reloads", async () => {
		const confirmMock = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
		vi.stubGlobal("confirm", confirmMock);
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		const remove = wrapper.find('[data-testid="outbox-remove"]');
		await remove.trigger("click");
		await flushPromises();
		expect(mockDeleteWebmention).not.toHaveBeenCalled();
		await remove.trigger("click");
		await flushPromises();
		expect(mockDeleteWebmention).toHaveBeenCalledWith(sentRow.id);
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "all", page: 1, limit: 20 });
		expect(wrapper.text()).toContain("已移除 Webmention 发送记录。");
		expect(confirmMock).toHaveBeenCalledTimes(2);
	});

	it("surfaces API errors and supports status filters plus paging", async () => {
		mockGetOutbox.mockResolvedValue(response([sentRow], 45, 3));
		const wrapper = mount(OutboxPage, { global: { stubs } });
		await flushPromises();
		await wrapper
			.findAll("button")
			.find((b) => b.text() === "失败")!
			.trigger("click");
		await flushPromises();
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "failed", page: 1, limit: 20 });
		await wrapper
			.findAll("button")
			.find((b) => b.text() === "下一页")!
			.trigger("click");
		await flushPromises();
		expect(mockGetOutbox).toHaveBeenLastCalledWith({ status: "failed", page: 2, limit: 20 });

		mockSendWebmention.mockRejectedValueOnce({
			status: 400,
			data: { error: { message: "invalid_target" } },
		});
		await fillForm(wrapper);
		await wrapper.find("form").trigger("submit");
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("invalid_target");
	});
});
