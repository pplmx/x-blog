/** Admin login page: passkey button visibility and sign-in flow. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { NuxtLinkStub } from "./helpers.ts";

const {
	mockLogin,
	mockAdminLoginRequest,
	mockLoginWithPasskey,
	mockPasskeysSupported,
	mockIsCancellation,
	mockIsConditionalSupported,
} = vi.hoisted(() => ({
	mockLogin: vi.fn(),
	mockAdminLoginRequest: vi.fn(),
	mockLoginWithPasskey: vi.fn(),
	mockPasskeysSupported: vi.fn(),
	mockIsCancellation: vi.fn(),
	mockIsConditionalSupported: vi.fn(),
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
	isConditionalPasskeySupported: mockIsConditionalSupported,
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
	beforeEach(() => {
		mockPasskeysSupported.mockReset();
		mockLoginWithPasskey.mockReset();
		mockIsCancellation.mockReset();
		mockIsConditionalSupported.mockReset().mockResolvedValue(false);
	});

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

	it("starts conditional autofill on mount and signs in", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockIsConditionalSupported.mockResolvedValue(true);
		mockLoginWithPasskey.mockResolvedValue({
			access_token: "conditional-jwt",
			token_type: "bearer",
		});
		const Page = await loadPage();
		const wrapper = mount(Page, {
			global: { stubs: { NuxtLink: NuxtLinkStub, Icon: IconStub } },
		});
		await flushPromises();
		await vi.waitFor(() =>
			expect(mockLoginWithPasskey).toHaveBeenCalledWith(
				expect.objectContaining({ mediation: "conditional" }),
			),
		);
		expect(wrapper.find("#admin-username").attributes("autocomplete")).toBe("username webauthn");
		await vi.waitFor(() => expect(mockLogin).toHaveBeenCalledWith("conditional-jwt"));
		expect(navigateTo).toHaveBeenCalledWith("/admin/posts", { replace: true });
	});

	it("aborts conditional autofill when the explicit passkey button is clicked", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockIsConditionalSupported.mockResolvedValue(true);
		let conditionalRequest: { mediation?: string; signal?: AbortSignal } | undefined;
		const pending = Promise.withResolvers<{ access_token: string; token_type: string }>();
		mockLoginWithPasskey.mockImplementation(
			(options?: { mediation?: string; signal?: AbortSignal }) => {
				if (options?.mediation === "conditional") {
					conditionalRequest = options;
					options.signal?.addEventListener("abort", () =>
						pending.reject(new DOMException("aborted", "AbortError")),
					);
					return pending.promise;
				}
				return Promise.resolve({ access_token: "explicit-jwt", token_type: "bearer" });
			},
		);
		const Page = await loadPage();
		const wrapper = mount(Page, {
			global: { stubs: { NuxtLink: NuxtLinkStub, Icon: IconStub } },
		});
		await flushPromises();
		await vi.waitFor(() => expect(conditionalRequest).toBeDefined());
		await wrapper.find('[data-testid="passkey-login"]').trigger("click");
		await flushPromises();
		expect(conditionalRequest?.signal?.aborted).toBe(true);
		expect(mockLogin).toHaveBeenCalledWith("explicit-jwt");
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
