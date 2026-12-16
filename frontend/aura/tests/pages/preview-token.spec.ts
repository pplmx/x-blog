/**
 * Token-authenticated read-only preview page.
 *
 * The page must render a draft/scheduled post without any admin session, carry
 * a noindex directive, and show a recoverable invalid/expired state.
 */
import { beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import PreviewPage from "~/pages/preview/[token].vue";
import { mountWithSuspense } from "../admin/helpers.ts";

const { mockUsePreviewPost, mockUseHead, mockSetResponseStatus } = vi.hoisted(() => ({
	mockUsePreviewPost: vi.fn(),
	mockUseHead: vi.fn(),
	mockSetResponseStatus: vi.fn(),
}));

vi.mock("~~/api/public/posts", () => ({
	usePreviewPost: mockUsePreviewPost,
}));

vi.stubGlobal("useRoute", () => ({ params: { token: "tok" } }));
vi.stubGlobal("useHead", mockUseHead);
vi.stubGlobal("setResponseStatus", mockSetResponseStatus);
vi.stubGlobal("useLang", () => ({
	t: (key: string) =>
		({
			"preview.seoTitle": "文章预览 — X-Blog",
			"preview.readOnlyBadge": "只读预览",
			"preview.readOnlyNote": "这是私密预览链接",
			"preview.linkInvalid": "预览链接无效或已过期",
			"preview.backHome": "返回首页",
			"common.action.retry": "重试",
			"post.readingTime": "{count} 分钟",
		})[key] ?? key,
	locale: "zh",
}));

const stubs = {
	Icon: { template: "<svg />" },
	CoverArt: { template: '<div class="cover-stub" />' },
	NuxtLink: { template: "<a><slot /></a>" },
	MarkdownContent: {
		name: "MarkdownContent",
		props: ["content", "imageMetadata"],
		template: '<div class="markdown-stub">{{ content }}</div>',
	},
};

const post = {
	id: 5,
	title: "Draft Post",
	slug: "draft-post",
	language: "en",
	content: "# Heading\n\nbody text",
	excerpt: "preview excerpt",
	published: false,
	pinned: false,
	publish_at: null,
	cover_image: null,
	created_at: "2026-01-01T00:00:00Z",
	updated_at: "2026-01-01T00:00:00Z",
	category: { id: 1, name: "AI", post_count: 1 },
	tags: [{ id: 2, name: "rust", post_count: 1 }],
	series: { id: 3, title: "Deep Dive", slug: "deep-dive" },
};

function mountPreview() {
	return mountWithSuspense(PreviewPage, stubs);
}

describe("Token preview page", () => {
	beforeEach(() => {
		mockUseHead.mockClear();
		mockSetResponseStatus.mockClear();
	});

	it("renders the preview read-only surface without an admin session", async () => {
		mockUsePreviewPost.mockReturnValue({
			data: ref(post),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});

		const wrapper = await mountPreview();

		expect(mockUsePreviewPost).toHaveBeenCalled();
		expect(wrapper.text()).toContain("Draft Post");
		expect(wrapper.text()).toContain("preview excerpt");
		expect(wrapper.text()).toContain("Heading");
		expect(wrapper.text()).toContain("AI");
		expect(wrapper.text()).toContain("rust");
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
		mockUsePreviewPost.mockReturnValue({
			data: ref({ ...post, image_metadata }),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn(),
		});

		const wrapper = await mountPreview();
		const markdown = wrapper.findComponent({ name: "MarkdownContent" });
		expect(markdown.props("imageMetadata")).toEqual(image_metadata);
	});

	it("shows the invalid/expired state when the token cannot be resolved", async () => {
		mockUsePreviewPost.mockReturnValue({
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
