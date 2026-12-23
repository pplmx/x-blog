/** Passkey browser helpers: base64url conversion, option transforms, and flows. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const { mockBeginLogin, mockVerifyLogin, mockBeginRegister, mockVerifyRegister } = vi.hoisted(
	() => ({
		mockBeginLogin: vi.fn(),
		mockVerifyLogin: vi.fn(),
		mockBeginRegister: vi.fn(),
		mockVerifyRegister: vi.fn(),
	}),
);

vi.mock("~~/api/admin/passkeys", () => ({
	beginAdminPasskeyLogin: mockBeginLogin,
	verifyAdminPasskeyLogin: mockVerifyLogin,
	beginAdminPasskeyRegistration: mockBeginRegister,
	verifyAdminPasskeyRegistration: mockVerifyRegister,
}));

import {
	buildCreationOptions,
	buildRequestOptions,
	getPasskeyAssertion,
	isConditionalPasskeySupported,
	isPasskeyCancellation,
	loginWithPasskey,
	passkeysSupported,
	registerAdminPasskey,
	serializeAssertionCredential,
	serializeAttestationCredential,
} from "~~/composables/usePasskeys";
import { base64urlToBytes, bytesToBase64url } from "~~/utils/base64url";

function bytes(...values: number[]): ArrayBuffer {
	return new Uint8Array(values).buffer;
}

function descriptor(overrides: Record<string, unknown> = {}) {
	return {
		id: "cred-id",
		rawId: bytes(1, 2, 3),
		type: "public-key",
		authenticatorAttachment: "platform",
		getClientExtensionResults: () => ({}),
		...overrides,
	};
}

describe("passkey helpers", () => {
	beforeEach(() => {
		mockBeginLogin.mockReset();
		mockVerifyLogin.mockReset();
		mockBeginRegister.mockReset();
		mockVerifyRegister.mockReset();
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("round-trips binary bytes through base64url without padding", () => {
		const encoded = bytesToBase64url(bytes(0, 251, 255, 254, 1));
		expect(encoded).toBe("APv__gE");
		expect(encoded).not.toContain("=");
		expect(bytesToBase64url(new Uint8Array([0, 251, 255, 254, 1]))).toBe("APv__gE");
		expect([...base64urlToBytes(encoded)]).toEqual([0, 251, 255, 254, 1]);
		expect([...base64urlToBytes("-_8")]).toEqual([251, 255]);
	});

	it("converts registration and assertion options to ArrayBuffers", () => {
		const creation = buildCreationOptions({
			challenge: "AQID",
			rp: { id: "example.test", name: "X-Blog" },
			user: { id: "BAUG", name: "admin-1" },
			pubKeyCredParams: [{ type: "public-key", alg: -7 }],
			excludeCredentials: [{ id: "BwgJ", type: "public-key", transports: ["internal"] }],
			authenticatorSelection: { residentKey: "required", userVerification: "required" },
		});
		expect([...new Uint8Array(creation.challenge as ArrayBuffer)]).toEqual([1, 2, 3]);
		expect([...new Uint8Array(creation.user.id)]).toEqual([4, 5, 6]);
		expect([...new Uint8Array(creation.excludeCredentials?.[0]?.id as ArrayBuffer)]).toEqual([
			7, 8, 9,
		]);

		const request = buildRequestOptions({
			challenge: "CgsM",
			rpId: "example.test",
			userVerification: "required",
			allowCredentials: [{ id: "DQ4P", type: "public-key" }],
		});
		expect([...new Uint8Array(request.challenge as ArrayBuffer)]).toEqual([10, 11, 12]);
		expect([...new Uint8Array(request.allowCredentials?.[0]?.id as ArrayBuffer)]).toEqual([
			13, 14, 15,
		]);
	});

	it("serializes registration and assertion credentials with transports and userHandle", () => {
		const attestation = serializeAttestationCredential(
			descriptor({
				response: {
					clientDataJSON: bytes(1),
					attestationObject: bytes(2, 3),
					getTransports: () => ["internal", "hybrid"],
				},
			}) as unknown as PublicKeyCredential,
		);
		expect(attestation).toMatchObject({
			id: "cred-id",
			rawId: "AQID",
			type: "public-key",
			response: {
				clientDataJSON: "AQ",
				attestationObject: "AgM",
				transports: ["internal", "hybrid"],
			},
		});

		const assertion = serializeAssertionCredential(
			descriptor({
				response: {
					authenticatorData: bytes(4, 5),
					clientDataJSON: bytes(6),
					signature: bytes(7, 8),
					userHandle: bytes(9),
				},
			}) as unknown as PublicKeyCredential,
		);
		expect(assertion).toMatchObject({
			response: {
				authenticatorData: "BAU",
				clientDataJSON: "Bg",
				signature: "Bwg",
				userHandle: "CQ",
			},
		});
	});

	it("registers a passkey through create() and verify", async () => {
		vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
		const create = vi.fn().mockResolvedValue({
			...descriptor({
				response: {
					clientDataJSON: bytes(1),
					attestationObject: bytes(2),
					getTransports: () => ["internal"],
				},
			}),
			rawId: bytes(7, 8),
		});
		Object.defineProperty(navigator, "credentials", {
			value: { create, get: vi.fn() },
			configurable: true,
		});
		mockBeginRegister.mockResolvedValue({
			challenge_id: "challenge-1",
			options: {
				challenge: "AQID",
				rp: { id: "example.test", name: "X-Blog" },
				user: { id: "BAUG", name: "admin" },
				pubKeyCredParams: [{ type: "public-key", alg: -7 }],
			},
		});
		mockVerifyRegister.mockResolvedValue({ id: 1, name: "Laptop" });

		expect(passkeysSupported()).toBe(true);
		const result = await registerAdminPasskey("Laptop", "testpass123");
		expect(mockBeginRegister).toHaveBeenCalledWith("testpass123", undefined);
		expect(result).toEqual({ id: 1, name: "Laptop" });
		expect(create).toHaveBeenCalledOnce();
		const argument = create.mock.calls[0]?.[0] as { publicKey: PublicKeyCredentialCreationOptions };
		expect([...new Uint8Array(argument.publicKey.challenge as ArrayBuffer)]).toEqual([1, 2, 3]);
		expect(mockVerifyRegister).toHaveBeenCalledWith(
			"challenge-1",
			"Laptop",
			expect.objectContaining({
				rawId: "Bwg",
				response: expect.objectContaining({ transports: ["internal"] }),
			}),
		);
	});

	it("logs in with a passkey and detects cancellation", async () => {
		vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
		const get = vi.fn().mockResolvedValue({
			...descriptor({ rawId: bytes(4, 5) }),
			response: {
				authenticatorData: bytes(1),
				clientDataJSON: bytes(2),
				signature: bytes(3),
			},
		});
		Object.defineProperty(navigator, "credentials", {
			value: { create: vi.fn(), get },
			configurable: true,
		});
		mockBeginLogin.mockResolvedValue({
			challenge_id: "challenge-2",
			options: { challenge: "AQID", rpId: "example.test", userVerification: "required" },
		});
		mockVerifyLogin.mockResolvedValue({ access_token: "jwt", token_type: "bearer" });

		await expect(loginWithPasskey()).resolves.toEqual({
			access_token: "jwt",
			token_type: "bearer",
		});
		expect(mockVerifyLogin).toHaveBeenCalledWith(
			"challenge-2",
			expect.objectContaining({ rawId: "BAU" }),
		);

		get.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
		await expect(loginWithPasskey()).rejects.toMatchObject({ name: "NotAllowedError" });
		expect(isPasskeyCancellation(new DOMException("x", "NotAllowedError"))).toBe(true);
		expect(isPasskeyCancellation(new Error("boom"))).toBe(false);
	});

	it("reports unsupported browsers", async () => {
		vi.stubGlobal("PublicKeyCredential", undefined);
		expect(passkeysSupported()).toBe(false);
		await expect(registerAdminPasskey("Laptop", "testpass123")).rejects.toThrow(
			"PASSKEYS_UNSUPPORTED",
		);
	});

	it("detects conditional mediation support safely", async () => {
		vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
		Object.defineProperty(navigator, "credentials", {
			value: { create: vi.fn(), get: vi.fn() },
			configurable: true,
		});
		expect(await isConditionalPasskeySupported()).toBe(false);

		const capable = Object.assign(function PublicKeyCredential() {}, {
			isConditionalMediationAvailable: vi.fn().mockResolvedValue(true),
		});
		vi.stubGlobal("PublicKeyCredential", capable);
		expect(await isConditionalPasskeySupported()).toBe(true);

		capable.isConditionalMediationAvailable.mockRejectedValue(new Error("unavailable"));
		expect(await isConditionalPasskeySupported()).toBe(false);
	});

	it("forwards conditional mediation and abort signal to credentials.get", async () => {
		vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
		const get = vi.fn().mockResolvedValue(
			descriptor({
				rawId: bytes(4, 5),
				response: {
					authenticatorData: bytes(1),
					clientDataJSON: bytes(2),
					signature: bytes(3),
				},
			}),
		);
		Object.defineProperty(navigator, "credentials", {
			value: { create: vi.fn(), get },
			configurable: true,
		});
		const controller = new AbortController();
		const assertion = await getPasskeyAssertion(
			{ challenge: "AQID", rpId: "example.test", userVerification: "required" },
			{ mediation: "conditional", signal: controller.signal },
		);
		expect(assertion).toMatchObject({ id: "cred-id", rawId: "BAU" });
		expect(get).toHaveBeenCalledWith(
			expect.objectContaining({ mediation: "conditional", signal: controller.signal }),
		);
		expect(get.mock.calls[0]?.[0]).toHaveProperty("publicKey.challenge");
	});

	it("passes conditional login options through loginWithPasskey", async () => {
		vi.stubGlobal("PublicKeyCredential", function PublicKeyCredential() {});
		const get = vi.fn().mockResolvedValue(
			descriptor({
				rawId: bytes(4, 5),
				response: {
					authenticatorData: bytes(1),
					clientDataJSON: bytes(2),
					signature: bytes(3),
				},
			}),
		);
		Object.defineProperty(navigator, "credentials", {
			value: { create: vi.fn(), get },
			configurable: true,
		});
		mockBeginLogin.mockResolvedValue({
			challenge_id: "challenge-conditional",
			options: { challenge: "AQID", rpId: "example.test", userVerification: "required" },
		});
		mockVerifyLogin.mockResolvedValue({ access_token: "jwt", token_type: "bearer" });
		const controller = new AbortController();
		await loginWithPasskey({ mediation: "conditional", signal: controller.signal });
		expect(get).toHaveBeenCalledWith(
			expect.objectContaining({ mediation: "conditional", signal: controller.signal }),
		);
	});
});
