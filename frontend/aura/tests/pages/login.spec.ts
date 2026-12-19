/** Reader /login page tests. */

import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

const loginMock = vi.fn();
const login2FAMock = vi.fn();
const login2FAPasskeyMock = vi.fn();
const loginWithPasskeyMock = vi.fn();
const registerMock = vi.fn();
const isAuthenticated = ref(false);
const passkeysSupportedMock = vi.fn(() => false);
const conditionalSupportedMock = vi.fn(() => Promise.resolve(false));

vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({
		isAuthenticated,
		login: loginMock,
		login2FA: login2FAMock,
		login2FAPasskey: login2FAPasskeyMock,
		loginWithPasskey: loginWithPasskeyMock,
		register: registerMock,
		logout: vi.fn(),
	}),
}));
vi.mock("~~/composables/usePasskeys", () => ({
	passkeysSupported: () => passkeysSupportedMock(),
	isConditionalPasskeySupported: () => conditionalSupportedMock(),
	isPasskeyCancellation: (error: unknown) =>
		error instanceof Error &&
		(error.name === "NotAllowedError" || error.message === "PASSKEY_CANCELLED"),
}));

vi.mock("~~/composables/useSeo", () => ({ useSeo: vi.fn() }));

vi.stubGlobal("useRoute", () => ({ query: {} }));

import Login from "~/pages/login.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	NuxtLink: { template: '<a class="nuxt-link-stub"><slot /></a>' },
};

function mountLogin() {
	return mount(Login, {
		global: { stubs },
	});
}

describe("login page", () => {
	it("renders sign-in mode by default", () => {
		const wrapper = mountLogin();
		expect(wrapper.exists()).toBe(true);
		expect(wrapper.text()).toContain("登录"); // zh default (see setup.ts)
	});

	it("switches to register mode", async () => {
		const wrapper = mountLogin();
		const buttons = wrapper.findAll("button");
		// the toggle has two buttons; the second is "Register"
		await buttons[1].trigger("click");
		expect(wrapper.vm.$data.mode ?? wrapper.vm.mode).toBe("register");
	});

	it("announces the active mode via aria-pressed and adapts password autocomplete", async () => {
		const wrapper = mountLogin();
		const buttons = wrapper.findAll("button");
		expect(buttons[0].attributes("aria-pressed")).toBe("true");
		expect(buttons[1].attributes("aria-pressed")).toBe("false");
		// Login mode: password managers fill current-password.
		expect(wrapper.find('input[type="password"]').attributes("autocomplete")).toBe(
			"current-password",
		);

		await buttons[1].trigger("click");
		expect(buttons[0].attributes("aria-pressed")).toBe("false");
		expect(buttons[1].attributes("aria-pressed")).toBe("true");
		// Register mode: a new-password field for the sign-up form.
		expect(wrapper.find('input[type="password"]').attributes("autocomplete")).toBe("new-password");
		// The register-only display-name field is present with a name autocomplete
		// and the backend's 50-char cap as a client-side maxlength so an
		// over-length name fails fast instead of a 422 after submit (deep-dive).
		const nameInput = wrapper.find('input[autocomplete="name"]');
		expect(nameInput.exists()).toBe(true);
		expect(nameInput.attributes("maxlength")).toBe("50");
	});

	it("reveals the typing in the password field on demand", async () => {
		const wrapper = mountLogin();
		const input = wrapper.find("#reader-password");
		expect(input.attributes("type")).toBe("password");

		const toggle = wrapper.findAll("button").find((b) => b.attributes("aria-label") === "显示密码");
		expect(toggle).toBeDefined();

		await toggle!.trigger("click");
		expect(input.attributes("type")).toBe("text");
		expect(toggle!.attributes("aria-label")).toBe("隐藏密码");
		expect(toggle!.attributes("aria-pressed")).toBe("true");
	});

	it("submits login with email + password", async () => {
		loginMock.mockResolvedValue({
			access_token: "token",
			token_type: "bearer",
			reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
		});
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		expect(loginMock).toHaveBeenCalledWith("r@example.com", "secret123");
	});

	it("shows the localized error for a wrong-password 400 instead of the raw ofetch string", async () => {
		// The api layer rethrows ofetch errors whose `.message` is the technical
		// "[POST] \"...\": 400 ..." string; the friendly envelope lives at
		// `data.error.message`.
		// useReaderAuth rethrows as a plain Error carrying the apiErrorMessage
		// output AND the HTTP status — mirror that here. A wrong
		// email/password is a deliberate single 401 on the backend (anti-oracle).
		loginMock.mockRejectedValue(
			Object.assign(new Error("Incorrect email or password"), { statusCode: 401 }),
		);
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("wrong");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		// The mapped 400 line wins over the envelope message.
		expect(wrapper.text()).toContain("邮箱或密码不正确");
		expect(wrapper.text()).not.toContain("Incorrect email or password");
		expect(wrapper.find('[role="alert"]').exists()).toBe(true);
	});

	it("maps a register-mode 400 to the already-registered line", async () => {
		// Backend answer for a duplicate email is the one 400 in the flow
		// (register is 201 on success); page maps it to a localized line.
		registerMock.mockRejectedValue(
			Object.assign(new Error("Email already registered"), { statusCode: 400 }),
		);
		const wrapper = mountLogin();
		await wrapper.findAll("button")[1].trigger("click"); // switch to register
		await wrapper.find('input[autocomplete="name"]').setValue("Riki");
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(wrapper.text()).toContain("该邮箱已注册");
		expect(wrapper.text()).not.toContain("[POST]");
		expect(wrapper.text()).not.toContain("Email already registered");
	});

	it("ignores a redundant submit while a login is in flight (deep-dive finding)", async () => {
		// A never-resolving login keeps isPending true across a double submit, so
		// the second event (Enter then click, or a pre-paint double-fire) must be
		// dropped instead of issuing two requests.
		loginMock.mockReturnValue(new Promise(() => {})).mockClear();
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		const form = wrapper.find("form");
		await form.trigger("submit.prevent");
		await form.trigger("submit.prevent");
		await flushPromises();
		expect(loginMock).toHaveBeenCalledTimes(1);
	});
});

describe("login redirect (deep-dive fix)", () => {
	it("navigates to ?redirect= target after a successful sign-in", async () => {
		loginMock.mockResolvedValue({
			access_token: "token",
			token_type: "bearer",
			reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
		});
		// Override the global route stub for this case.
		vi.stubGlobal("useRoute", () => ({ query: { redirect: "/account" } }));
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();
		// Login now awaits a lazily dynamic-imported useLikeSync merge after the
		// bookmark merge; a module dynamic import doesn't settle within
		// flushPromises, so wait for the navigation to actually fire instead of
		// asserting a microtask-tick later.
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/account", { replace: true }));
		vi.unstubAllGlobals();
	});

	it("falls back to /bookmarks for an absolute redirect (no open redirect)", async () => {
		loginMock.mockResolvedValue({
			access_token: "token",
			token_type: "bearer",
			reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
		});
		vi.stubGlobal("useRoute", () => ({ query: { redirect: "https://evil.example.com" } }));
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();
		// See the ?redirect= test above: wait for the (post-merge) navigation.
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/bookmarks", { replace: true }));
		vi.unstubAllGlobals();
	});

	it("rejects a WHATWG backslash redirect (/\\evil.com must not become an origin)", async () => {
		// "/\evil.com" passes startsWith("/") and survives the "//" check, but
		// WHATWG URL normalization turns it into "//evil.com" → an external
		// origin once navigateTo resolves it (reader-auth deep-dive).
		loginMock.mockResolvedValue({
			access_token: "token",
			token_type: "bearer",
			reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
		});
		vi.stubGlobal("useRoute", () => ({ query: { redirect: "/\\evil.com" } }));
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/bookmarks", { replace: true }));
		vi.unstubAllGlobals();
	});
});

describe("two-factor login step ", () => {
	const challenge = {
		access_token: null,
		token_type: null,
		reader: null,
		two_factor_required: true,
		mfa_token: "mfa-xyz",
	};
	const full = {
		access_token: "token2",
		token_type: "bearer",
		reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
	};

	it("holds at the code step when login reports two_factor_required", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		loginMock.mockResolvedValue(challenge);
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		// No session yet, no navigation — just the 6-digit code input.
		expect(navMock).not.toHaveBeenCalled();
		expect(login2FAMock).not.toHaveBeenCalled();
		const codeInput = wrapper.find('input[autocomplete="one-time-code"]');
		expect(codeInput.exists()).toBe(true);
		// The password form is replaced by the code step.
		expect(wrapper.find('input[type="password"]').exists()).toBe(false);
		vi.unstubAllGlobals();
	});

	it("exchanges the code for a real session via login2FA", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		loginMock.mockResolvedValue(challenge);
		login2FAMock.mockResolvedValue(full);
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		await wrapper.find('input[autocomplete="one-time-code"]').setValue("123456");
		await wrapper.find("form").trigger("submit.prevent");
		// Same post-authentication merge as the single-step path, so wait for it.
		await vi.waitFor(() => expect(navMock).toHaveBeenCalled());
		expect(login2FAMock).toHaveBeenCalledWith("mfa-xyz", "123456");
		vi.unstubAllGlobals();
	});

	it("surfaces a rejected code and stays on the code step", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		loginMock.mockResolvedValue(challenge);
		login2FAMock.mockRejectedValue(new Error("Invalid authentication code"));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		await wrapper.find('input[autocomplete="one-time-code"]').setValue("000000");
		await wrapper.find("form").trigger("submit.prevent");
		expect(login2FAMock).toHaveBeenCalledWith("mfa-xyz", "000000");
		expect(navMock).not.toHaveBeenCalled();
		// Still on the step so a fresh code can be tried.
		expect(wrapper.find('input[autocomplete="one-time-code"]').exists()).toBe(true);
		vi.unstubAllGlobals();
	});

	it("maps a 2FA 400 to the localized code-error line, not the raw envelope", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		loginMock.mockResolvedValue(challenge);
		// useReaderAuth rethrows as a plain Error carrying the apiErrorMessage
		// output AND the HTTP status — mirror that here. A bad
		// authenticator code is a deliberate single 401 on the backend
		// (anti-oracle).
		login2FAMock.mockRejectedValue(
			Object.assign(new Error("Invalid or expired login attempt"), { statusCode: 401 }),
		);
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		await wrapper.find('input[autocomplete="one-time-code"]').setValue("000000");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		// A wrong code must never surface the technical "[POST] ..." string or the
		// backend's English envelope — the localized line wins.
		expect(wrapper.text()).toContain("验证器验证码或恢复码错误");
		expect(wrapper.text()).not.toContain("Invalid or expired login attempt");
		expect(navMock).not.toHaveBeenCalled();
		vi.unstubAllGlobals();
	});

	it("offers passkey verification when advertised and supported", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		loginMock.mockResolvedValue({
			...challenge,
			passkey_available: true,
			totp_available: true,
		});
		login2FAPasskeyMock.mockResolvedValue(full);
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(wrapper.find('input[autocomplete="one-time-code"]').exists()).toBe(true);
		const passkeyButton = wrapper.find('[data-testid="reader-passkey-login"]');
		expect(passkeyButton.exists()).toBe(true);
		await passkeyButton.trigger("click");
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/bookmarks", { replace: true }));
		expect(login2FAPasskeyMock).toHaveBeenCalledWith("mfa-xyz");
		vi.unstubAllGlobals();
	});

	it("shows only the passkey action for passkey-only 2FA readers", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		loginMock.mockResolvedValue({
			...challenge,
			passkey_available: true,
			totp_available: false,
		});
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		expect(wrapper.find('input[autocomplete="one-time-code"]').exists()).toBe(false);
		expect(wrapper.find('[data-testid="reader-passkey-login"]').exists()).toBe(true);
		vi.unstubAllGlobals();
	});

	it("shows the localized cancelled line when passkey verification is dismissed", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		loginMock.mockResolvedValue({
			...challenge,
			passkey_available: true,
			totp_available: true,
		});
		login2FAPasskeyMock.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
		const wrapper = mountLogin();
		await wrapper.find('input[type="email"]').setValue("r@example.com");
		await wrapper.find('input[type="password"]').setValue("secret123");
		await wrapper.find("form").trigger("submit.prevent");
		await flushPromises();

		await wrapper.find('[data-testid="reader-passkey-login"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("已取消 Passkey 验证。");
		vi.unstubAllGlobals();
	});
});

describe("passwordless reader passkey sign-in", () => {
	const signedIn = {
		access_token: "passkey-token",
		token_type: "bearer",
		reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
	};

	it("signs in from the login tab and lands on the redirect target", async () => {
		vi.stubGlobal("useRoute", () => ({ query: { redirect: "/account" } }));
		passkeysSupportedMock.mockReturnValue(true);
		loginWithPasskeyMock.mockReset().mockResolvedValue(signedIn);
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await flushPromises();
		const button = wrapper.find('[data-testid="reader-passkey-signin"]');
		expect(button.exists()).toBe(true);
		await button.trigger("click");
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/account", { replace: true }));
		expect(loginWithPasskeyMock).toHaveBeenCalledTimes(1);
		vi.unstubAllGlobals();
	});

	it("shows the localized cancelled line without navigating", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		loginWithPasskeyMock
			.mockReset()
			.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await flushPromises();
		await wrapper.find('[data-testid="reader-passkey-signin"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("已取消 Passkey 验证。");
		expect(navMock).not.toHaveBeenCalled();
		vi.unstubAllGlobals();
	});

	it("is hidden when WebAuthn is unavailable or in register mode", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(false);
		const unsupported = mountLogin();
		await flushPromises();
		expect(unsupported.find('[data-testid="reader-passkey-signin"]').exists()).toBe(false);

		passkeysSupportedMock.mockReturnValue(true);
		const registerMode = mountLogin();
		await flushPromises();
		expect(registerMode.find('[data-testid="reader-passkey-signin"]').exists()).toBe(true);
		await registerMode.findAll("button")[1].trigger("click");
		expect(registerMode.find('[data-testid="reader-passkey-signin"]').exists()).toBe(false);
		vi.unstubAllGlobals();
	});
});

describe("conditional reader passkey autofill", () => {
	const signedIn = {
		access_token: "conditional-token",
		token_type: "bearer",
		reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
	};

	it("starts conditional autofill on mount, updates autocomplete, and signs in", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		conditionalSupportedMock.mockReset().mockResolvedValue(true);
		loginWithPasskeyMock.mockReset().mockResolvedValue(signedIn);
		vi.stubGlobal("useBookmarkSync", () => ({ mergeLocalToCloud: vi.fn(() => Promise.resolve()) }));
		const navMock = vi.fn();
		vi.stubGlobal("navigateTo", navMock);

		const wrapper = mountLogin();
		await flushPromises();
		await vi.waitFor(() =>
			expect(loginWithPasskeyMock).toHaveBeenCalledWith(
				expect.objectContaining({ mediation: "conditional" }),
			),
		);
		const request = loginWithPasskeyMock.mock.calls[0]?.[0] as { signal?: AbortSignal } | undefined;
		expect(request?.signal).toBeInstanceOf(AbortSignal);
		expect(wrapper.find('input[type="email"]').attributes("autocomplete")).toBe("email webauthn");
		await vi.waitFor(() => expect(navMock).toHaveBeenCalledWith("/bookmarks", { replace: true }));
		vi.unstubAllGlobals();
	});

	it("aborts the pending conditional request when switching to register", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		conditionalSupportedMock.mockReset().mockResolvedValue(true);
		const pending = Promise.withResolvers<typeof signedIn>();
		loginWithPasskeyMock.mockReset().mockImplementation((options?: { signal?: AbortSignal }) => {
			if (options?.signal) {
				options.signal.addEventListener("abort", () =>
					pending.reject(new DOMException("aborted", "AbortError")),
				);
				return pending.promise;
			}
			return Promise.resolve(signedIn);
		});
		const wrapper = mountLogin();
		await flushPromises();
		await vi.waitFor(() => expect(loginWithPasskeyMock).toHaveBeenCalled());
		const request = loginWithPasskeyMock.mock.calls[0]?.[0] as { signal?: AbortSignal } | undefined;
		expect(request?.signal?.aborted).toBe(false);
		await wrapper.findAll("button")[1].trigger("click");
		await flushPromises();
		expect(request?.signal?.aborted).toBe(true);
		expect(wrapper.find('input[type="email"]').attributes("autocomplete")).toBe("email");
		vi.unstubAllGlobals();
	});

	it("keeps conditional autofill failures silent", async () => {
		vi.stubGlobal("useRoute", () => ({ query: {} }));
		passkeysSupportedMock.mockReturnValue(true);
		conditionalSupportedMock.mockReset().mockResolvedValue(true);
		loginWithPasskeyMock.mockReset().mockRejectedValue(new DOMException("aborted", "AbortError"));
		const wrapper = mountLogin();
		await flushPromises();
		await vi.waitFor(() => expect(loginWithPasskeyMock).toHaveBeenCalled());
		expect(wrapper.find('[role="alert"]').exists()).toBe(false);
		vi.unstubAllGlobals();
	});
});
