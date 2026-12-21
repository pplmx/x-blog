import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it } from "vite-plus/test";

import AdminPagination from "~~/components/AdminPagination.vue";

const baseProps = {
	currentPage: 1,
	totalPages: 3,
	pageLabel: "1 / 3",
	prevLabel: "Prev",
	nextLabel: "Next",
};

let wrapper: ReturnType<typeof mount> | undefined;

afterEach(() => {
	wrapper?.unmount();
	wrapper = undefined;
});

describe("AdminPagination", () => {
	it("hides both controls when there is only one page", () => {
		wrapper = mount(AdminPagination, { props: { ...baseProps, totalPages: 1 } });
		expect(wrapper.find("button").exists()).toBe(false);
	});

	it("emits bounded next/previous page changes", async () => {
		wrapper = mount(AdminPagination, { props: baseProps });
		const buttons = wrapper.findAll("button");
		expect(buttons[0]?.attributes("disabled")).toBeDefined();
		expect(buttons[1]?.attributes("disabled")).toBeUndefined();

		await buttons[1]?.trigger("click");
		expect(wrapper.emitted("change")).toEqual([[2]]);
	});

	it("does not emit at bounds or while disabled", async () => {
		wrapper = mount(AdminPagination, {
			props: { ...baseProps, currentPage: 3, disabled: true },
		});
		const buttons = wrapper.findAll("button");
		await buttons[0]?.trigger("click");
		await buttons[1]?.trigger("click");
		expect(wrapper.emitted("change")).toBeUndefined();
	});

	it("forwards test ids and optional status role", () => {
		wrapper = mount(AdminPagination, {
			props: {
				...baseProps,
				pageRoleStatus: true,
				prevTestId: "prev",
				nextTestId: "next",
				pageTestId: "page",
			},
		});
		expect(wrapper.find('[data-testid="prev"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="next"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="page"]').attributes("role")).toBe("status");
	});
});
