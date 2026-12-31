import { flushPromises, mount } from "@vue/test-utils";
import type { VueWrapper } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vite-plus/test";

const { mockPreviewImport, mockImportPost, push } = vi.hoisted(() => ({
	mockPreviewImport: vi.fn(),
	mockImportPost: vi.fn(),
	push: vi.fn(),
}));

vi.mock("~~/api/admin/posts", () => ({
	previewAdminPostImport: mockPreviewImport,
	importAdminPost: mockImportPost,
}));

vi.stubGlobal("useRouter", () => ({ push }));
vi.stubGlobal("useLang", () => ({
	t: (key: string) =>
		({
			"admin.postImport.seoTitle": "导入 Markdown",
			"admin.postImport.title": "导入 Markdown",
			"admin.postImport.intro": "上传 Markdown",
			"admin.postImport.backToPosts": "返回文章列表",
			"admin.postImport.chooseFile": "选择 Markdown 文件",
			"admin.postImport.limitHint": "最大 2 MB",
			"admin.postImport.previewing": "正在校验",
			"admin.postImport.working": "正在处理",
			"admin.postImport.previewTitle": "将要创建的草稿",
			"admin.postImport.draftStatus": "草稿",
			"admin.postImport.articleTitle": "标题",
			"admin.postImport.slug": "Slug",
			"admin.postImport.category": "分类",
			"admin.postImport.tags": "标签",
			"admin.postImport.series": "系列",
			"admin.postImport.language": "内容语言",
			"admin.postImport.languageZh": "中文",
			"admin.postImport.languageEn": "English",
			"admin.postImport.translationGroup": "翻译组",
			"admin.postImport.translationGroupNone": "不加入翻译组",
			"admin.postImport.translationGroupNew": "将创建翻译组",
			"admin.postImport.translationGroupJoin": "将加入已有翻译组",
			"admin.postImport.bodyPreview": "正文预览",
			"admin.postImport.confirm": "确认导入为草稿",
			"admin.postImport.previewFailed": "无法校验",
			"admin.postImport.importFailed": "导入失败",
			"common.action.cancel": "取消",
		})[key] ?? key,
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

import AdminImportPage from "~/pages/admin/import.vue";

const preview = {
	title: "Imported post",
	slug: "imported-post",
	content: "# Body\n\ntext",
	category: "AI",
	tags: ["Python", "Rust"],
	series: "deep-dive",
	status: "draft",
	language: "en",
	translation_group: "0123456789abcdef0123456789abcdef",
	joins_existing_translation_group: true,
};

const stubs = {
	Icon: { template: "<svg />" },
	NuxtLink: { template: "<a><slot /></a>" },
};

function selectFile(wrapper: VueWrapper, file: File) {
	const input = wrapper.find('input[type="file"]');
	Object.defineProperty(input.element, "files", {
		value: [file],
		configurable: true,
	});
	return input.trigger("change");
}

describe("Admin Markdown import page", () => {
	beforeEach(() => {
		mockPreviewImport.mockReset();
		mockImportPost.mockReset();
		push.mockReset();
	});

	it("shows the validated draft and creates it only on confirmation", async () => {
		mockPreviewImport.mockResolvedValue(preview);
		const wrapper = mount(AdminImportPage, { global: { stubs } });
		const file = new File(["---\ntitle: Imported post\n---\n# Body"], "post.md", {
			type: "text/markdown",
		});
		await selectFile(wrapper, file);
		await flushPromises();

		expect(mockPreviewImport).toHaveBeenCalledWith(file);
		expect(wrapper.text()).toContain("Imported post");
		expect(wrapper.text()).toContain("imported-post");
		expect(wrapper.text()).toContain("AI");
		expect(wrapper.text()).toContain("Python, Rust");
		expect(wrapper.text()).toContain("草稿");
		expect(wrapper.text()).toContain("English");
		expect(wrapper.text()).toContain("将加入已有翻译组");
		expect(wrapper.text()).toContain("0123456789abcdef0123456789abcdef");
		expect(mockImportPost).not.toHaveBeenCalled();

		const confirm = wrapper
			.findAll("button")
			.find((button) => button.text().includes("确认导入为草稿"));
		mockImportPost.mockResolvedValue({ id: 7 });
		await confirm?.trigger("click");
		await flushPromises();

		expect(mockImportPost).toHaveBeenCalledWith(file);
		expect(push).toHaveBeenCalledWith("/admin/posts/7");
	});

	it("shows a new translation group for a paired file whose group does not exist yet", async () => {
		mockPreviewImport.mockResolvedValue({
			...preview,
			language: "zh",
			translation_group: "fedcba9876543210fedcba9876543210",
			joins_existing_translation_group: false,
		});
		const wrapper = mount(AdminImportPage, { global: { stubs } });
		await selectFile(
			wrapper,
			new File(["---\ntitle: Imported post\n---\n# Body"], "post.md", {
				type: "text/markdown",
			}),
		);
		await flushPromises();

		expect(wrapper.text()).toContain("中文");
		expect(wrapper.text()).toContain("将创建翻译组");
		expect(wrapper.text()).toContain("fedcba9876543210fedcba9876543210");
	});

	it("shows no translation group for an unpaired v1 file", async () => {
		mockPreviewImport.mockResolvedValue({
			...preview,
			language: "zh",
			translation_group: null,
			joins_existing_translation_group: false,
		});
		const wrapper = mount(AdminImportPage, { global: { stubs } });
		await selectFile(
			wrapper,
			new File(["---\ntitle: Imported post\n---\n# Body"], "post.md", {
				type: "text/markdown",
			}),
		);
		await flushPromises();

		expect(wrapper.text()).toContain("不加入翻译组");
	});

	it("ignores a stale preview response when another file is selected", async () => {
		let resolveFirst!: (value: typeof preview) => void;
		let resolveSecond!: (value: typeof preview) => void;
		mockPreviewImport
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
		const wrapper = mount(AdminImportPage, { global: { stubs } });
		const first = new File(["first"], "first.md", { type: "text/markdown" });
		const second = new File(["second"], "second.md", { type: "text/markdown" });
		await selectFile(wrapper, first);
		await selectFile(wrapper, second);

		resolveSecond({ ...preview, title: "Second Draft", category: "", tags: [], series: "" });
		await flushPromises();
		expect(wrapper.text()).toContain("Second Draft");
		expect(wrapper.text()).not.toContain("正在校验");

		resolveFirst({ ...preview, title: "First Draft", category: "", tags: [], series: "" });
		await flushPromises();
		expect(wrapper.text()).toContain("Second Draft");
		expect(wrapper.text()).not.toContain("First Draft");
	});

	it("surfaces a validation failure and never offers a confirm action", async () => {
		mockPreviewImport.mockRejectedValue({
			data: { error: { message: "category: unknown category 'Missing'" } },
		});
		const wrapper = mount(AdminImportPage, { global: { stubs } });
		await selectFile(
			wrapper,
			new File(["---\ntitle: Bad\n---\nbody"], "bad.md", { type: "text/markdown" }),
		);
		await flushPromises();

		expect(wrapper.text()).toContain("category: unknown category 'Missing'");
		expect(
			wrapper.findAll("button").some((button) => button.text().includes("确认导入为草稿")),
		).toBe(false);
		expect(mockImportPost).not.toHaveBeenCalled();
	});
});
