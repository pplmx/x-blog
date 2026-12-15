import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { nextTick, reactive } from "vue";

import LanguageFilter from "~~/components/LanguageFilter.vue";
import { translate } from "~~/composables/i18n";

function mountFilter(query: Record<string, unknown> = {}) {
	const route = reactive({ query: { ...query } as Record<string, unknown> });
	const navigateTo = vi.fn((to: { query?: Record<string, unknown> }) => {
		if (to?.query) route.query = to.query;
	});
	vi.stubGlobal("useRoute", () => route);
	vi.stubGlobal("navigateTo", navigateTo);
	const wrapper = mount(LanguageFilter);
	return { wrapper, route, navigateTo };
}

describe("LanguageFilter", () => {
	afterEach(() => {
		Object.defineProperty(window.navigator, "language", { value: "zh-CN", configurable: true });
		vi.unstubAllGlobals();
	});

	it("renders all three options and reflects the URL-selected language", () => {
		const { wrapper } = mountFilter({ lang: "en" });
		const buttons = wrapper.findAll("button");
		expect(buttons.map((b) => b.text())).toEqual(["全部", "中文", "English"]);
		expect(buttons[0].attributes("aria-pressed")).toBe("false");
		expect(buttons[1].attributes("aria-pressed")).toBe("false");
		expect(buttons[2].attributes("aria-pressed")).toBe("true");
	});

	it("honors SSR/URL state and treats invalid language values as all", async () => {
		const { wrapper, route } = mountFilter({ lang: "zh" });
		expect(wrapper.findAll("button")[1].attributes("aria-pressed")).toBe("true");

		route.query = { lang: "fr" };
		await nextTick();
		const buttons = wrapper.findAll("button");
		expect(buttons[0].attributes("aria-pressed")).toBe("true");
		expect(buttons[1].attributes("aria-pressed")).toBe("false");
	});

	it("updates the URL, preserves other params, and resets page to 1", async () => {
		const { wrapper, navigateTo } = mountFilter({
			category_id: "2",
			tag_id: "7",
			page: "3",
			lang: "zh",
		});

		await wrapper.findAll("button")[2].trigger("click");
		await flushPromises();
		expect(navigateTo).toHaveBeenLastCalledWith({
			query: { category_id: "2", tag_id: "7", lang: "en" },
		});

		await wrapper.findAll("button")[0].trigger("click");
		await flushPromises();
		expect(navigateTo).toHaveBeenLastCalledWith({
			query: { category_id: "2", tag_id: "7" },
		});
	});

	it("localizes the All label and empty-state copy for the UI locale", async () => {
		Object.defineProperty(window.navigator, "language", { value: "en-US", configurable: true });
		const { wrapper } = mountFilter();
		await nextTick();
		expect(wrapper.findAll("button")[0].text()).toBe("All");
		expect(translate("en", "languageFilter.empty.zh")).toBe("No Chinese articles yet");
		expect(translate("zh", "languageFilter.empty.en")).toBe("暂无英文文章");
	});
});
