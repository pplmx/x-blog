/** ArticleListen tests: playback, chunk sequencing, pause/stop, errors, fallback. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import ArticleListen from "~~/components/ArticleListen.vue";

const stubs = {
	Icon: {
		props: ["icon"],
		template: '<svg class="icon-stub" :data-icon="icon"></svg>',
	},
};

class FakeUtterance {
	text: string;
	lang = "";
	voice: SpeechSynthesisVoice | null = null;
	onend: (() => void) | null = null;
	onerror: ((event: { error: string }) => void) | null = null;

	constructor(text: string) {
		this.text = text;
		instances.push(this);
	}
}

let instances: FakeUtterance[];
let synth: {
	speak: ReturnType<typeof vi.fn>;
	cancel: ReturnType<typeof vi.fn>;
	pause: ReturnType<typeof vi.fn>;
	resume: ReturnType<typeof vi.fn>;
	getVoices: ReturnType<typeof vi.fn>;
};

beforeEach(() => {
	instances = [];
	synth = {
		speak: vi.fn(),
		cancel: vi.fn(),
		pause: vi.fn(),
		resume: vi.fn(),
		getVoices: vi.fn(() => [{ lang: "en-US", name: "Test English" }]),
	};
	vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
	vi.stubGlobal("speechSynthesis", synth);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("ArticleListen", () => {
	it("reads article Markdown with the right language and voice", async () => {
		const wrapper = mount(ArticleListen, {
			props: { markdown: "# Title\n\nThis is **spoken** text.", language: "en" },
			global: { stubs },
		});
		await flushPromises();
		const toggle = wrapper.find('[data-testid="listen-toggle"]');
		expect(toggle.exists()).toBe(true);
		expect(toggle.text()).toContain("朗读");

		await toggle.trigger("click");
		expect(synth.speak).toHaveBeenCalledTimes(1);
		expect(instances[0].text).toBe("Title This is spoken text.");
		expect(instances[0].lang).toBe("en-US");
		expect(instances[0].voice?.lang).toBe("en-US");
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("暂停");
		expect(wrapper.find('[data-testid="listen-stop"]').exists()).toBe(true);
		expect(wrapper.find('[role="status"]').text()).toContain("正在朗读文章");
	});

	it("sequences multiple chunks and returns to idle after the last chunk", async () => {
		const markdown = `${"A".repeat(120)}. ${"B".repeat(120)}.`;
		const wrapper = mount(ArticleListen, {
			props: { markdown, language: "en" },
			global: { stubs },
		});
		await flushPromises();
		await wrapper.find('[data-testid="listen-toggle"]').trigger("click");
		expect(synth.speak).toHaveBeenCalledTimes(1);
		expect(instances[0].text).toBe(`${"A".repeat(120)}.`);

		instances[0].onend?.();
		expect(synth.speak).toHaveBeenCalledTimes(2);
		expect(instances[1].text).toBe(`${"B".repeat(120)}.`);

		instances[1].onend?.();
		await flushPromises();
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("朗读");
		expect(wrapper.find('[data-testid="listen-stop"]').exists()).toBe(false);
	});

	it("supports pause, resume, and stop", async () => {
		const wrapper = mount(ArticleListen, {
			props: { markdown: "A paragraph to read.", language: "zh" },
			global: { stubs },
		});
		await flushPromises();
		const toggle = wrapper.find('[data-testid="listen-toggle"]');
		await toggle.trigger("click");
		expect(synth.speak).toHaveBeenCalledTimes(1);

		await toggle.trigger("click");
		expect(synth.pause).toHaveBeenCalledTimes(1);
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("继续");
		expect(wrapper.find('[role="status"]').text()).toContain("朗读已暂停");

		await toggle.trigger("click");
		expect(synth.resume).toHaveBeenCalledTimes(1);
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("暂停");

		synth.cancel.mockClear();
		await wrapper.find('[data-testid="listen-stop"]').trigger("click");
		expect(synth.cancel).toHaveBeenCalledTimes(1);
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("朗读");
		expect(wrapper.find('[data-testid="listen-stop"]').exists()).toBe(false);
	});

	it("shows an error and allows retry when speech fails", async () => {
		const wrapper = mount(ArticleListen, {
			props: { markdown: "Readable article body.", language: "zh" },
			global: { stubs },
		});
		await flushPromises();
		await wrapper.find('[data-testid="listen-toggle"]').trigger("click");
		instances[0].onerror?.({ error: "network" });
		await flushPromises();
		expect(wrapper.find('[role="alert"]').text()).toContain("朗读不可用，请检查浏览器的语音设置。");
		expect(wrapper.find('[data-testid="listen-toggle"]').text()).toContain("朗读");

		await wrapper.find('[data-testid="listen-toggle"]').trigger("click");
		expect(synth.speak).toHaveBeenCalledTimes(2);
		expect(wrapper.find('[role="alert"]').exists()).toBe(false);
	});

	it("renders nothing when speech synthesis is unavailable or content is empty", async () => {
		vi.stubGlobal("speechSynthesis", undefined);
		const unsupported = mount(ArticleListen, {
			props: { markdown: "Article body", language: "en" },
			global: { stubs },
		});
		await flushPromises();
		expect(unsupported.find('[data-testid="article-listen"]').exists()).toBe(false);

		vi.stubGlobal("speechSynthesis", synth);
		const empty = mount(ArticleListen, {
			props: { markdown: "", language: "en" },
			global: { stubs },
		});
		await flushPromises();
		expect(empty.find('[data-testid="article-listen"]').exists()).toBe(false);
	});

	it("cancels speech on unmount", async () => {
		const wrapper = mount(ArticleListen, {
			props: { markdown: "Article body.", language: "en" },
			global: { stubs },
		});
		await flushPromises();
		await wrapper.find('[data-testid="listen-toggle"]').trigger("click");
		synth.cancel.mockClear();
		wrapper.unmount();
		expect(synth.cancel).toHaveBeenCalledTimes(1);
	});
});
