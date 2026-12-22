/** PostFeedback tests: one-vote persistence, counters, and error recovery. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { nextTick } from "vue";

import PostFeedback from "~~/components/PostFeedback.vue";

const stubs = {
	Icon: {
		props: ["icon"],
		template: '<svg class="icon-stub" :data-icon="icon"></svg>',
	},
};

let calls: Array<{ url: string; options: Record<string, unknown> }>;
let fetchImpl: (url: string, options?: Record<string, unknown>) => Promise<unknown>;

beforeEach(() => {
	calls = [];
	localStorage.clear();
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	fetchImpl = async () => ({ helpful_count: 8, unhelpful_count: 2 });
	vi.stubGlobal("$fetch", (url: string, options: Record<string, unknown> = {}) => {
		calls.push({ url, options });
		return fetchImpl(url, options);
	});
});

afterEach(() => {
	localStorage.clear();
	vi.unstubAllGlobals();
});

describe("PostFeedback", () => {
	it("records one helpful vote, updates counts, and persists the choice", async () => {
		const props = { slug: "hello-world", initialHelpful: 7, initialUnhelpful: 2 };
		const wrapper = mount(PostFeedback, { props, global: { stubs } });
		expect(wrapper.text()).toContain("这篇文章对你有帮助吗？");
		expect(wrapper.find('[data-testid="post-feedback-helpful"]').text()).toContain("7");
		expect(wrapper.find('[data-testid="post-feedback-unhelpful"]').text()).toContain("2");

		await wrapper.find('[data-testid="post-feedback-helpful"]').trigger("click");
		await flushPromises();
		expect(calls[0]).toEqual({
			url: "/api/posts/hello-world/feedback",
			options: {
				baseURL: "https://api.example.test",
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: { helpful: true },
			},
		});
		const helpful = wrapper.find('[data-testid="post-feedback-helpful"]');
		expect(helpful.text()).toContain("8");
		expect(helpful.attributes("aria-pressed")).toBe("true");
		expect(helpful.attributes("disabled")).toBeDefined();
		expect(
			wrapper.find('[data-testid="post-feedback-unhelpful"]').attributes("disabled"),
		).toBeDefined();
		expect(wrapper.find('[data-testid="post-feedback-thanks"]').text()).toContain("感谢反馈！");
		expect(localStorage.getItem("xblog_post_feedback:hello-world")).toBe("helpful");

		// A reload remembers the vote and keeps the buttons locked.
		wrapper.unmount();
		const remounted = mount(PostFeedback, {
			props: { ...props, initialHelpful: 8 },
			global: { stubs },
		});
		await nextTick();
		expect(remounted.find('[data-testid="post-feedback-helpful"]').attributes("aria-pressed")).toBe(
			"true",
		);
		expect(remounted.find('[data-testid="post-feedback-thanks"]').exists()).toBe(true);
		await remounted.find('[data-testid="post-feedback-helpful"]').trigger("click");
		expect(calls).toHaveLength(1);
	});

	it("records an unhelpful vote separately", async () => {
		fetchImpl = async () => ({ helpful_count: 7, unhelpful_count: 3 });
		const wrapper = mount(PostFeedback, {
			props: { slug: "down-vote", initialHelpful: 7, initialUnhelpful: 2 },
			global: { stubs },
		});
		await wrapper.find('[data-testid="post-feedback-unhelpful"]').trigger("click");
		await flushPromises();
		expect(calls[0].options.body).toEqual({ helpful: false });
		expect(wrapper.find('[data-testid="post-feedback-unhelpful"]').text()).toContain("3");
		expect(wrapper.find('[data-testid="post-feedback-unhelpful"]').attributes("aria-pressed")).toBe(
			"true",
		);
		expect(localStorage.getItem("xblog_post_feedback:down-vote")).toBe("unhelpful");
	});

	it("shows an error and allows retry without persisting the failed vote", async () => {
		let attempts = 0;
		fetchImpl = async () => {
			attempts += 1;
			if (attempts === 1) throw new Error("network");
			return { helpful_count: 8, unhelpful_count: 2 };
		};
		const wrapper = mount(PostFeedback, {
			props: { slug: "retry-post", initialHelpful: 7, initialUnhelpful: 2 },
			global: { stubs },
		});
		const button = wrapper.find('[data-testid="post-feedback-helpful"]');
		await button.trigger("click");
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("反馈提交失败，请重试。");
		expect(localStorage.getItem("xblog_post_feedback:retry-post")).toBeNull();
		expect(button.attributes("disabled")).toBeUndefined();

		await button.trigger("click");
		await flushPromises();
		expect(wrapper.find('[role="alert"]').exists()).toBe(false);
		expect(wrapper.find('[data-testid="post-feedback-helpful"]').text()).toContain("8");
		expect(localStorage.getItem("xblog_post_feedback:retry-post")).toBe("helpful");
	});
});
