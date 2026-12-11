/** Reader /reset-password page tests. */

import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vite-plus/test";

// The page calls useReaderAuth().resetPassword() (dynamic-imported API behind it).
const resetPassword = vi.fn();
vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({ resetPassword }),
}));

vi.mock("~~/composables/useSeo", () => ({ useSeo: vi.fn() }));

let routeQuery: Record<string, unknown> = {};
vi.stubGlobal("useRoute", () => ({ query: routeQuery }));

import ReserPassword from "~/pages/reset-password.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: {
		name: "NuxtLinkStub",
		props: ["to"],
		template: '<a class="nuxt-link-stub" :href="to"><slot /></a>',
	},
};

const navigateTo = vi.fn().mockResolvedValue(undefined);
vi.stubGlobal("navigateTo", navigateTo);

function mountPage(query: Record<string, unknown> = {}) {
	routeQuery = query;
	return mount(ReserPassword, { global: { stubs } });
}

describe("reset-password page", () => {
	it("shows the invalid-link message when no token is present", () => {
		const wrapper = mountPage({});
		expect(wrapper.text()).toContain("重置链接无效或已过期");
		expect(wrapper.find("form").exists()).toBe(false);
	});

	it("lets the reader reveal each new password field", async () => {
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const [first, second] = wrapper.findAll("input");
		expect(first.attributes("type")).toBe("password");
		expect(second.attributes("type")).toBe("password");

		const toggles = wrapper
			.findAll("button")
			.filter((b) => b.attributes("aria-label") === "显示密码");
		expect(toggles).toHaveLength(2);

		await toggles[0].trigger("click");
		expect(first.attributes("type")).toBe("text");
		expect(second.attributes("type")).toBe("password");

		await toggles[1].trigger("click");
		expect(second.attributes("type")).toBe("text");
	});

	it("redeems the token with matching passwords and signs the reader in", async () => {
		resetPassword.mockResolvedValue({ access_token: "x", reader: { email: "ana@example.test" } });
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const inputs = wrapper.findAll('input[type="password"]');
		await inputs[0].setValue("brandnew456");
		await inputs[1].setValue("brandnew456");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(resetPassword).toHaveBeenCalledWith("abc.def.ghi", "brandnew456");
		expect(navigateTo).toHaveBeenCalledWith("/account", { replace: true });
	});

	it("requires re-login instead of auto-login when 2FA is enabled", async () => {
		resetPassword.mockResolvedValue({ two_factor_required: true, reader: {} });
		navigateTo.mockClear();
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const inputs = wrapper.findAll('input[type="password"]');
		await inputs[0].setValue("brandnew456");
		await inputs[1].setValue("brandnew456");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(navigateTo).not.toHaveBeenCalled();
		expect(wrapper.text()).toContain("密码已更新");
		const hrefs = wrapper.findAll("a.nuxt-link-stub").map((a) => a.attributes("href"));
		expect(hrefs).toContain("/login");
	});

	it("does not submit when the passwords do not match", async () => {
		resetPassword.mockClear();
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const inputs = wrapper.findAll('input[type="password"]');
		await inputs[0].setValue("brandnew456");
		await inputs[1].setValue("different99");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(resetPassword).not.toHaveBeenCalled();
		expect(wrapper.text()).toContain("两次输入的密码不一致");
	});

	it("surfaces a 400 (used/expired token) as the invalid-link error", async () => {
		const wrapped = Object.assign(new Error("Invalid or expired reset link"), { statusCode: 400 });
		resetPassword.mockRejectedValue(wrapped);
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const inputs = wrapper.findAll('input[type="password"]');
		await inputs[0].setValue("brandnew456");
		await inputs[1].setValue("brandnew456");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(wrapper.text()).toContain("重置链接无效或已过期");
	});

	// Deep-dive finding: the footer link is labeled "Back to login" but used to
	// point at /forgot-password when a token was present. A token-bearing landing
	// is still a login-page visit (or a spent-link 400) — /login for both states.
	it("shows the success state instead of a blank page if navigation fails ", async () => {
		// The reader is signed in under the fresh session; a rejecting
		// navigateTo must not be misreported as a network failure — the done
		// success block carries them.
		resetPassword.mockResolvedValue({ access_token: "x", reader: {} });
		navigateTo.mockRejectedValueOnce(new Error("navigation failed"));
		const wrapper = mountPage({ token: "abc.def.ghi" });
		const inputs = wrapper.findAll('input[type="password"]');
		await inputs[0].setValue("brandnew456");
		await inputs[1].setValue("brandnew456");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(wrapper.text()).toContain("密码已重置");
		expect(wrapper.find("form").exists()).toBe(false);
		// Success block offers the /account route (the other stub is the footer
		// "Back to login" link).
		const hrefs = wrapper.findAll("a.nuxt-link-stub").map((a) => a.attributes("href"));
		expect(hrefs).toContain("/account");
	});

	it("links 'Back to login' toward /login when a token is present", () => {
		const wrapper = mountPage({ token: "abc.def.ghi" });
		expect(wrapper.text()).toContain("返回登录");
		expect(wrapper.find("a.nuxt-link-stub").attributes("href")).toBe("/login");
	});

	it("links 'Back to login' toward /login in the no-token state too", () => {
		const wrapper = mountPage({});
		expect(wrapper.find("a.nuxt-link-stub").attributes("href")).toBe("/login");
	});
});
