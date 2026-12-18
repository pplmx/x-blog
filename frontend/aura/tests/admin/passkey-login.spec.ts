/** Admin login page: passkey button visibility and sign-in flow. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { NuxtLinkStub } from "./helpers.ts";

const {
	mockLogin,
	mockAdminLoginRequest,
	mockLoginWithPasskey,
	mockPasskeysSupported,
	mockIsCancellation,
} = vi.hoisted(() => ({
	mockLogin: vi.fn(),
	mockAdminLoginRequest: vi.fn(),
	mockLoginWithPasskey: vi.fn(),
	mockPasskeysSupported: vi.fn(),
	mockIsCancellation: vi.fn(),
}));

vi.mock("~~/api/admin/auth", () => ({
	adminLogin2FA: vi.fn(),
}));
vi.mock("~~/api/admin/users", () => ({
	getCurrentAdmin: vi.fn().mockResolvedValue({ role: "superuser" }),
}));
vi.mock("~/composables/useAdminAuth", () => ({
	useAdminAuth: () => ({
		login: mockLogin,
		isAuthenticated: ref(false),
		logout: vi.fn(),
	}),
	adminLoginRequest: mockAdminLoginRequest,
}));
vi.mock("~~/composables/usePasskeys", () => ({
	loginWithPasskey: mockLoginWithPasskey,
	passkeysSupported: mockPasskeysSupported,
	isPasskeyCancellation: mockIsCancellation,
}));

vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("useRoute", () => ({ params: {}, query: {} }));

const IconStub = { template: '<svg class="iconstub" />' };

async function loadPage() {
	const { default: LoginPage } = await import("@/pages/admin/login.vue");
	return LoginPage;
}

describe("Admin passkey login", () => {
	afterEach(() => {
		vi.clearAllMocks();
	});

	it("hides the passkey button when unsupported", async () => {
		mockPasskeysSupported.mockReturnValue(false);
		const Page = await loadPage();
		const wrapper = mount(Page, {
			global: { stubs: { NuxtLink: NuxtLinkStub, Icon: IconStub } },
		});
		await flushPromises();
		expect(wrapper.find('[data-testid="passkey-login"]').exists()).toBe(false);
	});

	it("signs in with a passkey and stores the returned token", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockLoginWithPasskey.mockResolvedValue({ access_token: "passkey-jwt", token_type: "bearer" });
		const Page = await loadPage();
		const wrapper = mount(Page, {
			global: { stubs: { NuxtLink: NuxtLinkStub, Icon: IconStub } },
		});
		await flushPromises();
		const button = wrapper.find('[data-testid="passkey-login"]');
		expect(button.exists()).toBe(true);
		await button.trigger("click");
		await flushPromises();
		expect(mockLoginWithPasskey).toHaveBeenCalledOnce();
		expect(mockLogin).toHaveBeenCalledWith("passkey-jwt");
		expect(navigateTo).toHaveBeenCalledWith("/admin/posts", { replace: true });
	});

	it("shows a localized cancellation error", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		const cancelled = new DOMException("cancelled", "NotAllowedError");
		mockLoginWithPasskey.mockRejectedValue(cancelled);
		mockIsCancellation.mockImplementation((error: unknown) => error === cancelled);
		const Page = await loadPage();
		const wrapper = mount(Page, {
			global: { stubs: { NuxtLink: NuxtLinkStub, Icon: IconStub } },
		});
		await flushPromises();
		await wrapper.find('[data-testid="passkey-login"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("已取消 Passkey 登录。");
		expect(mockLogin).not.toHaveBeenCalled();
	});
});
