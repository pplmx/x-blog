/** Reader passkey registration composable tests. */

import { beforeEach, describe, expect, it, vi } from "vite-plus/test";

const {
	mockBeginRegistration,
	mockVerifyRegistration,
	mockCreateCredential,
	mockPasskeysSupported,
} = vi.hoisted(() => ({
	mockBeginRegistration: vi.fn(),
	mockVerifyRegistration: vi.fn(),
	mockCreateCredential: vi.fn(),
	mockPasskeysSupported: vi.fn(),
}));

vi.mock("~~/api/reader/passkeys", () => ({
	beginReaderPasskeyRegistration: mockBeginRegistration,
	verifyReaderPasskeyRegistration: mockVerifyRegistration,
}));
vi.mock("~~/composables/usePasskeys", () => ({
	createPasskeyCredential: mockCreateCredential,
	passkeysSupported: mockPasskeysSupported,
}));

import { registerReaderPasskey } from "~~/composables/useReaderPasskeys";

beforeEach(() => {
	for (const mock of [
		mockBeginRegistration,
		mockVerifyRegistration,
		mockCreateCredential,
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

	it("rejects unsupported browsers before calling the API", async () => {
		mockPasskeysSupported.mockReturnValue(false);
		await expect(registerReaderPasskey("Phone", "secret123")).rejects.toThrow(
			"PASSKEYS_UNSUPPORTED",
		);
		expect(mockBeginRegistration).not.toHaveBeenCalled();
	});
});
