import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { mountWithSuspense, stubNuxtGlobals } from "./helpers.ts";

const {
	mockUseAdminRedirects,
	mockGetParams,
	mockCreateAdminRedirect,
	mockUpdateAdminRedirect,
	mockToggleAdminRedirect,
	mockDeleteAdminRedirect,
} = vi.hoisted(() => ({
	mockUseAdminRedirects: vi.fn(),
	mockGetParams: vi.fn(),
	mockCreateAdminRedirect: vi.fn(),
	mockUpdateAdminRedirect: vi.fn(),
	mockToggleAdminRedirect: vi.fn(),
	mockDeleteAdminRedirect: vi.fn(),
}));

vi.mock("~~/api/admin/redirects", () => ({
	useAdminRedirects: mockUseAdminRedirects,
	createAdminRedirect: mockCreateAdminRedirect,
	updateAdminRedirect: mockUpdateAdminRedirect,
	toggleAdminRedirect: mockToggleAdminRedirect,
	deleteAdminRedirect: mockDeleteAdminRedirect,
}));

vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());

const mockRedirects = [
	{
		id: 1,
		kind: "post",
		old_slug: "old-post",
		new_slug: "new-post",
		is_manual: true,
		enabled: true,
		created_at: "2026-12-16T05:00:00",
	},
	{
		id: 2,
		kind: "page",
		old_slug: "old-page",
		new_slug: "live-page",
		is_manual: false,
		enabled: false,
		created_at: null,
	},
];

function setRedirectsMock(
	data: unknown,
	options: { pending?: boolean; error?: unknown; totalPages?: number } = {},
) {
	const state = {
		data: ref(data),
		pending: ref(options.pending ?? false),
		error: ref(options.error ?? null),
		refresh: vi.fn(),
	};
	mockUseAdminRedirects.mockImplementation((getter: () => unknown) => {
		mockGetParams.mockImplementation(getter);
		return state;
	});
	return state;
}

function listing(items: unknown[], total = items.length, totalPages = 1) {
	return {
		items,
		pagination: { total, page: 1, limit: 20, total_pages: totalPages },
	};
}

async function loadPage() {
	const { default: RedirectsPage } = await import("@/pages/admin/redirects.vue");
	return RedirectsPage;
}

describe("Admin Redirects Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
		vi.unstubAllGlobals();
		vi.stubGlobal("definePageMeta", vi.fn());
		stubNuxtGlobals();
		vi.stubGlobal("useHead", vi.fn());
	});

	it("renders the loading state", async () => {
		setRedirectsMock(null, { pending: true });
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);
		expect(wrapper.text()).toContain("正在加载重定向");
	});

	it("renders a localized load error and retries", async () => {
		const state = setRedirectsMock(null, { error: new Error("Fetch error") });
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);
		expect(wrapper.text()).toContain("加载重定向列表失败");
		expect(wrapper.text()).not.toContain("Fetch error");
		const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
		expect(retry).toBeDefined();
		await retry?.trigger("click");
		await flushPromises();
		expect(state.refresh).toHaveBeenCalledTimes(1);
	});

	it("renders the empty state", async () => {
		setRedirectsMock(listing([]));
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);
		expect(wrapper.text()).toContain("没有符合条件的 Slug 重定向");
	});

	it("lists manual and automatic rows with kind/origin/status badges", async () => {
		setRedirectsMock(listing(mockRedirects));
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);
		const rows = wrapper.findAll("tbody tr");
		expect(rows).toHaveLength(2);
		expect(rows[0].text()).toContain("文章");
		expect(rows[0].text()).toContain("old-post");
		expect(rows[0].text()).toContain("new-post");
		expect(rows[0].text()).toContain("手动");
		expect(rows[0].text()).toContain("已启用");
		expect(rows[1].text()).toContain("页面");
		expect(rows[1].text()).toContain("自动");
		expect(rows[1].text()).toContain("已禁用");
		expect(wrapper.text()).toContain("共 2 条重定向");
	});

	it("debounces text filters and resets params and paging", async () => {
		vi.useFakeTimers();
		try {
			setRedirectsMock(listing(mockRedirects, 45, 3));
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const next = wrapper.findAll("button").find((b) => b.text() === "下一页");
			await next?.trigger("click");
			expect(mockGetParams().page).toBe(2);

			await wrapper.find("#redirect-search").setValue("old");
			expect(mockGetParams()).toMatchObject({ page: 2, q: undefined });
			vi.advanceTimersByTime(300);
			expect(mockGetParams()).toMatchObject({ page: 1, q: "old" });
			await wrapper.find("#redirect-target-filter").setValue("new-post");
			vi.advanceTimersByTime(300);
			expect(mockGetParams()).toMatchObject({ page: 1, target: "new-post" });
			await wrapper.find("#redirect-kind-filter").setValue("post");
			expect(mockGetParams()).toMatchObject({ page: 1, kind: "post" });
			await wrapper.find("#redirect-status-filter").setValue("disabled");
			expect(mockGetParams()).toMatchObject({ page: 1, enabled: false });
			await wrapper.find("#redirect-origin-filter").setValue("manual");
			expect(mockGetParams()).toMatchObject({ page: 1, is_manual: true });

			const reset = wrapper.findAll("button").find((b) => b.text().includes("重置筛选"));
			expect(reset).toBeDefined();
			await reset?.trigger("click");
			expect(mockGetParams()).toEqual({
				page: 1,
				limit: 20,
				q: undefined,
				target: undefined,
				kind: undefined,
				enabled: undefined,
				is_manual: undefined,
			});

			// A pending debounce must be cancelled by reset (no late q).
			await wrapper.find("#redirect-search").setValue("stale");
			await reset?.trigger("click");
			vi.advanceTimersByTime(400);
			expect(mockGetParams().q).toBeUndefined();
		} finally {
			vi.useRealTimers();
		}
	});

	it("clamps back to page 1 after deleting the last row of the final page", async () => {
		vi.stubGlobal("confirm", () => true);
		mockDeleteAdminRedirect.mockResolvedValue(undefined);
		const state = setRedirectsMock(listing(mockRedirects, 21, 2));
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		const next = wrapper.findAll("button").find((b) => b.text() === "下一页");
		await next?.trigger("click");
		expect(mockGetParams().page).toBe(2);

		// The refresh after deletion returns the final real page (total_pages=1).
		state.data.value = listing(mockRedirects.slice(0, 1), 20, 1);
		const del = wrapper.findAll("button").find((b) => b.text() === "删除");
		await del?.trigger("click");
		await flushPromises();

		expect(mockDeleteAdminRedirect).toHaveBeenCalled();
		expect(state.refresh).toHaveBeenCalled();
		expect(mockGetParams().page).toBe(1);
	});

	it("creates a manual redirect", async () => {
		const state = setRedirectsMock(listing(mockRedirects));
		mockCreateAdminRedirect.mockResolvedValue(mockRedirects[0]);
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		await wrapper.find("#redirect-create-kind").setValue("page");
		await wrapper.find("#redirect-create-old").setValue("very-old");
		await wrapper.find("#redirect-create-new").setValue("live-page");
		await wrapper.find("form").trigger("submit");
		await flushPromises();

		expect(mockCreateAdminRedirect).toHaveBeenCalledWith({
			kind: "page",
			old_slug: "very-old",
			new_slug: "live-page",
			enabled: true,
		});
		expect(state.refresh).toHaveBeenCalledTimes(1);
	});

	it("edits an existing redirect inline", async () => {
		const state = setRedirectsMock(listing(mockRedirects));
		mockUpdateAdminRedirect.mockResolvedValue({ ...mockRedirects[0], new_slug: "edited-post" });
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		const edit = wrapper.findAll("button").find((b) => b.text() === "编辑");
		await edit?.trigger("click");
		await flushPromises();
		const newInput = wrapper.find('[data-testid="redirect-edit-new"]');
		expect((newInput.element as HTMLInputElement).value).toBe("new-post");
		await newInput.setValue("edited-post");
		const save = wrapper.findAll("button").find((b) => b.text() === "保存");
		await save?.trigger("click");
		await flushPromises();

		expect(mockUpdateAdminRedirect).toHaveBeenCalledWith(1, {
			kind: "post",
			old_slug: "old-post",
			new_slug: "edited-post",
			enabled: true,
		});
		expect(state.refresh).toHaveBeenCalledTimes(1);
	});

	it("toggles a redirect after confirmation", async () => {
		const state = setRedirectsMock(listing(mockRedirects));
		vi.stubGlobal(
			"confirm",
			vi.fn(() => true),
		);
		mockToggleAdminRedirect.mockResolvedValue({ ...mockRedirects[0], enabled: false });
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		const disable = wrapper.findAll("button").find((b) => b.text() === "禁用");
		await disable?.trigger("click");
		await flushPromises();

		expect(mockToggleAdminRedirect).toHaveBeenCalledWith(1);
		expect(state.refresh).toHaveBeenCalledTimes(1);

		vi.stubGlobal(
			"confirm",
			vi.fn(() => false),
		);
		const enable = wrapper.findAll("button").find((b) => b.text() === "启用");
		await enable?.trigger("click");
		await flushPromises();
		expect(mockToggleAdminRedirect).toHaveBeenCalledTimes(1);
	});

	it("deletes a redirect after confirmation and cancels when declined", async () => {
		const state = setRedirectsMock(listing(mockRedirects));
		vi.stubGlobal(
			"confirm",
			vi.fn(() => false),
		);
		mockDeleteAdminRedirect.mockResolvedValue(undefined);
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		const firstDelete = wrapper.findAll("button").find((b) => b.text() === "删除");
		await firstDelete?.trigger("click");
		await flushPromises();
		expect(mockDeleteAdminRedirect).not.toHaveBeenCalled();

		vi.stubGlobal(
			"confirm",
			vi.fn(() => true),
		);
		await firstDelete?.trigger("click");
		await flushPromises();
		expect(mockDeleteAdminRedirect).toHaveBeenCalledWith(1);
		expect(state.refresh).toHaveBeenCalledTimes(1);
	});

	it("surfaces mutation validation errors from the backend envelope", async () => {
		setRedirectsMock(listing(mockRedirects));
		mockCreateAdminRedirect.mockRejectedValue({
			statusCode: 422,
			data: { error: { message: "Redirect loop detected for post slug 'old-post'" } },
		});
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page);

		await wrapper.find("#redirect-create-old").setValue("old-post");
		await wrapper.find("#redirect-create-new").setValue("new-post");
		await wrapper.find("form").trigger("submit");
		await flushPromises();

		expect(wrapper.text()).toContain("Redirect loop detected for post slug 'old-post'");
	});
});
