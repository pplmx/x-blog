/**
 * Admin Audit Log Page tests: loading/error/empty/populated states, localized
 * action descriptions, filters, and pagination.
 */
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { mountWithSuspense } from "./helpers.ts";

const { mockUseAdminAuditLogs, mockGetParams, mockExportAuditLogs } = vi.hoisted(() => ({
	mockUseAdminAuditLogs: vi.fn(),
	mockGetParams: vi.fn(),
	mockExportAuditLogs: vi.fn(),
}));

vi.mock("~~/api/admin/audit", () => ({
	AUDIT_ACTIONS: ["backup.restore", "media.delete", "admin_user.role_change"],
	useAdminAuditLogs: mockUseAdminAuditLogs,
	exportAdminAuditLogs: mockExportAuditLogs,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const mockEntries = [
	{
		id: 2,
		created_at: "2026-12-16T05:00:00",
		actor_id: 7,
		actor_role: "superuser",
		action: "backup.restore",
		target_summary: "content snapshot restore (posts +1, pages +0)",
		metadata: { counts: { posts_created: 1 } },
	},
	{
		id: 1,
		created_at: "2026-12-15T03:00:00",
		actor_id: 4,
		actor_role: "editor",
		action: "media.delete",
		target_summary: "/static/uploads/2026/12/11111111-2222-4333-8444-555555555555.png",
		metadata: { filename: "11111111-2222-4333-8444-555555555555.png" },
	},
];

function mockFetchResult(data: unknown, options: { pending?: boolean; error?: unknown } = {}) {
	return {
		data: ref(data),
		pending: ref(options.pending ?? false),
		error: ref(options.error ?? null),
		refresh: vi.fn(),
	};
}

function setAuditMock(data: unknown, options: { pending?: boolean; error?: unknown } = {}) {
	const state = mockFetchResult(data, options);
	mockGetParams.mockReturnValue({ page: 1, limit: 20 });
	mockUseAdminAuditLogs.mockImplementation((getter: () => unknown) => {
		mockGetParams.mockImplementation(getter);
		return state;
	});
	return state;
}

async function loadPage() {
	const { default: AuditPage } = await import("@/pages/admin/audit.vue");
	return AuditPage;
}

describe("Admin Audit Log Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
	});

	describe("Loading state", () => {
		it("renders the loading message", async () => {
			setAuditMock(null, { pending: true });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("正在加载审计日志");
		});
	});

	describe("Error state", () => {
		it("renders the localized failure and retries", async () => {
			const state = setAuditMock(null, { error: { message: "Fetch error" } });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("审计日志加载失败，请重试。");
			expect(wrapper.text()).not.toContain("Fetch error");
			expect(wrapper.text()).not.toContain("没有符合条件的审计事件。");
			const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
			expect(retry).toBeDefined();
			await retry?.trigger("click");
			await flushPromises();
			expect(state.refresh).toHaveBeenCalledTimes(1);
		});
	});

	describe("Empty state", () => {
		it("renders the empty state", async () => {
			setAuditMock({
				items: [],
				pagination: { total: 0, page: 1, limit: 20, total_pages: 0 },
			});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("没有符合条件的审计事件。");
		});
	});

	describe("Populated state and filters", () => {
		it("renders localized action descriptions, actor, target, metadata and total", async () => {
			setAuditMock({
				items: mockEntries,
				pagination: { total: 2, page: 1, limit: 20, total_pages: 1 },
			});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const text = wrapper.text();
			expect(text).toContain("恢复了内容备份");
			expect(text).toContain("backup.restore");
			expect(text).toContain("删除了媒体文件");
			expect(text).toContain("#7");
			expect(text).toContain("超级管理员");
			expect(text).toContain("#4");
			expect(text).toContain("(编辑)");
			expect(text).toContain("content snapshot restore (posts +1, pages +0)");
			expect(text).toContain("posts_created");
			expect(text).toContain("共 2 条事件");
		});

		it("updates the query params from action, actor, date filters and reset", async () => {
			setAuditMock({
				items: mockEntries,
				pagination: { total: 2, page: 1, limit: 20, total_pages: 1 },
			});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("#audit-action-filter").setValue("media.delete");
			await wrapper.find("#audit-target-filter").setValue("privacy");
			await wrapper.find("#audit-actor-filter").setValue("7");
			await wrapper.find("#audit-date-from").setValue("2026-12-01");
			await wrapper.find("#audit-date-to").setValue("2026-12-16");
			expect(mockGetParams()).toMatchObject({
				page: 1,
				limit: 20,
				action: "media.delete",
				target: "privacy",
				actor_id: 7,
				date_from: "2026-12-01",
				date_to: "2026-12-16",
			});

			const reset = wrapper.findAll("button").find((b) => b.text().includes("重置筛选"));
			expect(reset).toBeDefined();
			await reset?.trigger("click");
			expect(mockGetParams()).toEqual({
				page: 1,
				limit: 20,
				action: undefined,
				target: undefined,
				actor_id: undefined,
				date_from: undefined,
				date_to: undefined,
			});
		});

		it("exports active filters as JSON and reports truncation", async () => {
			setAuditMock({
				items: mockEntries,
				pagination: { total: 45, page: 1, limit: 20, total_pages: 3 },
			});
			mockExportAuditLogs.mockResolvedValue({
				schema_version: "xblog.audit-log-export.v1",
				exported_at: "2026-12-16T06:00:00",
				filters: {
					action: "media.delete",
					target: "privacy",
					actor_id: 7,
					date_from: "2026-12-01",
					date_to: "2026-12-16",
				},
				total: 5005,
				returned: 5000,
				truncated: true,
				items: mockEntries,
			});
			const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:audit");
			const revokeObjectURL = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
			vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper.find("#audit-action-filter").setValue("media.delete");
			await wrapper.find("#audit-target-filter").setValue("privacy");
			await wrapper.find("#audit-actor-filter").setValue("7");
			await wrapper.find("#audit-date-from").setValue("2026-12-01");
			await wrapper.find("#audit-date-to").setValue("2026-12-16");
			await wrapper.find('[data-testid="audit-export"]').trigger("click");
			await flushPromises();
			expect(mockExportAuditLogs).toHaveBeenCalledWith({
				action: "media.delete",
				target: "privacy",
				actor_id: 7,
				date_from: "2026-12-01",
				date_to: "2026-12-16",
			});
			expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
			expect(revokeObjectURL).toHaveBeenCalledWith("blob:audit");
			expect(wrapper.find('[data-testid="audit-export-notice"]').text()).toContain(
				"已导出 5000 / 5005 条事件",
			);
		});

		it("surfaces export failures inline", async () => {
			setAuditMock({
				items: mockEntries,
				pagination: { total: 2, page: 1, limit: 20, total_pages: 1 },
			});
			mockExportAuditLogs.mockRejectedValue({ status: 500 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper.find('[data-testid="audit-export"]').trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="audit-export-error"]').text()).toContain(
				"导出审计日志失败，请重试。",
			);
		});

		it("paginates to the next page and resets paging when a filter changes", async () => {
			setAuditMock({
				items: mockEntries,
				pagination: { total: 45, page: 1, limit: 20, total_pages: 3 },
			});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const next = wrapper.findAll("button").find((b) => b.text().includes("下一页"));
			expect(next).toBeDefined();
			await next?.trigger("click");
			expect(mockGetParams().page).toBe(2);

			await wrapper.find("#audit-action-filter").setValue("backup.restore");
			expect(mockGetParams()).toMatchObject({ page: 1, action: "backup.restore" });
		});
	});
});
