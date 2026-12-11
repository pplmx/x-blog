/**
 * Admin Login Page Tests
 *
 * Tests the admin login form: rendering, validation (empty fields),
 * successful login flow (stores token, navigates), and error handling
 * (API failure shows error message).
 *
 * Mocks the adminLoginRequest composable and useAdminAuth composable
 * to test the login page in isolation, following the same patterns
 * as the page tests (stubbed NuxtLink/Icon, Suspense for async).
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { NuxtLinkStub } from "./helpers.ts";

// Mock composable functions BEFORE importing the component.
// The login page imports useAdminAuth (for login) and adminLoginRequest
// (for the API call). We mock both so we can verify the interaction.
const { mockLogin, mockAdminLoginRequest, mockLogin2FA } = vi.hoisted(() => ({
	mockLogin: vi.fn(),
	mockAdminLoginRequest: vi.fn(),
	mockLogin2FA: vi.fn(),
}));

vi.mock("~~/api/admin/auth", () => ({
	adminLogin2FA: mockLogin2FA,
}));

vi.mock("~/composables/useAdminAuth", () => ({
	useAdminAuth: () => ({
		login: mockLogin,
		isAuthenticated: ref(false),
		logout: vi.fn(),
	}),
	adminLoginRequest: mockAdminLoginRequest,
}));

// Mock useRuntimeConfig so the component can read apiUrl if needed
vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());
// The page reads route.query.next for the session-expiry return landing
//; default to an empty query so its presence decides the behavior.
vi.stubGlobal("useRoute", () => ({
	params: {},
	query: {},
}));

// Stub the Icon component used in the login page template
const IconStubComponent = {
	props: ["icon", "width", "height", "class"],
	template: '<svg class="iconstub" :data-icon="icon" />',
};

async function loadLoginPage() {
	const { default: LoginPage } = await import("@/pages/admin/login.vue");
	return LoginPage;
}

/** Stub useRoute with a specific query then mount the page. */
async function mountLoginWithQuery(query: Record<string, unknown> = {}) {
	vi.stubGlobal("useRoute", () => ({ params: {}, query }));
	const LoginPage = await loadLoginPage();
	return mount(LoginPage, {
		global: {
			stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
		},
	});
}

describe("Admin Login Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
	});

	describe("Rendering", () => {
		it("renders the login heading", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			expect(wrapper.text()).toContain("管理员登录");
		});

		it("renders username and password input fields", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			const inputs = wrapper.findAll("input");
			expect(inputs).toHaveLength(2);
			expect(inputs[0].attributes("type")).toBe("text");
			expect(inputs[1].attributes("type")).toBe("password");
		});

		it("renders a submit button", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			const submitButton = wrapper.find('button[type="submit"]');
			expect(submitButton.exists()).toBe(true);
			expect(submitButton.text()).toContain("登录");
		});

		it("renders a link back to blog homepage", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			const backLink = wrapper.find('a[href="/"]');
			expect(backLink.exists()).toBe(true);
		});
	});

	describe("Form validation", () => {
		it("disables submit button when username is empty", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			const submitButton = wrapper.find('button[type="submit"]');
			expect(submitButton.attributes("disabled")).toBeDefined();
		});

		it("enables submit button when both fields are filled", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});
			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("password");
			await flushPromises();
			const submitButton = wrapper.find('button[type="submit"]');
			expect(submitButton.attributes("disabled")).toBeUndefined();
		});
	});

	describe("Login flow", () => {
		it("calls adminLoginRequest with username and password on submit", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			const fakeTokenResult = {
				data: ref({ access_token: "fake-jwt-token" }),
				error: ref(null),
			};
			mockAdminLoginRequest.mockResolvedValue(fakeTokenResult);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockAdminLoginRequest).toHaveBeenCalledWith("admin", "secretpass");
		});

		it("calls login with the access token on successful login", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockResolvedValue({
				data: ref({ access_token: "fake-jwt-token" }),
				error: ref(null),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockLogin).toHaveBeenCalledWith("fake-jwt-token");
		});

		it("navigates to /admin/posts on successful login", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockResolvedValue({
				data: ref({ access_token: "fake-jwt-token" }),
				error: ref(null),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(navigateTo).toHaveBeenCalledWith("/admin/posts", {
				replace: true,
			});
		});

		it("shows error message when login API returns an error", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockResolvedValue({
				data: ref(null),
				error: ref({ message: "Invalid credentials" }),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("baduser");
			await inputs[1].setValue("badpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("登录失败");
			expect(mockLogin).not.toHaveBeenCalled();
		});

		it("shows error message when no access token is returned", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockResolvedValue({
				data: ref({}),
				error: ref(null),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("password");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("登录失败");
		});

		it("shows network error when login throws an exception", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockRejectedValue(new Error("Network error"));

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("password");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(wrapper.text()).toContain("登录失败");
		});

		it("exchanges a 2FA challenge for a token without re-sending the password", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			mockAdminLoginRequest.mockResolvedValue({
				data: ref({ two_factor_required: true, mfa_token: "challenge-jwt" }),
				error: ref(null),
			});
			mockLogin2FA.mockResolvedValue({ access_token: "verified-jwt" });

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockLogin).not.toHaveBeenCalled();
			const codeInput = wrapper.find("#admin-two-factor-code");
			expect(codeInput.exists()).toBe(true);
			await codeInput.setValue("123456");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(mockLogin2FA).toHaveBeenCalledWith("challenge-jwt", "123456");
			expect(mockLogin).toHaveBeenCalledWith("verified-jwt");
		});

		it("single-flights a double submit so only one auth request is issued (reader-login parity)", async () => {
			// Same re-entry guard the reader login carries (app/pages/login.vue):
			// Enter then click (or a double fire before the disabled state lands) must
			// not issue two adminLoginRequest POSTs or two role-refetch /me calls.
			let resolveLogin: (value: unknown) => void;
			const pendingLogin = new Promise((resolve) => {
				resolveLogin = resolve;
			});
			mockAdminLoginRequest.mockReturnValue(pendingLogin);

			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			const form = wrapper.find("form");
			await form.trigger("submit.prevent");
			await form.trigger("submit.prevent");
			await flushPromises();

			expect(mockAdminLoginRequest).toHaveBeenCalledTimes(1);

			resolveLogin?.({
				data: ref({ access_token: "token" }),
				error: ref(null),
			});
			await flushPromises();
		});

		it("shows loading state while login is pending", async () => {
			const LoginPage = await loadLoginPage();
			const wrapper = mount(LoginPage, {
				global: {
					stubs: { NuxtLink: NuxtLinkStub, Icon: IconStubComponent },
				},
			});

			// Create a promise we can control
			let resolveLogin: (value: any) => void;
			const pendingPromise = new Promise((resolve) => {
				resolveLogin = resolve;
			});
			mockAdminLoginRequest.mockReturnValue(pendingPromise);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("password");
			await wrapper.find("form").trigger("submit.prevent");

			// Should show loading state
			expect(wrapper.text()).toContain("登录中");

			// Resolve the login
			resolveLogin?.({
				data: ref({ access_token: "token" }),
				error: ref(null),
			});
			await flushPromises();
		});

		it("navigates back to the editor path carried by ?next= ", async () => {
			// The admin-401 handler bounces an operator whose session died
			// mid-edit to /admin/login?next=/admin/posts/42 — after login they
			// must land back in the editor, not the bare posts list.
			const wrapper = await mountLoginWithQuery({ next: "/admin/posts/42" });
			mockAdminLoginRequest.mockResolvedValue({
				data: ref({ access_token: "fake-jwt-token" }),
				error: ref(null),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(navigateTo).toHaveBeenCalledWith("/admin/posts/42", { replace: true });
		});

		it("ignores an external ?next= and falls back to /admin/posts (no open redirect)", async () => {
			const wrapper = await mountLoginWithQuery({ next: "https://evil.example.com" });
			mockAdminLoginRequest.mockResolvedValue({
				data: ref({ access_token: "fake-jwt-token" }),
				error: ref(null),
			});

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("admin");
			await inputs[1].setValue("secretpass");
			await wrapper.find("form").trigger("submit.prevent");
			await flushPromises();

			expect(navigateTo).toHaveBeenCalledWith("/admin/posts", { replace: true });
		});

		it("shows the session-expired notice only when bounced back via ?next=", async () => {
			// With ?next= (an expired session mid-edit), the notice explains the
			// otherwise-unexplained re-login; a fresh login stays notice-free.
			const bounced = await mountLoginWithQuery({ next: "/admin/posts/42" });
			expect(bounced.text()).toContain("你的登录已过期");

			const fresh = await mountLoginWithQuery();
			expect(fresh.text()).not.toContain("你的登录已过期");
		});
	});
});
