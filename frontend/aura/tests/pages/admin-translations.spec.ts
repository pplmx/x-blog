/**
 * Admin translation health page tests.
 *
 * Covers coverage counts, finding context/links, client-side issue filtering,
 * the create-missing-translation action (delegating to the existing draft
 * endpoint), and loading/empty/error/refresh states.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("navigateTo", vi.fn());

const getHealthMock = vi.fn();
const createDraftMock = vi.fn();

vi.mock("~~/api/admin/translations", () => ({
	getTranslationHealth: (...args: unknown[]) => getHealthMock(...args),
}));
vi.mock("~~/api/admin/posts", () => ({
	createTranslationDraft: (...args: unknown[]) => createDraftMock(...args),
}));

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: { props: ["to"], template: '<a :href="to"><slot /></a>' },
};

function makePost(overrides: Record<string, unknown> = {}) {
	return {
		id: 1,
		title: "中文标题",
		slug: "zh-post",
		language: "zh",
		status: "published",
		published: true,
		publish_at: null,
		created_at: "2026-01-01T00:00:00",
		updated_at: "2026-01-01T00:00:00",
		editor_path: "/admin/posts/1",
		...overrides,
	};
}

function makeReport(overrides: Record<string, unknown> = {}) {
	return {
		drift_threshold_hours: 24,
		coverage: {
			total_groups: 4,
			total_posts: 6,
			complete_groups: 2,
			healthy_groups: 1,
			flagged_groups: 3,
			missing_counterpart_groups: 1,
			visibility_mismatch_groups: 1,
			drift_groups: 1,
		},
		findings: [
			{
				group_key: null,
				issues: ["missing_counterpart"],
				missing_languages: ["en"],
				drift_seconds: null,
				posts: [makePost({ id: 1, title: "只有中文", slug: "solo-zh" })],
			},
			{
				group_key: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
				issues: ["visibility_mismatch", "drift"],
				missing_languages: [],
				drift_seconds: 90000,
				posts: [
					makePost({
						id: 2,
						title: "English draft",
						slug: "pair-en",
						language: "en",
						status: "draft",
						published: false,
						editor_path: "/admin/posts/2",
					}),
					makePost({
						id: 3,
						title: "中文已发布",
						slug: "pair-zh",
						editor_path: "/admin/posts/3",
					}),
				],
			},
		],
		...overrides,
	};
}

let Page: unknown;
async function mountPage() {
	Page = Page ?? (await import("~/pages/admin/translations.vue")).default;
	return mount(Page as never, { global: { stubs } });
}

beforeEach(() => {
	getHealthMock.mockReset();
	createDraftMock.mockReset();
});

afterEach(() => {
	vi.clearAllMocks();
	vi.stubGlobal("definePageMeta", vi.fn());
	vi.stubGlobal("useHead", vi.fn());
	vi.stubGlobal("navigateTo", vi.fn());
});

describe("Admin translation health page", () => {
	it("shows a loading state while the report is pending", async () => {
		let resolveReport: (value: unknown) => void = () => {};
		getHealthMock.mockReturnValue(
			new Promise((resolve) => {
				resolveReport = resolve;
			}),
		);
		const wrapper = await mountPage();
		expect(wrapper.find('[data-testid="translations-loading"]').exists()).toBe(true);
		resolveReport(makeReport());
		await flushPromises();
		expect(wrapper.find('[data-testid="translations-loading"]').exists()).toBe(false);
		expect(wrapper.find('[data-testid="translations-coverage"]').exists()).toBe(true);
	});

	it("renders coverage counts and finding context with editor links", async () => {
		getHealthMock.mockResolvedValue(makeReport());
		const wrapper = await mountPage();
		await flushPromises();

		const totalCard = wrapper.find('[data-coverage-key="total_groups"]');
		expect(totalCard.text()).toContain("4");
		const flaggedCard = wrapper.find('[data-coverage-key="flagged_groups"]');
		expect(flaggedCard.text()).toContain("3");

		const findings = wrapper.findAll('[data-testid="translation-finding"]');
		expect(findings).toHaveLength(2);
		expect(wrapper.text()).toContain("只有中文");
		expect(wrapper.text()).toContain("solo-zh");
		expect(wrapper.text()).toContain("已发布");
		expect(wrapper.text()).toContain("草稿");
		expect(wrapper.text()).toContain("可见性不一致");
		expect(wrapper.text()).toContain("内容过期");
		const links = wrapper.findAll('[data-testid="translation-post-link"]');
		expect(links[0].attributes("href")).toBe("/admin/posts/1");
		expect(links[1].attributes("href")).toBe("/admin/posts/2");
		const openLinks = wrapper.findAll('[data-testid="translation-open-post"]');
		expect(openLinks[0].attributes("href")).toBe("/admin/posts/1");
	});

	it("shows the empty state when every group is clean", async () => {
		getHealthMock.mockResolvedValue(makeReport({ findings: [] }));
		const wrapper = await mountPage();
		await flushPromises();

		expect(wrapper.find('[data-testid="translations-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("所有翻译分组均正常");
		expect(wrapper.findAll('[data-testid="translation-finding"]')).toHaveLength(0);
	});

	it("filters findings by issue type", async () => {
		getHealthMock.mockResolvedValue(makeReport());
		const wrapper = await mountPage();
		await flushPromises();

		await wrapper.find('[data-testid="translations-filter-drift"]').trigger("click");
		let findings = wrapper.findAll('[data-testid="translation-finding"]');
		expect(findings).toHaveLength(1);
		expect(findings[0].text()).toContain("中文已发布");

		await wrapper.find('[data-testid="translations-filter-missing_counterpart"]').trigger("click");
		findings = wrapper.findAll('[data-testid="translation-finding"]');
		expect(findings).toHaveLength(1);
		expect(findings[0].text()).toContain("只有中文");

		await wrapper.find('[data-testid="translations-filter-all"]').trigger("click");
		expect(wrapper.findAll('[data-testid="translation-finding"]')).toHaveLength(2);
	});

	it("shows an empty-filter state when the selected filter has no matches", async () => {
		getHealthMock.mockResolvedValue(
			makeReport({
				findings: [
					{
						group_key: null,
						issues: ["missing_counterpart"],
						missing_languages: ["en"],
						drift_seconds: null,
						posts: [makePost()],
					},
				],
			}),
		);
		const wrapper = await mountPage();
		await flushPromises();

		await wrapper.find('[data-testid="translations-filter-drift"]').trigger("click");
		expect(wrapper.find('[data-testid="translations-empty-filter"]').exists()).toBe(true);
	});

	it("surfaces a load error and retries via refresh", async () => {
		getHealthMock.mockRejectedValueOnce({ status: 500, data: {} });
		const wrapper = await mountPage();
		await flushPromises();

		expect(wrapper.find('[data-testid="translations-error"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("加载翻译健康度报告失败");

		getHealthMock.mockResolvedValueOnce(makeReport());
		await wrapper.find('[data-testid="translations-retry"]').trigger("click");
		await flushPromises();

		expect(wrapper.find('[data-testid="translations-error"]').exists()).toBe(false);
		expect(wrapper.findAll('[data-testid="translation-finding"]')).toHaveLength(2);
		expect(getHealthMock).toHaveBeenCalledTimes(2);
	});

	it("refreshes the report from the header button", async () => {
		getHealthMock.mockResolvedValueOnce(makeReport({ findings: [] }));
		const wrapper = await mountPage();
		await flushPromises();
		expect(wrapper.find('[data-testid="translations-empty"]').exists()).toBe(true);

		getHealthMock.mockResolvedValueOnce(makeReport());
		await wrapper.find('[data-testid="translations-refresh"]').trigger("click");
		await flushPromises();

		expect(getHealthMock).toHaveBeenCalledTimes(2);
		expect(wrapper.findAll('[data-testid="translation-finding"]')).toHaveLength(2);
	});

	it("creates the missing translation draft through the existing endpoint and navigates to it", async () => {
		getHealthMock.mockResolvedValue(makeReport());
		createDraftMock.mockResolvedValue({ id: 99, language: "en" });
		const wrapper = await mountPage();
		await flushPromises();

		const createButtons = wrapper.findAll('[data-testid="create-translation"]');
		expect(createButtons).toHaveLength(1);
		await createButtons[0].trigger("click");
		await flushPromises();

		expect(createDraftMock).toHaveBeenCalledWith(1, "en");
		expect(globalThis.navigateTo).toHaveBeenCalledWith("/admin/posts/99");
	});

	it("surfaces an action error when creating the missing draft fails", async () => {
		getHealthMock.mockResolvedValue(makeReport());
		createDraftMock.mockRejectedValue({ status: 422, data: {} });
		const wrapper = await mountPage();
		await flushPromises();

		await wrapper.find('[data-testid="create-translation"]').trigger("click");
		await flushPromises();

		const alert = wrapper.find('[data-testid="translations-action-error"]');
		expect(alert.exists()).toBe(true);
		expect(alert.text()).toContain("创建翻译草稿失败");
		expect(globalThis.navigateTo).not.toHaveBeenCalled();
	});
});
