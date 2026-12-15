import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { resetAdminPostListState } from "~~/composables/adminPostListState";
import { mountWithSuspense } from "./helpers.ts";

const {
	mockFetchAdminPosts,
	mockDeleteAdminPost,
	mockCloneAdminPost,
	mockBatchUpdateStatus,
	mockBatchUpdateTaxonomy,
	mockUseCategories,
	mockUseTags,
} = vi.hoisted(() => ({
	mockFetchAdminPosts: vi.fn(),
	mockDeleteAdminPost: vi.fn(),
	mockCloneAdminPost: vi.fn(),
	mockBatchUpdateStatus: vi.fn(),
	mockBatchUpdateTaxonomy: vi.fn(),
	mockUseCategories: vi.fn(),
	mockUseTags: vi.fn(),
}));

vi.mock("~~/api/admin/posts", () => ({
	useAdminPosts: mockFetchAdminPosts,
	deleteAdminPost: mockDeleteAdminPost,
	cloneAdminPost: mockCloneAdminPost,
	batchUpdateAdminPostStatus: mockBatchUpdateStatus,
	batchUpdateAdminPostTaxonomy: mockBatchUpdateTaxonomy,
}));

vi.mock("~~/api/admin/taxonomy", () => ({
	useAdminCategories: mockUseCategories,
	useAdminTags: mockUseTags,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const originalConfirm = window.confirm;

const mockResponse = {
	items: [
		{
			id: 1,
			title: "First Post",
			slug: "first-post",
			language: "en",
			published: true,
			pinned: false,
			publish_at: null,
			views: 100,
			cover_image: null,
			category: "Tech",
			tags: ["React"],
			created_at: "2024-01-15T10:30:00Z",
			updated_at: "2024-01-15T10:30:00Z",
		},
		{
			id: 2,
			title: "Draft Post",
			slug: "draft-post",
			language: "zh",
			published: false,
			pinned: false,
			publish_at: null,
			views: 0,
			cover_image: null,
			category: "Design",
			tags: [],
			created_at: "2024-02-20T14:00:00Z",
			updated_at: "2024-02-20T14:00:00Z",
		},
		{
			id: 3,
			title: "Scheduled Post",
			slug: "scheduled-post",
			published: true,
			pinned: false,
			publish_at: "2999-08-01T10:00:00Z",
			views: 0,
			cover_image: null,
			category: "Tech",
			tags: [],
			created_at: "2026-07-28T10:00:00Z",
			updated_at: "2026-07-28T10:00:00Z",
		},
		{
			id: 4,
			title: "Draft With Future Date",
			slug: "draft-with-future-date",
			// published=false with a future publish_at is STILL a draft (the
			// backend only treats published=true + future as "scheduled").
			published: false,
			pinned: false,
			publish_at: "2999-01-01T00:00:00Z",
			views: 0,
			cover_image: null,
			category: "Dev",
			tags: [],
			created_at: "2026-07-30T10:00:00Z",
			updated_at: "2026-07-30T10:00:00Z",
		},
	],
	pagination: { total: 4, skip: 0, limit: 20 },
};

function makePost(id: number, overrides: Record<string, unknown> = {}) {
	return {
		id,
		title: `Post ${id}`,
		slug: `post-${id}`,
		language: "zh",
		published: true,
		pinned: false,
		publish_at: null,
		views: 0,
		cover_image: null,
		category: "Tech",
		tags: [],
		created_at: "2024-01-15T10:30:00Z",
		updated_at: "2024-01-15T10:30:00Z",
		...overrides,
	};
}

async function loadPage() {
	const { default: PostsPage } = await import("@/pages/admin/posts/index.vue");
	return PostsPage;
}

describe("Admin Posts Page", () => {
	beforeEach(() => {
		// The list state is a module singleton (round-trip through the editor);
		// a test that searched/filtered/paged must not leak into the next mount.
		resetAdminPostListState();
		mockBatchUpdateTaxonomy.mockReset();
		mockUseCategories.mockReturnValue({
			data: ref([
				{ id: 1, name: "Tech", post_count: 2 },
				{ id: 2, name: "Design", post_count: 1 },
			]),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});
		mockUseTags.mockReturnValue({
			data: ref([
				{ id: 10, name: "Python", post_count: 1 },
				{ id: 11, name: "Rust", post_count: 1 },
			]),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});
	});
	afterEach(() => {
		vi.restoreAllMocks();
		window.confirm = originalConfirm;
	});

	describe("Loading state", () => {
		it("renders loading message when posts are pending", async () => {
			mockFetchAdminPosts.mockReturnValue({
				data: ref(null),
				pending: ref(true),
				error: ref(null),
				refresh: vi.fn(),
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("加载中");
		});
	});

	describe("Error state", () => {
		it("renders the localized load-failed message (never the raw ofetch string)", async () => {
			mockFetchAdminPosts.mockReturnValue({
				data: ref(null),
				pending: ref(false),
				error: ref({ message: "Network error" }),
				refresh: vi.fn(),
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			// Round-445 audit: the load-failure block must not leak error.message
			// (ofetch's technical string) — it shows the localized line instead.
			expect(wrapper.text()).toContain("加载文章列表失败，请重试。");
			expect(wrapper.text()).not.toContain("Network error");
		});
	});

	describe("Empty state", () => {
		it("renders empty state when no posts exist", async () => {
			mockFetchAdminPosts.mockReturnValue({
				data: ref({ items: [], pagination: { total: 0, skip: 0, limit: 20 } }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("暂无文章");
		});

		it("renders a link to create new post in empty state", async () => {
			mockFetchAdminPosts.mockReturnValue({
				data: ref({ items: [], pagination: { total: 0, skip: 0, limit: 20 } }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			const createLink = wrapper.find('a[href="/admin/posts/new"]');
			expect(createLink.exists()).toBe(true);
		});
	});

	describe("Populated state", () => {
		beforeEach(() => {
			mockFetchAdminPosts.mockReturnValue({
				data: ref(mockResponse),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
		});

		afterEach(() => {
			vi.clearAllMocks();
		});

		it("shows each post's content language", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("语言");
			const rows = wrapper.findAll("tbody tr");
			expect(rows[0]?.text()).toContain("English");
			expect(rows[1]?.text()).toContain("中文");
		});

		it("renders the page heading", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("文章管理");
		});

		it("renders the post count", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("4 篇文章");
		});

		it('renders a "new post" link', async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			const createLink = wrapper.find('a[href="/admin/posts/new"]');
			expect(createLink.exists()).toBe(true);
		});

		it("renders post titles in the table", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("First Post");
			expect(wrapper.text()).toContain("Draft Post");
		});

		it("selects a row and bulk publishes it", async () => {
			mockBatchUpdateStatus.mockResolvedValue({ updated: 1, published: 1, drafted: 0 });
			const refresh = vi.fn();
			mockFetchAdminPosts.mockReturnValue({
				data: ref(mockResponse),
				pending: ref(false),
				error: ref(null),
				refresh,
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			expect(wrapper.text()).toContain("已选择 1 篇");

			const publish = wrapper.findAll("button").find((button) => button.text() === "发布");
			await publish?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateStatus).toHaveBeenCalledWith([1], "published");
			expect(refresh).toHaveBeenCalled();
			expect(wrapper.text()).toContain("已发布 1 篇文章");
			expect(wrapper.text()).not.toContain("已选择 1 篇");
		});

		it("selects all rows on the page and bulk drafts them", async () => {
			mockBatchUpdateStatus.mockResolvedValue({ updated: 4, published: 0, drafted: 4 });
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			await wrapper.find('input[aria-label="全选本页"]').setValue(true);
			expect(wrapper.text()).toContain("已选择 4 篇");
			const draft = wrapper.findAll("button").find((button) => button.text() === "转为草稿");
			await draft?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateStatus).toHaveBeenCalledWith([1, 2, 3, 4], "draft");
			expect(wrapper.text()).toContain("已将 4 篇文章转为草稿");
		});

		it("clears the selection when the list filters change", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			expect(wrapper.text()).toContain("已选择 1 篇");

			await wrapper.find('select[name="status-filter"]').setValue("draft");
			await flushPromises();
			expect(wrapper.text()).not.toContain("已选择 1 篇");
		});

		it("surfaces a bulk update error and keeps the selection", async () => {
			mockBatchUpdateStatus.mockRejectedValue({
				data: { error: { message: "Post(s) not found: [999]" } },
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			const publish = wrapper.findAll("button").find((button) => button.text() === "发布");
			await publish?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("Post(s) not found: [999]");
			expect(wrapper.text()).toContain("已选择 1 篇");
		});

		it("sets category and adds/removes tags for selected posts", async () => {
			mockBatchUpdateTaxonomy.mockResolvedValue({ updated: 2 });
			const refresh = vi.fn();
			mockFetchAdminPosts.mockReturnValue({
				data: ref(mockResponse),
				pending: ref(false),
				error: ref(null),
				refresh,
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			await wrapper.findAll('tbody input[type="checkbox"]')[1]?.setValue(true);

			await wrapper.find('select[name="bulk-category"]').setValue("2");
			await wrapper.find('select[name="bulk-add-tags"]').setValue(["10"]);
			await wrapper.find('select[name="bulk-remove-tags"]').setValue(["11"]);
			const apply = wrapper.findAll("button").find((button) => button.text() === "应用分类/标签");
			await apply?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateTaxonomy).toHaveBeenCalledWith({
				ids: [1, 2],
				category_id: 2,
				add_tag_ids: [10],
				remove_tag_ids: [11],
			});
			expect(refresh).toHaveBeenCalled();
			expect(wrapper.text()).toContain("已更新 2 篇文章的分类/标签");
			expect(wrapper.text()).not.toContain("已选择 2 篇");
		});

		it("clears the category explicitly for selected posts", async () => {
			mockBatchUpdateTaxonomy.mockResolvedValue({ updated: 1 });
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			await wrapper.find('select[name="bulk-category"]').setValue("clear");
			const apply = wrapper.findAll("button").find((button) => button.text() === "应用分类/标签");
			await apply?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateTaxonomy).toHaveBeenCalledWith({
				ids: [1],
				category_id: null,
			});
		});

		it("requires at least one taxonomy change before sending", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			const apply = wrapper.findAll("button").find((button) => button.text() === "应用分类/标签");
			await apply?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateTaxonomy).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("请选择分类操作或至少一个标签");
		});

		it("surfaces a backend taxonomy rejection and keeps the selection", async () => {
			mockBatchUpdateTaxonomy.mockRejectedValue({
				data: {
					error: {
						message: "add_tag_ids: Tag id(s) [10] cannot be both added and removed",
					},
				},
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			await wrapper.find('select[name="bulk-add-tags"]').setValue(["10"]);
			await wrapper.find('select[name="bulk-remove-tags"]').setValue(["10"]);
			const apply = wrapper.findAll("button").find((button) => button.text() === "应用分类/标签");
			await apply?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("cannot be both added and removed");
			expect(wrapper.text()).toContain("已选择 1 篇");
		});

		it("resets taxonomy controls when the list filters change", async () => {
			mockBatchUpdateTaxonomy.mockResolvedValue({ updated: 1 });
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			await wrapper.find('select[name="bulk-category"]').setValue("2");

			await wrapper.find('select[name="status-filter"]').setValue("draft");
			await flushPromises();
			await wrapper.findAll('tbody input[type="checkbox"]')[0]?.setValue(true);
			const apply = wrapper.findAll("button").find((button) => button.text() === "应用分类/标签");
			await apply?.trigger("click");
			await flushPromises();

			expect(mockBatchUpdateTaxonomy).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("请选择分类操作或至少一个标签");
		});

		it("renders published status for published posts", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("已发布");
		});

		it("renders draft status for unpublished posts", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("草稿");
		});

		it("renders scheduled status for scheduled posts", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("定时发布");
		});

		it("renders post dates", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("2024");
		});

		it("shows the publish date for a scheduled post, not its draft creation date ", async () => {
			// Scheduled Post: created 2026-07-28, published + publish_at future
			// (2999-08-01). The Date column must present the go-live date so the
			// operator can see when it goes public — created_at misled by showing
			// the draft date instead.
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("2024"); // published/draft rows keep their dates
			// zh-CN toLocaleDateString("2999/8/1"); the scheduled chip itself shows
			// as "定时发布" together with the future date.
			expect(wrapper.text()).toContain("2999");
			expect(wrapper.text()).toContain("定时发布");
		});

		it("shows the last-edit date for a draft, not its creation date ", async () => {
			// A draft whose updated_at differs from created_at must show updated_at
			// so a fresh draft stands out from a stale one.
			const staleDraft = makePost(9, {
				published: false,
				created_at: "2024-01-15T10:30:00Z",
				updated_at: "2026-09-01T09:00:00Z",
				title: "Stale-Looking Draft",
			});
			mockFetchAdminPosts.mockReturnValue({
				data: ref({
					items: [staleDraft],
					pagination: { total: 1, skip: 0, limit: 20 },
				}),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("Stale-Looking Draft");
			// zh-CN toLocaleDateString of updated_at 2026-09-01 → "2026/9/1".
			expect(wrapper.text()).toContain("2026");
			expect(wrapper.text()).not.toContain("2024/1/15");
		});

		it("renders edit links for each post", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			const editLink = wrapper.find('a[href="/admin/posts/1"]');
			expect(editLink.exists()).toBe(true);
		});

		it("renders a preview link for each post ", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			const previewLink = wrapper.find('a[href="/preview/posts/1"]');
			expect(previewLink.exists()).toBe(true);
		});

		it("renders search input and status filter", async () => {
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			const searchInput = wrapper.find('input[type="text"]');
			expect(searchInput.element.getAttribute("placeholder")).toContain("搜索");
			expect(wrapper.text()).toContain("全部状态");
			expect(wrapper.text()).toContain("已发布");
			expect(wrapper.text()).toContain("草稿");
			expect(wrapper.text()).toContain("定时发布");
		});

		it("restores the search box and status filter across a remount (editor round-trip)", async () => {
			// The editor returns via a hardcoded /admin/posts URL; the list's
			// search/filter used to live in per-mount setup refs and reset on
			// every return. The module singleton must survive the round-trip.
			mockFetchAdminPosts.mockReturnValue({
				data: ref(mockResponse),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostsPage = await loadPage();
			const w1 = await mountWithSuspense(PostsPage);
			await w1.find('input[type="text"]').setValue("nuxt");
			await w1.find('select[name="status-filter"]').setValue("published");
			await flushPromises();
			w1.unmount();

			const w2 = await mountWithSuspense(PostsPage);
			expect((w2.find('input[type="text"]').element as HTMLInputElement).value).toBe("nuxt");
			expect((w2.find('select[name="status-filter"]').element as HTMLSelectElement).value).toBe(
				"published",
			);
		});

		it("feeds the debounced search term into the reactive listing params", async () => {
			const paramsRefs: Array<Record<string, unknown>> = [];
			mockFetchAdminPosts.mockImplementation((params: Record<string, unknown>) => {
				paramsRefs.push(params);
				return {
					data: ref(mockResponse),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const searchInput = wrapper.find('input[type="text"]');
			await searchInput.setValue("test");
			// debounced 300ms — the reactive path, not refresh(), carries the term
			await new Promise((r) => setTimeout(r, 350));

			// The page passes useAdminPosts the live computed (a getter-backed
			// ref); after the debounce its resolved params carry the search term +
			// a reset skip. Without this the snapshot URL never
			// carried the term and searching did nothing.
			const params = paramsRefs[0] as { value: { q?: string; skip?: number } };
			expect(params.value.q).toBe("test");
			expect(params.value.skip).toBe(0);
		});

		it("feeds the selected status into the reactive listing params", async () => {
			const paramsRefs: Array<Record<string, unknown>> = [];
			mockFetchAdminPosts.mockImplementation((params: Record<string, unknown>) => {
				paramsRefs.push(params);
				return {
					data: ref(mockResponse),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				};
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const statusSelect = wrapper.find('select[name="status-filter"]');
			await statusSelect.setValue("published");
			await flushPromises();

			const params = paramsRefs[0] as { value: { status?: string; skip?: number } };
			expect(params.value.status).toBe("published");
			expect(params.value.skip).toBe(0);
		});

		it("calls deleteAdminPost with confirmation when delete is clicked", async () => {
			window.confirm = vi.fn(() => true);
			mockDeleteAdminPost.mockResolvedValue({});

			const refreshMock = vi.fn();
			mockFetchAdminPosts.mockReturnValue({
				data: ref(mockResponse),
				pending: ref(false),
				error: ref(null),
				refresh: refreshMock,
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const deleteButtons = wrapper.findAll("button");
			const trashButton = deleteButtons.find((b) => {
				const svg = b.find('svg[data-icon="lucide:trash-2"]');
				return svg.exists();
			});

			expect(trashButton).toBeDefined();
			await trashButton?.trigger("click");
			await flushPromises();

			expect(window.confirm).toHaveBeenCalledWith("确定要删除这篇文章吗？");
			expect(mockDeleteAdminPost).toHaveBeenCalledWith(1);
		});

		it("does NOT call deleteAdminPost when confirmation is cancelled", async () => {
			window.confirm = vi.fn(() => false);

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const deleteButtons = wrapper.findAll("button");
			const trashButton = deleteButtons.find((b) => {
				const svg = b.find('svg[data-icon="lucide:trash-2"]');
				return svg.exists();
			});

			await trashButton?.trigger("click");
			expect(mockDeleteAdminPost).not.toHaveBeenCalled();
		});

		it("surfaces a delete failure banner (deep-dive)", async () => {
			window.confirm = vi.fn(() => true);
			mockDeleteAdminPost.mockRejectedValue(new Error("boom"));
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const trashButton = wrapper
				.findAll("button")
				.find((b) => b.find('svg[data-icon="lucide:trash-2"]').exists());
			await trashButton?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("boom");
		});
	});

	describe("Duplicate ", () => {
		beforeEach(() => {
			mockCloneAdminPost.mockReset();
			vi.mocked(navigateTo).mockClear();
		});

		it("clones the row's post and navigates into the new draft editor", async () => {
			mockCloneAdminPost.mockResolvedValue({ id: 99 });
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const duplicateButton = wrapper.findAll("button").find((b) => {
				const svg = b.find('svg[data-icon="lucide:copy"]');
				return svg.exists();
			});
			expect(duplicateButton).toBeDefined();
			await duplicateButton?.trigger("click");
			await flushPromises();

			expect(mockCloneAdminPost).toHaveBeenCalledWith(1);
			expect(navigateTo).toHaveBeenCalledWith("/admin/posts/99");
		});

		it("surfaces a clone failure instead of silently doing nothing", async () => {
			mockCloneAdminPost.mockRejectedValue(new Error("boom"));
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);

			const duplicateButton = wrapper
				.findAll("button")
				.find((b) => b.find('svg[data-icon="lucide:copy"]').exists());
			await duplicateButton?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("boom");
			expect(navigateTo).not.toHaveBeenCalled();
		});
	});

	describe("Pagination + delete clamp (deep-dive)", () => {
		beforeEach(() => {
			mockDeleteAdminPost.mockResolvedValue({});
			window.confirm = vi.fn(() => true);
		});

		it("renders pagination bounds and jumps pages within them", async () => {
			// 21 posts → 2 pages. prev disabled on page 1, next disabled on page 2.
			const items = Array.from({ length: 21 }, (_, i) => makePost(i + 1));
			mockFetchAdminPosts.mockReturnValue({
				data: ref({ items, pagination: { total: 21, skip: 0, limit: 20 } }),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("1 / 2");

			const btn = (text: string) => wrapper.findAll("button").find((b) => b.text().includes(text));
			const prev = btn("上一页");
			expect(prev?.attributes("disabled")).toBeDefined();

			await btn("下一页")?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("2 / 2");
			const next = btn("下一页");
			expect(next?.attributes("disabled")).toBeDefined();
		});

		it("clamps back to the last valid page after deleting the last post of the final page (deep-dive)", async () => {
			// 21 posts span 2 pages. On page 2 (0-based 1), deleting one post
			// shrinks the list to 20 → one page, so the page must clamp currentPage
			// back to 0 or the operator strands on an out-of-range skip.
			const items = Array.from({ length: 21 }, (_, i) => makePost(i + 1));
			const dataRef = ref({ items, pagination: { total: 21, skip: 0, limit: 20 } });
			const paramsRefs: Array<Record<string, unknown>> = [];
			mockFetchAdminPosts.mockImplementation((params: Record<string, unknown>) => {
				paramsRefs.push(params);
				return {
					data: dataRef,
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(() => {
						// The refetch reflects the post-delete world: one fewer post,
						// now a single page.
						dataRef.value = {
							items: items.slice(0, 20),
							pagination: { total: 20, skip: 20, limit: 20 },
						};
					}),
				};
			});

			const PostsPage = await loadPage();
			const wrapper = await mountWithSuspense(PostsPage);
			expect(wrapper.text()).toContain("1 / 2");

			const nextBtn = wrapper.findAll("button").find((b) => b.text().includes("下一页"));
			await nextBtn?.trigger("click"); // page 2 (0-based 1)
			await flushPromises();
			expect(wrapper.text()).toContain("2 / 2");
			expect((paramsRefs[0] as { value: { skip: number } }).value.skip).toBe(20);

			const trashButton = wrapper
				.findAll("button")
				.find((b) => b.find('svg[data-icon="lucide:trash-2"]').exists());
			await trashButton?.trigger("click");
			await flushPromises();

			// refresh() collapsed the list to 20 (single page); the clamp must put
			// the operator back on page 1 — the reactive skip is 0 again.
			expect((paramsRefs[0] as { value: { skip: number } }).value.skip).toBe(0);
		});
	});
});
