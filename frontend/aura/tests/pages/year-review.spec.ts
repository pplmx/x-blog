/** Private year-in-review page tests. */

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

const mockGetYearReview = vi.fn();
vi.mock("~~/api/reader/history", () => ({
	getReaderYearReview: (...args: unknown[]) => mockGetYearReview(...args),
}));

import YearReviewPage from "~/pages/year-review.vue";

const sampleReview = {
	year: 2026,
	available_years: [2026, 2025],
	total_posts: 4,
	total_reading_minutes: 42,
	active_days: 3,
	longest_streak: 2,
	monthly_counts: [1, 2, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
	top_categories: [{ name: "Rust", count: 3 }],
	top_tags: [{ name: "nuxt", count: 2 }],
	top_languages: [{ language: "zh", count: 4 }],
	highlights_count: 5,
	bookmarks_count: 2,
	comments_count: 1,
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
	const wrapper = mount(YearReviewPage, { global: { stubs } });
	wrappers.push(wrapper);
	return wrapper;
}

describe("Year review page", () => {
	beforeEach(() => {
		isAuthenticated.value = true;
		mockGetYearReview.mockReset();
		mockGetYearReview.mockResolvedValue(sampleReview);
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
		expect(wrapper.text()).toContain("登录后查看你的年度阅读回顾");
		expect(mockGetYearReview).not.toHaveBeenCalled();
	});

	it("renders stats, monthly bars, taxonomy, and footprints", async () => {
		const wrapper = mountPage();
		await flushPromises();
		expect(mockGetYearReview).toHaveBeenCalledTimes(1);
		expect(mockGetYearReview.mock.calls[0][0]).toBeUndefined();
		expect(wrapper.find('[data-testid="year-review-year"]').text()).toBe("2026");
		expect(wrapper.find('[data-testid="year-review-posts"]').text()).toContain("4");
		expect(wrapper.find('[data-testid="year-review-minutes"]').text()).toContain("42");
		expect(wrapper.find('[data-testid="year-review-active-days"]').text()).toContain("3");
		expect(wrapper.find('[data-testid="year-review-streak"]').text()).toContain("2");
		expect(wrapper.text()).toContain("Rust");
		expect(wrapper.text()).toContain("nuxt");
		expect(wrapper.text()).toContain("中文");
		expect(wrapper.findAll('[role="img"] div[aria-hidden="true"]')).toHaveLength(12);
		expect(wrapper.text()).toContain("保存摘录");
		expect(wrapper.text()).toContain("5");
		expect(wrapper.text()).toContain("年度回顾仅对当前账号可见");
	});

	it("shows an empty state for a year without reads", async () => {
		mockGetYearReview.mockResolvedValue({ ...sampleReview, total_posts: 0 });
		const wrapper = mountPage();
		await flushPromises();
		expect(wrapper.find('[data-testid="year-review-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("这一年还没有阅读记录");
	});

	it("surfaces a load error and retries", async () => {
		mockGetYearReview.mockRejectedValueOnce(new Error("network"));
		const wrapper = mountPage();
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("年度回顾加载失败");
		await wrapper.find("button").trigger("click");
		await flushPromises();
		expect(mockGetYearReview).toHaveBeenCalledTimes(2);
		expect(wrapper.find('[data-testid="year-review-posts"]').exists()).toBe(true);
	});

	it("switches years and updates the query", async () => {
		mockGetYearReview.mockImplementation(async (year?: number) => ({
			...sampleReview,
			year: year ?? 2026,
			available_years: [2026, 2025],
		}));
		const wrapper = mountPage();
		await flushPromises();
		const select = wrapper.find('[data-testid="year-review-select"]');
		expect(select.findAll("option")).toHaveLength(2);
		await select.setValue("2025");
		await flushPromises();
		expect(mockGetYearReview).toHaveBeenCalledTimes(2);
		expect(mockGetYearReview.mock.calls[1][0]).toBe(2025);
		expect(wrapper.find('[data-testid="year-review-year"]').text()).toBe("2025");
	});
});
