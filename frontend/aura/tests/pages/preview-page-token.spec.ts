/**
 * Token-authenticated read-only static-page preview.
 *
 * Must render a draft page without an admin session, carry noindex/no-store
 * headers, forward image metadata, and show the recoverable invalid state.
 */
import { beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import PreviewPage from "~/pages/preview/pages/[token].vue";
import { mountWithSuspense } from "../admin/helpers.ts";

const { mockUsePreviewPage, mockUseHead, mockSetResponseStatus } = vi.hoisted(() => ({
	mockUsePreviewPage: vi.fn(),
	mockUseHead: vi.fn(),
	mockSetResponseStatus: vi.fn(),
}));

vi.mock("~~/api/public/pages", () => ({
	usePreviewPage: mockUsePreviewPage,
}));

vi.stubGlobal("useRoute", () => ({ params: { token: "page-tok" } }));
vi.stubGlobal("useHead", mockUseHead);
vi.stubGlobal("setResponseStatus", mockSetResponseStatus);
vi.stubGlobal("useLang", () => ({
	t: (key: string) =>
		({
			"preview.pageSeoTitle": "页面预览 — X-Blog",
			"preview.readOnlyBadge": "只读预览",
			"preview.pageReadOnlyNote": "这是私密预览链接，页面尚未发布",
			"preview.linkInvalid": "预览链接无效或已过期",
			"preview.backHome": "返回首页",
			"pages.updatedAt": "最后更新于 {date}",
			"common.action.retry": "重试",
		})[key] ?? key,
	locale: "zh",
}));

const stubs = {
	Icon: { template: "<svg />" },
	NuxtLink: { template: "<a><slot /></a>" },
	MarkdownContent: {
		name: "MarkdownContent",
		props: ["content", "imageMetadata"],
		template: '<div class="markdown-stub">{{ content }}</div>',
	},
};

const page = {
	title: "Draft Privacy",
	slug: "draft-privacy",
	language: "en",
	content: "# Privacy\n\nbody text",
	updated_at: "2026-01-01T00:00:00Z",
	image_metadata: {},
	translations: [],
};

function mountPreview() {
	return mountWithSuspense(PreviewPage, stubs);
}

describe("Token page preview", () => {
	beforeEach(() => {
		mockUseHead.mockClear();
		mockSetResponseStatus.mockClear();
	});

	it("renders the preview read-only surface without an admin session", async () => {
		mockUsePreviewPage.mockReturnValue({
			data: ref(page),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});

		const wrapper = await mountPreview();

		expect(mockUsePreviewPage).toHaveBeenCalled();
		expect(wrapper.text()).toContain("Draft Privacy");
		expect(wrapper.text()).toContain("Privacy");
		expect(wrapper.text()).toContain("只读预览");
		expect(wrapper.text()).toContain("这是私密预览链接");
		expect(wrapper.find("h1").attributes("lang")).toBe("en");
		expect(wrapper.find(".prose-config").attributes("lang")).toBe("en");

		const head = mockUseHead.mock.calls[0]?.[0] as () => {
			meta: Array<{ name: string; content: string }>;
		};
		expect(head().meta).toContainEqual({ name: "robots", content: "noindex, nofollow" });
		expect(head().meta).toContainEqual({ name: "referrer", content: "no-referrer" });
		expect(mockSetResponseStatus).not.toHaveBeenCalled();
	});

	it("forwards image metadata to the markdown renderer", async () => {
		const image_metadata = {
			"/static/uploads/2026/01/11111111-2222-4444-8888-000000000001.png": {
				url: "/static/uploads/2026/01/11111111-2222-4444-8888-000000000001.png",
				width: 1000,
				height: 500,
				derivatives: [],
			},
		};
		mockUsePreviewPage.mockReturnValue({
			data: ref({ ...page, image_metadata }),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});

		const wrapper = await mountPreview();
		const markdown = wrapper.findComponent({ name: "MarkdownContent" });
		expect(markdown.props("imageMetadata")).toEqual(image_metadata);
	});

	it("shows the invalid/expired state when the token cannot be resolved", async () => {
		mockUsePreviewPage.mockReturnValue({
			data: ref(null),
			pending: ref(false),
			error: ref({ statusCode: 404 }),
			refresh: vi.fn(),
		});

		const wrapper = await mountPreview();

		expect(wrapper.text()).toContain("预览链接无效或已过期");
		expect(wrapper.text()).toContain("返回首页");
	});
});
