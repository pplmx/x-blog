/** Admin security page: TOTP setup/enable wiring. */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

const { mockSetup, mockEnable, mockDisable, mockRegenerate, mockRefresh, state } = vi.hoisted(
	() => ({
		mockSetup: vi.fn(),
		mockEnable: vi.fn(),
		mockDisable: vi.fn(),
		mockRegenerate: vi.fn(),
		mockRefresh: vi.fn(),
		state: { enabled: false },
	}),
);

vi.mock("~~/api/admin/auth", () => ({
	setupAdmin2FA: mockSetup,
	enableAdmin2FA: mockEnable,
	disableAdmin2FA: mockDisable,
	regenerateAdminRecoveryCodes: mockRegenerate,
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
});
