/** PostReferences component tests. */

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vite-plus/test";

import PostReferences from "~~/components/PostReferences.vue";

const stubs = {
	Icon: {
		props: ["icon"],
		template: '<svg class="icon-stub" :data-icon="icon"></svg>',
	},
};

describe("PostReferences", () => {
	it("renders numbered safe external links with their hosts", () => {
		const wrapper = mount(PostReferences, {
			props: {
				references: [
					{
						href: "https://developer.mozilla.org/docs",
						label: "MDN Docs",
						host: "developer.mozilla.org",
					},
					{ href: "https://example.org/paper", label: "Example Paper", host: "example.org" },
				],
			},
			global: { stubs },
		});
		expect(wrapper.find('[data-testid="post-references"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("参考与引用");
		const links = wrapper.findAll('[data-testid="post-reference-link"]');
		expect(links).toHaveLength(2);
		expect(links[0].text()).toBe("MDN Docs");
		expect(links[0].attributes("href")).toBe("https://developer.mozilla.org/docs");
		expect(links[0].attributes("target")).toBe("_blank");
		expect(links[0].attributes("rel")).toBe("noopener noreferrer nofollow");
		expect(wrapper.text()).toContain("developer.mozilla.org");
		expect(wrapper.text()).toContain("1.");
		expect(wrapper.text()).toContain("2.");
	});

	it("renders nothing when there are no references", () => {
		const wrapper = mount(PostReferences, {
			props: { references: [] },
			global: { stubs },
		});
		expect(wrapper.find('[data-testid="post-references"]').exists()).toBe(false);
	});
});
