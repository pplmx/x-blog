/** Admin security page: TOTP setup/enable wiring. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

const {
	mockSetup,
	mockEnable,
	mockDisable,
	mockRegenerate,
	mockRefresh,
	mockGetPasskeys,
	mockDeletePasskey,
	mockRegisterPasskey,
	mockStepUpAdminPasskey,
	mockPasskeysSupported,
	mockIsPasskeyCancellation,
	state,
} = vi.hoisted(() => ({
	mockSetup: vi.fn(),
	mockEnable: vi.fn(),
	mockDisable: vi.fn(),
	mockRegenerate: vi.fn(),
	mockRefresh: vi.fn(),
	mockGetPasskeys: vi.fn(),
	mockDeletePasskey: vi.fn(),
	mockRegisterPasskey: vi.fn(),
	mockStepUpAdminPasskey: vi.fn(),
	mockPasskeysSupported: vi.fn(),
	mockIsPasskeyCancellation: vi.fn(),
	state: { enabled: false },
}));

vi.mock("~~/api/admin/auth", () => ({
	setupAdmin2FA: mockSetup,
	enableAdmin2FA: mockEnable,
	disableAdmin2FA: mockDisable,
	regenerateAdminRecoveryCodes: mockRegenerate,
}));
vi.mock("~~/api/admin/passkeys", () => ({
	getAdminPasskeys: mockGetPasskeys,
	deleteAdminPasskey: mockDeletePasskey,
}));
vi.mock("~~/composables/usePasskeys", () => ({
	passkeysSupported: mockPasskeysSupported,
	registerAdminPasskey: mockRegisterPasskey,
	stepUpAdminPasskey: mockStepUpAdminPasskey,
	isPasskeyCancellation: mockIsPasskeyCancellation,
}));
vi.mock("~~/api/admin/users", () => ({
	useCurrentAdmin: () => ({
		data: ref({ two_factor_enabled: state.enabled }),
		refresh: mockRefresh,
	}),
}));
vi.mock("qrcode", () => ({
	default: { toDataURL: vi.fn().mockResolvedValue("data:image/png;base64,qr") },
}));

vi.stubGlobal("definePageMeta", vi.fn());
vi.stubGlobal("useHead", vi.fn());

import SecurityPage from "@/pages/admin/security.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
};

describe("admin security page", () => {
	afterEach(() => {
		vi.clearAllMocks();
		state.enabled = false;
		mockPasskeysSupported.mockReturnValue(false);
		mockGetPasskeys.mockResolvedValue([]);
		mockIsPasskeyCancellation.mockReturnValue(false);
	});

	it("starts enrollment and enables TOTP with password and code", async () => {
		mockSetup.mockResolvedValue({
			secret: "JBSWY3DPEHPK3PXP",
			otpauth_uri: "otpauth://totp/X-Blog:admin?secret=JBSWY3DPEHPK3PXP",
		});
		mockEnable.mockResolvedValue({
			user: { two_factor_enabled: true },
			recovery_codes: ["ABCD-EFGH"],
		});
		const wrapper = mount(SecurityPage, { global: { stubs } });

		const enableStart = wrapper.findAll("button").find((b) => b.text().includes("开启两步验证"));
		expect(enableStart).toBeDefined();
		await enableStart!.trigger("click");
		await flushPromises();

		expect(mockSetup).toHaveBeenCalledOnce();
		const inputs = wrapper.findAll("input");
		await inputs[0].setValue("testpass123");
		await inputs[1].setValue("123456");
		const confirm = wrapper.findAll("button").find((b) => b.text().includes("确认开启"));
		await confirm!.trigger("click");
		await flushPromises();

		expect(mockEnable).toHaveBeenCalledWith("testpass123", "123456");
	});

	it("regenerates recovery codes with password and code", async () => {
		state.enabled = true;
		mockRegenerate.mockResolvedValue({ recovery_codes: ["NEW-CODE"] });
		const wrapper = mount(SecurityPage, { global: { stubs } });
		const start = wrapper.findAll("button").find((b) => b.text() === "重新生成恢复码");
		await start!.trigger("click");
		await flushPromises();
		const form = wrapper.findAll("form")[0];
		const inputs = form.findAll("input");
		await inputs[0].setValue("testpass123");
		await inputs[1].setValue("123456");
		await form.trigger("submit");
		await flushPromises();

		expect(mockRegenerate).toHaveBeenCalledWith("testpass123", "123456");
		expect(wrapper.text()).toContain("NEW-CODE");
	});

	it("lists registered passkeys and deletes one after confirmation", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockGetPasskeys
			.mockResolvedValueOnce([
				{
					id: 7,
					name: "Laptop",
					created_at: "2026-01-02T03:04:05",
					last_used_at: null,
					transports: ["internal"],
				},
			])
			.mockResolvedValueOnce([]);
		mockDeletePasskey.mockResolvedValue(undefined);
		mockStepUpAdminPasskey.mockResolvedValue("admin-step-up-token");
		const confirmMock = vi.fn().mockReturnValue(true);
		Object.defineProperty(window, "confirm", { value: confirmMock, configurable: true });
		const wrapper = mount(SecurityPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("Laptop");
		await wrapper.find('[data-testid="passkey-password"]').setValue("testpass123");
		const remove = wrapper.findAll("button").find((button) => button.text() === "移除");
		await remove!.trigger("click");
		await flushPromises();
		expect(mockStepUpAdminPasskey).toHaveBeenCalledTimes(1);
		expect(mockDeletePasskey).toHaveBeenCalledWith(
			7,
			"testpass123",
			undefined,
			"admin-step-up-token",
		);
		expect(mockGetPasskeys).toHaveBeenCalledTimes(2);
		expect(confirmMock).toHaveBeenCalled();
		Reflect.deleteProperty(window, "confirm");
	});

	it("registers a passkey with the entered name", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockGetPasskeys.mockResolvedValue([]);
		mockRegisterPasskey.mockResolvedValue({
			id: 8,
			name: "YubiKey",
			created_at: "2026-01-02T03:04:05",
			last_used_at: null,
			transports: ["usb"],
		});
		const wrapper = mount(SecurityPage, { global: { stubs } });
		await flushPromises();
		const input = wrapper.find('input[placeholder="例如：笔记本或 YubiKey"]');
		await input.setValue("YubiKey");
		await wrapper.find('[data-testid="passkey-password"]').setValue("testpass123");
		const form = input.element.closest("form")!;
		await wrapper
			.findAll("form")
			.find((candidate) => candidate.element === form)!
			.trigger("submit");
		await flushPromises();
		expect(mockRegisterPasskey).toHaveBeenCalledWith("YubiKey", "testpass123", undefined);
		expect(wrapper.text()).toContain("Passkey 已添加。");
	});

	it("passes the 2FA code when registering with TOTP enabled", async () => {
		state.enabled = true;
		mockPasskeysSupported.mockReturnValue(true);
		mockGetPasskeys.mockResolvedValue([]);
		mockRegisterPasskey.mockResolvedValue({
			id: 9,
			name: "2FA key",
			created_at: "2026-01-02T03:04:05",
			last_used_at: null,
			transports: ["internal"],
		});
		const wrapper = mount(SecurityPage, { global: { stubs } });
		await flushPromises();
		const nameInput = wrapper.find('input[placeholder="例如：笔记本或 YubiKey"]');
		await nameInput.setValue("2FA key");
		await wrapper.find('[data-testid="passkey-password"]').setValue("testpass123");
		await wrapper.find('[data-testid="passkey-code"]').setValue("123456");
		const form = nameInput.element.closest("form")!;
		await wrapper
			.findAll("form")
			.find((candidate) => candidate.element === form)!
			.trigger("submit");
		await flushPromises();
		expect(mockRegisterPasskey).toHaveBeenCalledWith("2FA key", "testpass123", "123456");
	});
});
