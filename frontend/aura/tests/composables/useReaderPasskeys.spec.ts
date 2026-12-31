/** Reader passkey registration composable tests. */

import { beforeEach, describe, expect, it, vi } from "vite-plus/test";

const {
	mockBeginRegistration,
	mockVerifyRegistration,
	mockBeginStepUp,
	mockVerifyStepUp,
	mockCreateCredential,
	mockGetAssertion,
	mockPasskeysSupported,
} = vi.hoisted(() => ({
	mockBeginRegistration: vi.fn(),
	mockVerifyRegistration: vi.fn(),
	mockBeginStepUp: vi.fn(),
	mockVerifyStepUp: vi.fn(),
	mockCreateCredential: vi.fn(),
	mockGetAssertion: vi.fn(),
	mockPasskeysSupported: vi.fn(),
}));

vi.mock("~~/api/reader/passkeys", () => ({
	beginReaderPasskeyRegistration: mockBeginRegistration,
	verifyReaderPasskeyRegistration: mockVerifyRegistration,
	beginReaderPasskeyStepUp: mockBeginStepUp,
	verifyReaderPasskeyStepUp: mockVerifyStepUp,
}));
vi.mock("~~/composables/usePasskeys", () => ({
	createPasskeyCredential: mockCreateCredential,
	getPasskeyAssertion: mockGetAssertion,
	passkeysSupported: mockPasskeysSupported,
}));

import { registerReaderPasskey, stepUpReaderPasskey } from "~~/composables/useReaderPasskeys";

beforeEach(() => {
	for (const mock of [
		mockBeginRegistration,
		mockVerifyRegistration,
		mockBeginStepUp,
		mockVerifyStepUp,
		mockCreateCredential,
		mockGetAssertion,
		mockPasskeysSupported,
	]) {
		mock.mockReset();
	}
});

describe("registerReaderPasskey", () => {
	it("runs options -> browser create -> verify", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockBeginRegistration.mockResolvedValue({
			challenge_id: "c1",
			options: { challenge: "AQID" },
		});
		mockCreateCredential.mockResolvedValue({ id: "cred", rawId: "cred" });
		mockVerifyRegistration.mockResolvedValue({ id: 9, name: "Phone" });

		await expect(registerReaderPasskey("Phone", "secret123")).resolves.toEqual({
			id: 9,
			name: "Phone",
		});
		expect(mockBeginRegistration).toHaveBeenCalledWith("secret123");
		expect(mockCreateCredential).toHaveBeenCalledWith({ challenge: "AQID" });
		expect(mockVerifyRegistration).toHaveBeenCalledWith("c1", "Phone", {
			id: "cred",
			rawId: "cred",
		});
	});

	it("forwards a TOTP step-up code to registration options", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockBeginRegistration.mockResolvedValue({
			challenge_id: "c2",
			options: { challenge: "BAUG" },
		});
		mockCreateCredential.mockResolvedValue({ id: "cred2", rawId: "cred2" });
		mockVerifyRegistration.mockResolvedValue({ id: 10, name: "Laptop" });

		await registerReaderPasskey("Laptop", "secret123", "654321");

		expect(mockBeginRegistration).toHaveBeenCalledWith("secret123", "654321");
	});

	it("forwards a passwordless step-up token to registration options", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockBeginRegistration.mockResolvedValue({
			challenge_id: "c3",
			options: { challenge: "CAkK" },
		});
		mockCreateCredential.mockResolvedValue({ id: "cred3", rawId: "cred3" });
		mockVerifyRegistration.mockResolvedValue({ id: 11, name: "Backup" });

		await registerReaderPasskey("Backup", "secret123", undefined, "step-up-token");

		expect(mockBeginRegistration).toHaveBeenCalledWith("secret123", undefined, "step-up-token");
	});

	it("rejects unsupported browsers before calling the API", async () => {
		mockPasskeysSupported.mockReturnValue(false);
		await expect(registerReaderPasskey("Phone", "secret123")).rejects.toThrow(
			"PASSKEYS_UNSUPPORTED",
		);
		expect(mockBeginRegistration).not.toHaveBeenCalled();
	});
});

describe("stepUpReaderPasskey", () => {
	it("runs options -> browser assertion -> verify and returns the token", async () => {
		mockPasskeysSupported.mockReturnValue(true);
		mockBeginStepUp.mockResolvedValue({
			challenge_id: "s1",
			options: { challenge: "AQID" },
		});
		mockGetAssertion.mockResolvedValue({ id: "cred", rawId: "cred" });
		mockVerifyStepUp.mockResolvedValue({ step_up_token: "step-up-token" });

		await expect(stepUpReaderPasskey()).resolves.toBe("step-up-token");
		expect(mockGetAssertion).toHaveBeenCalledWith({ challenge: "AQID" });
		expect(mockVerifyStepUp).toHaveBeenCalledWith("s1", { id: "cred", rawId: "cred" });
	});
});
