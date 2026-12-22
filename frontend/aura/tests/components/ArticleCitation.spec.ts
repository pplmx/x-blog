/** ArticleCitation tests: tabs, keyboard nav, copying, and failure state. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import ArticleCitation from "~~/components/ArticleCitation.vue";

const stubs = {
	Icon: {
		props: ["icon"],
		template: '<svg class="icon-stub" :data-icon="icon"></svg>',
	},
};

const props = {
	title: "Hello World",
	url: "https://example.com/posts/hello",
	author: "Jane Doe",
	siteName: "X-Blog",
	publishedAt: "2025-03-09T10:00:00Z",
	slug: "hello",
};

describe("ArticleCitation", () => {
	let clipboardSpy: ReturnType<typeof vi.spyOn>;

	beforeEach(() => {
		clipboardSpy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
	});

	afterEach(() => {
		clipboardSpy.mockRestore();
		vi.restoreAllMocks();
	});

	it("switches between APA, MLA, and BibTeX citations", async () => {
		const wrapper = mount(ArticleCitation, { props, global: { stubs } });
		const text = () => wrapper.find('[data-testid="citation-text"]').text();
		expect(wrapper.text()).toContain("引用本文");
		expect(text()).toContain("Jane Doe. (2025, March 9). Hello World.");
		expect(wrapper.find('[data-testid="citation-tab-apa"]').attributes("aria-selected")).toBe(
			"true",
		);

		await wrapper.find('[data-testid="citation-tab-mla"]').trigger("click");
		expect(text()).toContain('"Hello World." X-Blog, 9 Mar. 2025');
		expect(wrapper.find('[data-testid="citation-tab-mla"]').attributes("aria-selected")).toBe(
			"true",
		);

		await wrapper.find('[data-testid="citation-tab-bibtex"]').trigger("click");
		expect(text()).toContain("@misc{hello,");
		expect(text()).toContain("url = {https://example.com/posts/hello}");
	});

	it("supports arrow-key navigation between style tabs", async () => {
		const wrapper = mount(ArticleCitation, { props, global: { stubs } });
		await wrapper
			.find('[data-testid="citation-tab-apa"]')
			.trigger("keydown", { key: "ArrowRight" });
		expect(wrapper.find('[data-testid="citation-tab-mla"]').attributes("aria-selected")).toBe(
			"true",
		);
		await wrapper.find('[data-testid="citation-tab-mla"]').trigger("keydown", { key: "End" });
		expect(wrapper.find('[data-testid="citation-tab-bibtex"]').attributes("aria-selected")).toBe(
			"true",
		);
	});

	it("copies the active citation and announces copies/failures", async () => {
		const wrapper = mount(ArticleCitation, { props, global: { stubs } });
		await wrapper.find('[data-testid="copy-citation"]').trigger("click");
		await flushPromises();
		expect(clipboardSpy).toHaveBeenCalledWith(
			"Jane Doe. (2025, March 9). Hello World. X-Blog. https://example.com/posts/hello",
		);
		expect(wrapper.find('[data-testid="copy-citation"]').text()).toContain("引用已复制");
		expect(wrapper.find('[role="status"]').text()).toContain("引用已复制");

		clipboardSpy.mockRejectedValueOnce(new Error("denied"));
		await wrapper.find('[data-testid="copy-citation"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="copy-citation"]').text()).toContain("复制引用失败");
		expect(wrapper.find('[role="status"]').text()).toContain("复制引用失败");
	});
});
