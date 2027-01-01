/**
 * Admin Pages Page Tests
 *
 * The static-pages CMS manager: loading/error/empty states, creating a page
 * (title + auto slug + markdown content + publish toggle), inline editing,
 * publish/unpublish toggle, and deleting with confirmation.
 *
 * Mocks the api/admin/pages functions. Uses a <Suspense> wrapper since the
 * page uses `await useAdminPages()` in <script setup>.
 */

import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { mountWithSuspense } from "./helpers.ts";

const {
	mockFetchAdminPages,
	mockCreateAdminPage,
	mockUpdateAdminPage,
	mockDeleteAdminPage,
	mockFetchAdminPageMarkdown,
	mockPreviewAdminPageImport,
	mockImportAdminPage,
	mockFetchAdminPageRevisions,
	mockDiffAdminPageRevision,
	mockRestoreAdminPageRevision,
	mockCreateAdminPagePreviewLink,
	mockListAdminPagePreviewLinks,
	mockRevokeAdminPagePreviewLink,
	mockRevokeAllAdminPagePreviewLinks,
	mockCreatePageTranslationDraft,
	mockLinkPageTranslation,
	mockUnlinkPageTranslation,
} = vi.hoisted(() => ({
	mockFetchAdminPages: vi.fn(),
	mockCreateAdminPage: vi.fn(),
	mockUpdateAdminPage: vi.fn(),
	mockDeleteAdminPage: vi.fn(),
	mockFetchAdminPageMarkdown: vi.fn(),
	mockPreviewAdminPageImport: vi.fn(),
	mockImportAdminPage: vi.fn(),
	mockFetchAdminPageRevisions: vi.fn(),
	mockDiffAdminPageRevision: vi.fn(),
	mockRestoreAdminPageRevision: vi.fn(),
	mockCreateAdminPagePreviewLink: vi.fn(),
	mockListAdminPagePreviewLinks: vi.fn(),
	mockRevokeAdminPagePreviewLink: vi.fn(),
	mockRevokeAllAdminPagePreviewLinks: vi.fn(),
	mockCreatePageTranslationDraft: vi.fn(),
	mockLinkPageTranslation: vi.fn(),
	mockUnlinkPageTranslation: vi.fn(),
}));

vi.mock("~~/api/admin/pages", () => ({
	useAdminPages: mockFetchAdminPages,
	createAdminPage: mockCreateAdminPage,
	updateAdminPage: mockUpdateAdminPage,
	deleteAdminPage: mockDeleteAdminPage,
	fetchAdminPageMarkdown: mockFetchAdminPageMarkdown,
	previewAdminPageImport: mockPreviewAdminPageImport,
	importAdminPage: mockImportAdminPage,
	fetchAdminPageRevisions: mockFetchAdminPageRevisions,
	diffAdminPageRevision: mockDiffAdminPageRevision,
	restoreAdminPageRevision: mockRestoreAdminPageRevision,
	createAdminPagePreviewLink: mockCreateAdminPagePreviewLink,
	listAdminPagePreviewLinks: mockListAdminPagePreviewLinks,
	revokeAdminPagePreviewLink: mockRevokeAdminPagePreviewLink,
	revokeAllAdminPagePreviewLinks: mockRevokeAllAdminPagePreviewLinks,
	createPageTranslationDraft: mockCreatePageTranslationDraft,
	linkPageTranslation: mockLinkPageTranslation,
	unlinkPageTranslation: mockUnlinkPageTranslation,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const originalConfirm = window.confirm;

const mockPages = [
	{
		id: 1,
		title: "Privacy Policy",
		slug: "privacy",
		published: true,
		language: "zh",
		translation_group_key: null,
		translations: [],
		content: "## Data",
		created_at: null,
		updated_at: null,
	},
	{
		id: 2,
		title: "WIP Contact",
		slug: "contact",
		published: false,
		language: "en",
		translation_group_key: null,
		translations: [],
		content: "",
		created_at: null,
		updated_at: null,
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

async function loadPage() {
	const { default: PagesPage } = await import("@/pages/admin/pages.vue");
	return PagesPage;
}

describe("Admin Pages Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
		window.confirm = originalConfirm;
	});

	describe("Loading state", () => {
		it("renders loading message when pages are pending", async () => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(null, { pending: true }));
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("正在加载页面");
		});
	});

	describe("Error state", () => {
		it("renders the load-failed state instead of the empty state", async () => {
			// Stable state object so the page's `refresh` (reached via the retry
			// button) is addressable after the AsyncData-like destructure.
			const state = mockFetchResult(null, { error: { message: "Fetch error" } });
			mockFetchAdminPages.mockReturnValue(state);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("页面加载失败");
			expect(wrapper.text()).not.toContain("还没有页面");
			// A failed list must not be a dead end: the retry button re-runs the
			// fetch (sibling admin lists contract polish).
			const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
			expect(retry).toBeDefined();
			expect(state.refresh).not.toHaveBeenCalled();
			await retry?.trigger("click");
			await flushPromises();
			expect(state.refresh).toHaveBeenCalledTimes(1);
		});
	});

	describe("Empty state", () => {
		it("renders empty state when no pages exist", async () => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult([]));
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("还没有页面");
		});
	});

	describe("Populated state", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
		});

		it("renders each page with title, slug and published/draft chip", async () => {
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			expect(wrapper.text()).toContain("Privacy Policy");
			expect(wrapper.text()).toContain("/pages/privacy");
			expect(wrapper.text()).toContain("已发布");
			expect(wrapper.text()).toContain("草稿");
		});

		it("links a published page to its public URL", async () => {
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const link = wrapper.findAll("a").find((a) => a.attributes("href") === "/pages/privacy");
			expect(link?.exists()).toBe(true);
		});
	});

	describe("Create", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
		});

		it("creates a page with title, generated slug, content and publish flag", async () => {
			mockCreateAdminPage.mockResolvedValue({ id: 3 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const inputs = wrapper.findAll('input[type="text"]');
			await inputs[0].setValue("Terms of Service");
			const textareas = wrapper.findAll("textarea");
			await textareas[0].setValue("## Your rights");
			await wrapper.find("#page-publish").setValue(true);

			const createButton = wrapper.findAll("button").find((b) => b.text().includes("创建"));
			expect(createButton).toBeTruthy();
			// vue-test-utils does not fire the native submit action on a
			// submit-button click — trigger the form's submit handler directly
			// (same pattern as the series admin spec).
			await wrapper.find("form").trigger("submit");
			await flushPromises();

			expect(mockCreateAdminPage).toHaveBeenCalledWith({
				title: "Terms of Service",
				slug: "terms-of-service",
				content: "## Your rights",
				published: true,
			});
		});

		it("sends the chosen content language when creating a page", async () => {
			mockCreateAdminPage.mockResolvedValue({ id: 3 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			await wrapper.find("#page-title").setValue("English Terms");
			await wrapper.find("#page-language").setValue("en");
			await wrapper.find("form").trigger("submit");
			await flushPromises();

			expect(mockCreateAdminPage).toHaveBeenCalledWith({
				title: "English Terms",
				slug: "english-terms",
				content: "",
				published: false,
				language: "en",
			});
		});

		it("filters the admin page list by language", async () => {
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const query = mockFetchAdminPages.mock.calls[0]?.[0];
			expect(typeof query).toBe("function");
			expect(query()).toEqual({ language: undefined });

			await wrapper.find("#page-language-filter").setValue("en");
			expect(query()).toEqual({ language: "en" });

			await wrapper.find("#page-language-filter").setValue("");
			expect(query()).toEqual({ language: undefined });
		});
	});

	describe("Edit", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
		});

		it("edits a page's title/slug/content inline", async () => {
			mockUpdateAdminPage.mockResolvedValue({});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const editButton = wrapper.findAll("button").find((b) => b.text().includes("编辑"));
			expect(editButton).toBeTruthy();
			await editButton?.trigger("click");
			await flushPromises();

			const titleInput = wrapper.find("#edit-page-title-1");
			await titleInput.setValue("Privacy Policy v2");
			const saveButton = wrapper.findAll("button").find((b) => b.text().includes("保存"));
			await saveButton?.trigger("click");
			await flushPromises();

			expect(mockUpdateAdminPage).toHaveBeenCalled();
			const [, patch] = mockUpdateAdminPage.mock.calls[0];
			expect(patch.title).toBe("Privacy Policy v2");
		});

		it("edits a page's content language inline", async () => {
			mockUpdateAdminPage.mockResolvedValue({});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const editButton = wrapper.findAll("button").find((b) => b.text().includes("编辑"));
			await editButton?.trigger("click");
			await flushPromises();

			await wrapper.find("#edit-page-language-1").setValue("en");
			const saveButton = wrapper.findAll("button").find((b) => b.text().includes("保存"));
			await saveButton?.trigger("click");
			await flushPromises();

			const [, patch] = mockUpdateAdminPage.mock.calls[0];
			expect(patch.language).toBe("en");
		});

		it("shows paired translations and creates a translation draft from the editor", async () => {
			mockFetchAdminPages.mockReturnValue(
				mockFetchResult([
					{
						...mockPages[0],
						translation_group_key: null,
						translations: [],
					},
				]),
			);
			mockCreatePageTranslationDraft.mockResolvedValue({ id: 9, language: "en" });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();

			const createDraft = wrapper
				.findAll("button")
				.find((b) => b.text().includes("创建English翻译草稿"));
			expect(createDraft).toBeTruthy();
			await createDraft?.trigger("click");
			await flushPromises();

			expect(mockCreatePageTranslationDraft).toHaveBeenCalledWith(1, "en");
		});

		it("links an existing page as a translation and displays translation status", async () => {
			const groupKey = "a".repeat(32);
			mockFetchAdminPages.mockReturnValue(
				mockFetchResult([
					{
						...mockPages[0],
						translation_group_key: groupKey,
						translations: [
							{
								id: 3,
								title: "Privacy Policy EN",
								slug: "privacy-en",
								language: "en",
								status: "draft",
							},
						],
					},
				]),
			);
			mockLinkPageTranslation.mockResolvedValue({
				translation_group_key: groupKey,
				translations: [],
			});
			mockUnlinkPageTranslation.mockResolvedValue(undefined);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			expect(wrapper.text()).toContain("共 1 个翻译");
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("Privacy Policy EN");
			expect(wrapper.text()).toContain("/pages/privacy-en");
			expect(wrapper.text()).toContain("草稿");
			expect(wrapper.text()).not.toContain("创建English翻译草稿");

			await wrapper.find("#edit-page-translation-slug-1").setValue("privacy-en");
			const linkButton = wrapper.findAll("button").find((b) => b.text().includes("关联已有页面"));
			expect(linkButton).toBeTruthy();
			await linkButton?.trigger("click");
			await flushPromises();
			expect(mockLinkPageTranslation).toHaveBeenCalledWith(1, "privacy-en");

			const unlinkButton = wrapper.findAll("button").find((b) => b.text().includes("取消关联"));
			expect(unlinkButton).toBeTruthy();
			await unlinkButton?.trigger("click");
			await flushPromises();
			expect(mockUnlinkPageTranslation).toHaveBeenCalledWith(1);
		});

		it("exports a page as Markdown", async () => {
			mockFetchAdminPageMarkdown.mockResolvedValue(
				'---\nkind: "page"\nslug: "privacy"\n---\n## Data',
			);
			const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:page");
			const revokeObjectURL = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
			vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const exportButton = wrapper
				.findAll("button")
				.find((b) => b.text().includes("导出 Markdown"));
			expect(exportButton).toBeTruthy();
			await exportButton?.trigger("click");
			await flushPromises();
			expect(mockFetchAdminPageMarkdown).toHaveBeenCalledWith(1);
			expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
			expect(revokeObjectURL).toHaveBeenCalledWith("blob:page");
		});

		it("surfaces page export failures inline", async () => {
			mockFetchAdminPageMarkdown.mockRejectedValue({ status: 500 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const exportButton = wrapper
				.findAll("button")
				.find((b) => b.text().includes("导出 Markdown"));
			await exportButton?.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="page-export-error"]').text()).toContain(
				"导出 Markdown 失败，请重试。",
			);
		});

		it("previews and imports a page Markdown file as a draft", async () => {
			const state = mockFetchResult(mockPages);
			mockFetchAdminPages.mockReturnValue(state);
			mockPreviewAdminPageImport.mockResolvedValue({
				title: "Imported Page",
				slug: "imported-page",
				content: "## Imported",
				status: "draft",
				language: "en",
				translation_group: null,
				joins_existing_translation_group: false,
			});
			mockImportAdminPage.mockResolvedValue({ id: 3, language: "en" });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const file = new File(['---\nkind: "page"\n---\n## Imported'], "imported.md", {
				type: "text/markdown",
			});
			const input = wrapper.find('[data-testid="page-import-input"]');
			Object.defineProperty(input.element, "files", { value: [file], configurable: true });
			await input.trigger("change");
			await flushPromises();

			expect(mockPreviewAdminPageImport).toHaveBeenCalledWith(file);
			const preview = wrapper.find('[data-testid="page-import-preview"]');
			expect(preview.exists()).toBe(true);
			expect(preview.text()).toContain("Imported Page");
			expect(preview.text()).toContain("imported-page");
			expect(preview.text()).toContain("不加入翻译组");

			await wrapper.find('[data-testid="page-import-confirm"]').trigger("click");
			await flushPromises();
			expect(mockImportAdminPage).toHaveBeenCalledWith(file);
			expect(state.refresh).toHaveBeenCalled();
			expect(wrapper.find('[data-testid="page-import-preview"]').exists()).toBe(false);
			expect(wrapper.find('[data-testid="page-import-notice"]').text()).toContain("已导入为草稿。");
		});

		it("ignores a stale page import preview when another file is selected", async () => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
			let resolveFirst!: (value: unknown) => void;
			let resolveSecond!: (value: unknown) => void;
			mockPreviewAdminPageImport
				.mockReturnValueOnce(
					new Promise((resolve) => {
						resolveFirst = resolve;
					}),
				)
				.mockReturnValueOnce(
					new Promise((resolve) => {
						resolveSecond = resolve;
					}),
				);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const input = wrapper.find('[data-testid="page-import-input"]');
			const first = new File(["# A"], "first.md", { type: "text/markdown" });
			const second = new File(["# B"], "second.md", { type: "text/markdown" });
			Object.defineProperty(input.element, "files", { value: [first], configurable: true });
			await input.trigger("change");
			Object.defineProperty(input.element, "files", { value: [second], configurable: true });
			await input.trigger("change");

			resolveSecond({
				title: "Second Page",
				slug: "second-page",
				content: "# B",
				status: "draft",
				language: "en",
				translation_group: null,
				joins_existing_translation_group: false,
			});
			await flushPromises();
			expect(wrapper.find('[data-testid="page-import-preview"]').text()).toContain("Second Page");

			resolveFirst({
				title: "First Page",
				slug: "first-page",
				content: "# A",
				status: "draft",
				language: "en",
				translation_group: null,
				joins_existing_translation_group: false,
			});
			await flushPromises();
			expect(wrapper.find('[data-testid="page-import-preview"]').text()).toContain("Second Page");
			expect(wrapper.find('[data-testid="page-import-preview"]').text()).not.toContain(
				"First Page",
			);
		});

		it("surfaces page import validation failures inline", async () => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
			mockPreviewAdminPageImport.mockRejectedValue({ status: 422 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			const file = new File(["not markdown"], "bad.md", { type: "text/markdown" });
			const input = wrapper.find('[data-testid="page-import-input"]');
			Object.defineProperty(input.element, "files", { value: [file], configurable: true });
			await input.trigger("change");
			await flushPromises();
			expect(wrapper.find('[data-testid="page-import-error"]').text()).toContain(
				"无法校验这个 Markdown 文件",
			);
			expect(wrapper.find('[data-testid="page-import-preview"]').exists()).toBe(false);
		});

		it("unpublishes a page from the row toggle", async () => {
			mockUpdateAdminPage.mockResolvedValue({});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const unpublishButton = wrapper.findAll("button").find((b) => b.text().includes("下架"));
			expect(unpublishButton).toBeTruthy();
			await unpublishButton?.trigger("click");
			await flushPromises();

			expect(mockUpdateAdminPage).toHaveBeenCalledWith(1, { published: false });
		});
	});

	describe("Revisions", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
		});

		it("loads history, compares a revision, and restores it", async () => {
			const state = mockFetchResult(mockPages);
			mockFetchAdminPages.mockReturnValue(state);
			mockFetchAdminPageRevisions.mockResolvedValue([
				{
					id: 11,
					created_at: "2026-12-20T01:02:03",
					title: "Privacy Policy",
					language: "zh",
					published: true,
				},
				{
					id: 10,
					created_at: "2026-12-19T01:02:03",
					title: "Old Privacy",
					language: "zh",
					published: false,
				},
			]);
			mockDiffAdminPageRevision.mockResolvedValue({
				revision_id: 10,
				against_revision_id: null,
				added: 1,
				removed: 1,
				truncated: false,
				lines: [
					{ kind: "remove", old_line: 1, new_line: null, text: "## Old" },
					{ kind: "add", old_line: null, new_line: 1, text: "## Data" },
				],
			});
			mockRestoreAdminPageRevision.mockResolvedValue({
				...mockPages[0],
				title: "Old Privacy",
				slug: "privacy-old",
				content: "## Old",
				published: false,
			});
			mockListAdminPagePreviewLinks.mockResolvedValue({ items: [] });
			window.confirm = vi.fn(() => true);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();

			await wrapper.find('[data-testid="page-revision-toggle"]').trigger("click");
			await flushPromises();
			expect(mockFetchAdminPageRevisions).toHaveBeenCalledWith(1);
			const rows = wrapper.findAll('[data-testid="page-revision-row"]');
			expect(rows).toHaveLength(2);
			expect(rows[1].text()).toContain("Old Privacy");

			await rows[1].find('[data-testid="page-revision-compare"]').trigger("click");
			await flushPromises();
			expect(mockDiffAdminPageRevision).toHaveBeenCalledWith(1, 10);
			expect(wrapper.find('[data-testid="page-revision-diff-summary"]').text()).toContain(
				"新增：1",
			);
			expect(wrapper.findAll('[data-testid="page-revision-diff-line"]')).toHaveLength(2);

			await rows[1].find('[data-testid="page-revision-restore"]').trigger("click");
			await flushPromises();
			expect(window.confirm).toHaveBeenCalled();
			expect(mockRestoreAdminPageRevision).toHaveBeenCalledWith(1, 10);
			expect(state.refresh).toHaveBeenCalled();
			expect(mockFetchAdminPageRevisions).toHaveBeenCalledTimes(2);
			expect((wrapper.find("#edit-page-content-1").element as HTMLTextAreaElement).value).toBe(
				"## Old",
			);
			expect(wrapper.find('[data-testid="page-revision-message"]').text()).toContain(
				"已恢复所选版本",
			);
		});

		it("surfaces history load failures", async () => {
			mockFetchAdminPageRevisions.mockRejectedValue({ status: 500 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="page-revision-toggle"]').trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("加载版本历史失败");
		});

		it("does not restore when confirmation is declined", async () => {
			mockFetchAdminPageRevisions.mockResolvedValue([
				{
					id: 11,
					created_at: "2026-12-20T01:02:03",
					title: "Privacy Policy",
					language: "zh",
					published: true,
				},
			]);
			mockRestoreAdminPageRevision.mockResolvedValue({});
			window.confirm = vi.fn(() => false);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="page-revision-toggle"]').trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="page-revision-restore"]').trigger("click");
			await flushPromises();
			expect(window.confirm).toHaveBeenCalled();
			expect(mockRestoreAdminPageRevision).not.toHaveBeenCalled();
		});
	});

	describe("Preview links", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult([{ ...mockPages[1] }]));
		});

		it("lists active preview links and revokes one", async () => {
			mockListAdminPagePreviewLinks
				.mockResolvedValueOnce({
					items: [
						{
							id: 21,
							created_at: "2026-12-20T01:00:00",
							expires_at: "2026-12-27T01:00:00",
						},
						{
							id: 22,
							created_at: "2026-12-19T01:00:00",
							expires_at: "2026-12-26T01:00:00",
						},
					],
				})
				.mockResolvedValue({
					items: [
						{
							id: 22,
							created_at: "2026-12-19T01:00:00",
							expires_at: "2026-12-26T01:00:00",
						},
					],
				});
			mockRevokeAdminPagePreviewLink.mockResolvedValue(undefined);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();

			expect(mockListAdminPagePreviewLinks).toHaveBeenCalledWith(2);
			const rows = wrapper.findAll('[data-testid="page-preview-link-row"]');
			expect(rows).toHaveLength(2);
			await rows[0].find('[data-testid="page-preview-revoke"]').trigger("click");
			await flushPromises();
			expect(mockRevokeAdminPagePreviewLink).toHaveBeenCalledWith(2, 21);
			expect(wrapper.find('[data-testid="page-preview-list-message"]').text()).toContain(
				"预览链接已撤销",
			);
			expect(wrapper.findAll('[data-testid="page-preview-link-row"]')).toHaveLength(1);
		});

		it("revokes all active preview links", async () => {
			mockListAdminPagePreviewLinks
				.mockResolvedValueOnce({
					items: [
						{
							id: 21,
							created_at: "2026-12-20T01:00:00",
							expires_at: "2026-12-27T01:00:00",
						},
					],
				})
				.mockResolvedValue({ items: [] });
			mockRevokeAllAdminPagePreviewLinks.mockResolvedValue({ revoked: 1 });
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="page-preview-revoke-all"]').trigger("click");
			await flushPromises();
			expect(mockRevokeAllAdminPagePreviewLinks).toHaveBeenCalledWith(2);
			expect(wrapper.find('[data-testid="page-preview-list-message"]').text()).toContain(
				"已撤销 1 个预览链接",
			);
			expect(wrapper.findAll('[data-testid="page-preview-link-row"]')).toHaveLength(0);
		});

		it("mints and copies a preview link for a draft page", async () => {
			mockListAdminPagePreviewLinks.mockResolvedValueOnce({ items: [] }).mockResolvedValue({
				items: [
					{
						id: 23,
						created_at: "2026-12-20T01:00:00",
						expires_at: "2026-12-27T01:00:00",
					},
				],
			});
			mockCreateAdminPagePreviewLink.mockResolvedValue({
				id: 23,
				token: "page-token",
				path: "/preview/pages/page-token",
				expires_at: "2026-12-27T01:00:00",
			});
			const writeText = vi.fn().mockResolvedValue(undefined);
			Object.defineProperty(navigator, "clipboard", {
				value: { writeText },
				configurable: true,
			});
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();
			await wrapper.find('[data-testid="page-preview-create"]').trigger("click");
			await flushPromises();

			expect(mockCreateAdminPagePreviewLink).toHaveBeenCalledWith(2);
			expect(writeText).toHaveBeenCalledWith(
				new URL("/preview/pages/page-token", window.location.origin).toString(),
			);
			expect(wrapper.find('[data-testid="page-preview-message"]').text()).toContain(
				"预览链接已复制",
			);
			expect(wrapper.findAll('[data-testid="page-preview-link-row"]')).toHaveLength(1);
		});

		it("hides preview links for a published page", async () => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult([{ ...mockPages[0] }]));
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("编辑"))
				?.trigger("click");
			await flushPromises();
			expect(wrapper.find('[data-testid="page-preview-links"]').exists()).toBe(false);
			expect(mockListAdminPagePreviewLinks).not.toHaveBeenCalled();
		});
	});

	describe("Delete", () => {
		beforeEach(() => {
			mockFetchAdminPages.mockReturnValue(mockFetchResult(mockPages));
		});

		it("deletes a page after confirmation", async () => {
			mockDeleteAdminPage.mockResolvedValue(undefined);
			window.confirm = vi.fn(() => true);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const deleteButton = wrapper.findAll("button").find((b) => b.text().includes("删除"));
			expect(deleteButton).toBeTruthy();
			await deleteButton?.trigger("click");
			await flushPromises();

			expect(window.confirm).toHaveBeenCalled();
			expect(mockDeleteAdminPage).toHaveBeenCalledWith(1);
		});

		it("does not delete when confirmation is declined", async () => {
			mockDeleteAdminPage.mockResolvedValue(undefined);
			window.confirm = vi.fn(() => false);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const deleteButton = wrapper.findAll("button").find((b) => b.text().includes("删除"));
			await deleteButton?.trigger("click");
			await flushPromises();
			expect(mockDeleteAdminPage).not.toHaveBeenCalled();
		});

		it("disables the row publish toggle and delete button while an action is in flight", async () => {
			// A delete that never settles keeps isProcessing=true so we can observe
			// the :disabled binding; resolved at the end to avoid a leaked task.
			let resolveDelete!: () => void;
			mockDeleteAdminPage.mockReturnValue(
				new Promise<void>((r) => {
					resolveDelete = r;
				}),
			);
			window.confirm = vi.fn(() => true);
			const Page = await loadPage();
			const wrapper = await mountWithSuspense(Page);

			const deleteButton = wrapper.findAll("button").find((b) => b.text().includes("删除"));
			const unpublishButton = wrapper.findAll("button").find((b) => b.text().includes("下架"));
			expect(deleteButton?.attributes("disabled")).toBeUndefined();
			expect(unpublishButton?.attributes("disabled")).toBeUndefined();

			await deleteButton?.trigger("click");
			await flushPromises();

			// In-flight: both network row actions are disabled, so a second tap
			// can't issue a concurrent delete/toggle (deep-dive F3(b)).
			expect(deleteButton?.attributes("disabled")).toBeDefined();
			const unpublishWhileBusy = wrapper.findAll("button").find((b) => b.text().includes("下架"));
			expect(unpublishWhileBusy?.attributes("disabled")).toBeDefined();

			resolveDelete();
			await flushPromises();
		});
	});
});
