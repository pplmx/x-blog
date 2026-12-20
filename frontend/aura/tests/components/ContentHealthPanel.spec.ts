/**
 * Admin ContentHealthPanel tests.
 *
 * Covers loading/empty/error states, every finding section, direct navigation
 * links to posts/pages/media/redirect targets, truncation notices, and the
 * refresh action contract.
 */
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vite-plus/test";

import ContentHealthPanel from "~~/components/ContentHealthPanel.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: {
		props: ["to"],
		template: '<a :href="to"><slot /></a>',
	},
};

function emptyReport(overrides: Record<string, any> = {}) {
	return {
		summary: {
			broken_links: 0,
			missing_media: 0,
			missing_alt_text: 0,
			unreferenced_uploads: 0,
			stale_drafts: 0,
			stale_page_drafts: 0,
			invalid_redirects: 0,
			total: 0,
			...overrides.summary,
		},
		limits: { finding_limit: 50, stale_draft_days: 30 },
		broken_links: [],
		missing_media: [],
		missing_alt_text: [],
		unreferenced_uploads: [],
		stale_drafts: [],
		stale_page_drafts: [],
		invalid_redirects: [],
		...overrides,
	};
}

const populatedReport = emptyReport({
	summary: {
		broken_links: 2,
		missing_media: 1,
		missing_alt_text: 1,
		unreferenced_uploads: 1,
		stale_drafts: 1,
		stale_page_drafts: 1,
		invalid_redirects: 1,
		total: 8,
	},
	broken_links: [
		{
			source_kind: "post",
			source_id: 7,
			source_title: "Source Post",
			source_slug: "source",
			target: "/posts/missing",
			reason: "missing",
		},
		{
			source_kind: "page",
			source_id: 3,
			source_title: "Privacy",
			source_slug: "privacy",
			target: "/posts/draft",
			reason: "unpublished",
		},
	],
	missing_media: [
		{
			source_kind: "post",
			source_id: 7,
			source_title: "Source Post",
			source_slug: "source",
			url: "/static/uploads/2026/01/00000000-0000-0000-0000-000000000001.png",
		},
	],
	missing_alt_text: [
		{
			source_kind: "post",
			source_id: 7,
			source_title: "Source Post",
			source_slug: "source",
			src: "/static/uploads/2026/01/alt.png",
		},
	],
	unreferenced_uploads: [
		{
			url: "/static/uploads/2026/01/unused image.png",
			filename: "unused image.png",
		},
	],
	stale_drafts: [
		{
			post_id: 9,
			title: "Old Draft",
			slug: "old-draft",
			last_updated_at: "2020-01-01T00:00:00",
			age_days: 40,
		},
	],
	stale_page_drafts: [
		{
			page_id: 4,
			title: "Old Page Draft",
			slug: "old-page-draft",
			last_updated_at: "2020-01-01T00:00:00",
			age_days: 33,
		},
	],
	invalid_redirects: [
		{
			id: 1,
			kind: "post",
			old_slug: "old-slug",
			new_slug: "new-slug",
			target: "/posts/new-slug",
			reason: "target_missing",
			target_id: 5,
		},
	],
});

function mountPanel(props: Record<string, any>) {
	return mount(ContentHealthPanel, { props, global: { stubs } });
}

describe("ContentHealthPanel", () => {
	it("renders the initial loading state", () => {
		const wrapper = mountPanel({ report: null, pending: true });
		expect(wrapper.text()).toContain("正在扫描内容健康");
		expect(wrapper.find("button").attributes("disabled")).toBeDefined();
	});

	it("renders an error state with a retry action", async () => {
		const wrapper = mountPanel({
			report: null,
			error: { status: 500, data: {} },
		});
		expect(wrapper.text()).toContain("内容健康检查加载失败，请重试。");
		const retry = wrapper.findAll("button").find((button) => button.text().includes("刷新"));
		await retry?.trigger("click");
		expect(wrapper.emitted("refresh")).toHaveLength(1);
	});

	it("renders the empty healthy-content state", () => {
		const wrapper = mountPanel({ report: emptyReport(), pending: false });
		expect(wrapper.text()).toContain("内容状态良好");
		expect(wrapper.text()).not.toContain("失效内部链接");
	});

	it("renders every finding section with direct admin links", () => {
		const wrapper = mountPanel({ report: populatedReport, pending: false });
		expect(wrapper.text()).toContain("Source Post");
		expect(wrapper.text()).toContain("目标不存在");
		expect(wrapper.text()).toContain("目标未发布");
		expect(wrapper.text()).toContain("超过 30 天未更新的草稿");
		expect(wrapper.text()).toContain("40 天未更新");
		expect(wrapper.text()).toContain("超过 30 天未更新的页面草稿");
		expect(wrapper.text()).toContain("Old Page Draft");
		expect(wrapper.text()).toContain("33 天未更新");
		expect(wrapper.text()).toContain("重定向目标不存在");
		expect(
			wrapper
				.findAll('a[href="/admin/pages"]')
				.some((link) => link.text().includes("Old Page Draft")),
		).toBe(true);

		expect(wrapper.find('a[href="/admin/posts/7"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/admin/pages"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/admin/media"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/admin/media?q=unused%20image.png"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/admin/posts/9"]').exists()).toBe(true);
		expect(wrapper.find('a[href="/admin/posts/5"]').exists()).toBe(true);
	});

	it("links redirect findings to the kind's management area when no target exists", () => {
		const report = emptyReport({
			summary: { invalid_redirects: 1, total: 1 },
			invalid_redirects: [
				{
					id: 2,
					kind: "series",
					old_slug: "old",
					new_slug: "gone",
					target: "/series/gone",
					reason: "target_missing",
					target_id: null,
				},
			],
		});
		const wrapper = mountPanel({ report, pending: false });
		expect(wrapper.find('a[href="/admin/series"]').exists()).toBe(true);
	});

	it("shows a truncation notice when findings are capped", () => {
		const report = emptyReport({
			summary: { broken_links: 60, total: 60 },
			broken_links: [
				{
					source_kind: "post",
					source_id: 1,
					source_title: "Source",
					source_slug: "source",
					target: "/posts/x",
					reason: "missing",
				},
			],
		});
		const wrapper = mountPanel({ report, pending: false });
		expect(wrapper.text()).toContain("仅显示前 1 项，共 60 项。");
	});

	it("keeps the last report visible when a refresh fails", () => {
		const wrapper = mountPanel({
			report: populatedReport,
			error: new Error("network down"),
			pending: false,
		});
		expect(wrapper.text()).toContain("network down");
		expect(wrapper.text()).toContain("Source Post");
	});

	it("emits refresh from the header button", async () => {
		const wrapper = mountPanel({ report: populatedReport, pending: false });
		const refresh = wrapper.findAll("button").find((button) => button.text().includes("刷新"));
		await refresh?.trigger("click");
		expect(wrapper.emitted("refresh")).toHaveLength(1);
	});
});
