/**
 * Admin Post Templates Page Tests
 *
 * Covers loading/error/empty states, create/update validation + payloads,
 * duplicate-name error surfacing, inline edit, and delete confirmation.
 */

import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import TemplatesPage from "@/pages/admin/templates.vue";
import { mountWithSuspense } from "./helpers.ts";

const {
	mockFetchTemplates,
	mockCreateTemplate,
	mockUpdateTemplate,
	mockDeleteTemplate,
	mockFetchCategories,
	mockFetchTags,
	mockFetchSeries,
} = vi.hoisted(() => ({
	mockFetchTemplates: vi.fn(),
	mockCreateTemplate: vi.fn(),
	mockUpdateTemplate: vi.fn(),
	mockDeleteTemplate: vi.fn(),
	mockFetchCategories: vi.fn(),
	mockFetchTags: vi.fn(),
	mockFetchSeries: vi.fn(),
}));

vi.mock("~~/api/admin/templates", () => ({
	useAdminPostTemplates: mockFetchTemplates,
	createAdminPostTemplate: mockCreateTemplate,
	updateAdminPostTemplate: mockUpdateTemplate,
	deleteAdminPostTemplate: mockDeleteTemplate,
}));
vi.mock("~~/api/admin/taxonomy", () => ({
	useAdminCategories: mockFetchCategories,
	useAdminTags: mockFetchTags,
}));
vi.mock("~~/api/admin/series", () => ({
	useAdminSeries: mockFetchSeries,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const originalConfirm = window.confirm;

const mockTemplates = [
	{
		id: 1,
		name: "Weekly digest",
		description: "Recurring roundup",
		title: "Weekly digest",
		slug: "weekly-digest",
		body: "## Highlights\n\n- ",
		category_name: "AI",
		tags: ["python"],
		series_slug: "deep-dive",
		created_at: "2026-01-01T00:00:00",
		updated_at: "2026-01-01T00:00:00",
	},
	{
		id: 2,
		name: "Release notes",
		description: null,
		title: null,
		slug: null,
		body: "Write release notes",
		category_name: null,
		tags: [],
		series_slug: null,
		created_at: "2026-01-01T00:00:00",
		updated_at: "2026-01-01T00:00:00",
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

function setupAux(data: unknown = []) {
	mockFetchCategories.mockReturnValue(mockFetchResult(data));
	mockFetchTags.mockReturnValue(mockFetchResult(data));
	mockFetchSeries.mockReturnValue(mockFetchResult(data));
}

describe("Admin Templates Page", () => {
	beforeEach(() => {
		setupAux();
		mockCreateTemplate.mockResolvedValue(mockTemplates[0]);
		mockUpdateTemplate.mockResolvedValue(mockTemplates[0]);
		mockDeleteTemplate.mockResolvedValue(undefined);
	});

	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
		window.confirm = originalConfirm;
	});

	describe("List states", () => {
		it("renders loading message when templates are pending", async () => {
			const state = mockFetchResult(null, { pending: true });
			mockFetchTemplates.mockReturnValue(state);
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("正在加载模板");
		});

		it("renders load failed state with retry", async () => {
			const state = mockFetchResult(null, { error: { message: "boom" } });
			mockFetchTemplates.mockReturnValue(state);
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("加载模板失败");
			expect(wrapper.text()).not.toContain("还没有任何模板");
			const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
			expect(retry).toBeDefined();
			await retry?.trigger("click");
			await flushPromises();
			expect(state.refresh).toHaveBeenCalledTimes(1);
		});

		it("renders empty state", async () => {
			mockFetchTemplates.mockReturnValue(mockFetchResult([]));
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("还没有任何模板");
		});

		it("renders templates with metadata", async () => {
			mockFetchTemplates.mockReturnValue(mockFetchResult(mockTemplates));
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.findAll('[data-testid="template-row"]')).toHaveLength(2);
			expect(wrapper.text()).toContain("Weekly digest");
			expect(wrapper.text()).toContain("Recurring roundup");
			expect(wrapper.text()).toContain("#python");
			expect(wrapper.text()).toContain("仅正文");
		});
	});

	describe("Create", () => {
		beforeEach(() => {
			mockFetchTemplates.mockReturnValue(mockFetchResult(mockTemplates));
		});

		it("creates a template with all fields and clears the form", async () => {
			mockFetchCategories.mockReturnValue(mockFetchResult([{ id: 1, name: "AI", post_count: 0 }]));
			mockFetchTags.mockReturnValue(
				mockFetchResult([
					{ id: 1, name: "python", post_count: 0 },
					{ id: 2, name: "nuxt", post_count: 0 },
				]),
			);
			mockFetchSeries.mockReturnValue(
				mockFetchResult([{ id: 1, title: "Deep dive", slug: "deep-dive", post_count: 0 }]),
			);
			const state = mockFetchResult(mockTemplates);
			mockFetchTemplates.mockReturnValue(state);
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("#template-name").setValue("  Weekly digest  ");
			await wrapper.find("#template-description").setValue("Recurring roundup");
			await wrapper.find("#template-title").setValue("Weekly digest");
			await wrapper.find("#template-slug").setValue("weekly-digest");
			await wrapper.find("#template-category").setValue("AI");
			await wrapper.find("#template-series").setValue("deep-dive");
			await wrapper.findAll('input[type="checkbox"]')[0]!.setValue(true);
			await wrapper.find("#template-body").setValue("## Highlights\n\n- ");

			await wrapper.find("form").trigger("submit");
			await flushPromises();

			expect(mockCreateTemplate).toHaveBeenCalledWith({
				name: "Weekly digest",
				description: "Recurring roundup",
				title: "Weekly digest",
				slug: "weekly-digest",
				body: "## Highlights\n\n- ",
				category_name: "AI",
				tags: ["python"],
				series_slug: "deep-dive",
			});
			expect(state.refresh).toHaveBeenCalledTimes(1);
			expect((wrapper.find("#template-name").element as HTMLInputElement).value).toBe("");
		});

		it("requires a name and body before calling the API", async () => {
			mockFetchTemplates.mockReturnValue(mockFetchResult([]));
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("form").trigger("submit");
			await flushPromises();
			expect(mockCreateTemplate).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("请输入模板名称");

			await wrapper.find("#template-name").setValue("Bodyless");
			await wrapper.find("form").trigger("submit");
			await flushPromises();
			expect(mockCreateTemplate).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("请输入模板正文");
		});

		it("surfaces duplicate-name conflicts with localized copy", async () => {
			mockFetchTemplates.mockReturnValue(mockFetchResult([]));
			mockCreateTemplate.mockRejectedValue({ status: 409 });
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("#template-name").setValue("Duplicate");
			await wrapper.find("#template-body").setValue("# body");
			await wrapper.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.find('[role="alert"]').text()).toContain("已存在同名模板");
		});

		it("surfaces backend validation errors from the envelope", async () => {
			mockFetchTemplates.mockReturnValue(mockFetchResult([]));
			mockCreateTemplate.mockRejectedValue({
				status: 422,
				data: { error: { message: "Category 'Gone' not found" } },
			});
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("#template-name").setValue("Broken");
			await wrapper.find("#template-body").setValue("# body");
			await wrapper.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.find('[role="alert"]').text()).toContain("Category 'Gone' not found");
		});
	});

	describe("Edit and delete", () => {
		beforeEach(() => {
			mockFetchTemplates.mockReturnValue(mockFetchResult(mockTemplates));
		});

		it("edits a template and cancels cleanly", async () => {
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			const editButtons = wrapper.findAll('[data-testid="template-edit"]');
			await editButtons[0]!.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("编辑模板");
			expect((wrapper.find("#template-name").element as HTMLInputElement).value).toBe(
				"Weekly digest",
			);

			await wrapper.find("#template-name").setValue("Weekly digest v2");
			await wrapper.find("form").trigger("submit");
			await flushPromises();
			expect(mockUpdateTemplate).toHaveBeenCalledWith(
				1,
				expect.objectContaining({ name: "Weekly digest v2" }),
			);

			await editButtons[1]!.trigger("click");
			await flushPromises();
			const cancel = wrapper.findAll("button").find((b) => b.text().trim() === "取消");
			await cancel?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("新建模板");
			expect((wrapper.find("#template-name").element as HTMLInputElement).value).toBe("");
		});

		it("asks for confirmation before deleting", async () => {
			const confirmMock = vi.fn(() => false);
			window.confirm = confirmMock;
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.findAll('[data-testid="template-delete"]')[0]!.trigger("click");
			await flushPromises();
			expect(confirmMock).toHaveBeenCalledWith("确定要删除这个模板吗？");
			expect(mockDeleteTemplate).not.toHaveBeenCalled();

			confirmMock.mockReturnValue(true);
			await wrapper.findAll('[data-testid="template-delete"]')[0]!.trigger("click");
			await flushPromises();
			expect(mockDeleteTemplate).toHaveBeenCalledWith(1);
		});

		it("surfaces delete failures and resets the editing state when deleting the edited row", async () => {
			window.confirm = vi.fn(() => true);
			mockDeleteTemplate.mockRejectedValueOnce({ status: 500 });
			const state = mockFetchResult(mockTemplates);
			mockFetchTemplates.mockReturnValue(state);
			const Page = TemplatesPage;
			const wrapper = await mountWithSuspense(Page);

			await wrapper.findAll('[data-testid="template-edit"]')[0]!.trigger("click");
			await wrapper.findAll('[data-testid="template-delete"]')[0]!.trigger("click");
			await flushPromises();
			expect(wrapper.find('[role="alert"]').text()).toContain("操作失败");

			await wrapper.findAll('[data-testid="template-delete"]')[0]!.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("新建模板");
			expect(state.refresh).toHaveBeenCalledTimes(1);
		});
	});
});
