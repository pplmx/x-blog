/** Private monthly reading review page tests. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

const isAuthenticated = ref(true);

vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({
		isAuthenticated,
		logout: vi.fn(),
		isStaleSession: (cause: unknown) => (cause as { stale?: boolean } | undefined)?.stale === true,
	}),
}));
vi.mock("~~/composables/useSeo", () => ({ useSeo: vi.fn() }));

const mockGetMonthReview = vi.fn();
vi.mock("~~/api/reader/history", () => ({
	getReaderMonthReview: (...args: unknown[]) => mockGetMonthReview(...args),
}));

import MonthReviewPage from "~/pages/month-review.vue";

const sampleReview = {
	year: 2026,
	month: 2,
	available_months: ["2026-02", "2026-01"],
	total_posts: 4,
	total_reading_minutes: 42,
	active_days: 3,
	longest_streak: 2,
	top_categories: [{ name: "Rust", count: 3 }],
	top_tags: [{ name: "nuxt", count: 2 }],
	top_languages: [{ language: "zh", count: 4 }],
	highlights_count: 5,
	bookmarks_count: 2,
	comments_count: 1,
	previous_total_posts: 2,
	previous_total_reading_minutes: 15,
};

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: {
		props: ["to"],
		template: '<a class="nuxt-link-stub"><slot/></a>',
	},
};

const wrappers: ReturnType<typeof mount>[] = [];

function mountPage() {
	const wrapper = mount(MonthReviewPage, { global: { stubs } });
	wrappers.push(wrapper);
	return wrapper;
}

describe("Month review page", () => {
	beforeEach(() => {
		isAuthenticated.value = true;
		mockGetMonthReview.mockReset();
		mockGetMonthReview.mockResolvedValue(sampleReview);
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		vi.stubGlobal(
			"navigateTo",
			vi.fn(async () => undefined),
		);
	});

	afterEach(() => {
		for (const wrapper of wrappers) wrapper.unmount();
		wrappers.length = 0;
		vi.unstubAllGlobals();
	});

	it("shows a sign-in prompt for guests without fetching", async () => {
		isAuthenticated.value = false;
		const wrapper = mountPage();
		await flushPromises();
		expect(wrapper.text()).toContain("登录后查看你的月度阅读回顾");
		expect(mockGetMonthReview).not.toHaveBeenCalled();
	});

	it("renders stats, previous-month comparison, taxonomy and footprints", async () => {
		const wrapper = mountPage();
		await flushPromises();
		expect(mockGetMonthReview).toHaveBeenCalledTimes(1);
		expect(mockGetMonthReview.mock.calls[0][0]).toBeUndefined();
		expect(mockGetMonthReview.mock.calls[0][1]).toBeUndefined();
		expect(wrapper.find('[data-testid="month-review-label"]').text()).toBe("2026年2月");
		expect(wrapper.find('[data-testid="month-review-posts"]').text()).toContain("4");
		expect(wrapper.find('[data-testid="month-review-minutes"]').text()).toContain("42");
		expect(wrapper.find('[data-testid="month-review-active-days"]').text()).toContain("3");
		expect(wrapper.find('[data-testid="month-review-streak"]').text()).toContain("2");
		expect(wrapper.find('[data-testid="month-review-previous"]').text()).toContain("2 篇");
		expect(wrapper.find('[data-testid="month-review-previous"]').text()).toContain("15 分钟");
		expect(wrapper.text()).toContain("Rust");
		expect(wrapper.text()).toContain("nuxt");
		expect(wrapper.text()).toContain("中文");
		expect(wrapper.text()).toContain("保存摘录");
		expect(wrapper.text()).toContain("月度回顾仅对当前账号可见");
	});

	it("shows an empty state for a month without reads", async () => {
		mockGetMonthReview.mockResolvedValue({ ...sampleReview, total_posts: 0 });
		const wrapper = mountPage();
		await flushPromises();
		expect(wrapper.find('[data-testid="month-review-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("这个月还没有阅读记录");
	});

	it("surfaces a load error and retries", async () => {
		mockGetMonthReview.mockRejectedValueOnce(new Error("network"));
		const wrapper = mountPage();
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("月度回顾加载失败");
		await wrapper.find("button").trigger("click");
		await flushPromises();
		expect(mockGetMonthReview).toHaveBeenCalledTimes(2);
		expect(wrapper.find('[data-testid="month-review-posts"]').exists()).toBe(true);
	});

	it("switches months, fetches the selected month and updates the query", async () => {
		mockGetMonthReview.mockImplementation(async (year?: number, month?: number) => ({
			...sampleReview,
			year: year ?? 2026,
			month: month ?? 2,
		}));
		const wrapper = mountPage();
		await flushPromises();
		const select = wrapper.find('[data-testid="month-review-select"]');
		expect(select.findAll("option")).toHaveLength(2);
		await select.setValue("2026-01");
		await flushPromises();
		expect(mockGetMonthReview).toHaveBeenCalledTimes(2);
		expect(mockGetMonthReview.mock.calls[1][0]).toBe(2026);
		expect(mockGetMonthReview.mock.calls[1][1]).toBe(1);
		expect(wrapper.find('[data-testid="month-review-label"]').text()).toBe("2026年1月");
		expect(globalThis.navigateTo).toHaveBeenCalledWith(
			{ query: { month: "2026-01" } },
			{ replace: true },
		);
	});
});
