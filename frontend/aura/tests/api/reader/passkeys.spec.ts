import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
	beginReaderPasskeyLogin,
	beginReaderPasskeyLogin2FA,
	beginReaderPasskeyRegistration,
	beginReaderPasskeyStepUp,
	deleteReaderPasskey,
	getReaderPasskeys,
	verifyReaderPasskeyLogin,
	verifyReaderPasskeyLogin2FA,
	verifyReaderPasskeyRegistration,
	verifyReaderPasskeyStepUp,
} from "~~/api/reader/passkeys";

let fetchCalls: Array<{ path: unknown; options: Record<string, unknown> }>;

beforeEach(() => {
	fetchCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal(
		"$fetch",
		vi.fn((path: unknown, options: Record<string, unknown> = {}) => {
			fetchCalls.push({ path, options });
			return Promise.resolve({ ok: true });
		}),
	);
	localStorage.setItem("reader_token", "reader-jwt");
});

afterEach(() => {
	localStorage.clear();
	vi.unstubAllGlobals();
});

describe("reader passkey API client", () => {
	it("sends auth headers and the expected paths/bodies", async () => {
		await getReaderPasskeys();
		await beginReaderPasskeyRegistration("secret123");
		await verifyReaderPasskeyRegistration("c1", "Phone", { id: "cred" });
		await deleteReaderPasskey(4, "secret123");
		await beginReaderPasskeyLogin2FA("mfa");
		await verifyReaderPasskeyLogin2FA("mfa", "c2", { id: "cred" });

		const calls = fetchCalls.map(({ path, options }) => ({
			path,
			method: options.method,
			body: options.body,
			auth: (options.headers as Record<string, string> | undefined)?.Authorization,
		}));
		expect(calls).toEqual([
			{
				path: "/api/reader/me/passkeys",
				method: "GET",
				body: undefined,
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/register/options",
				method: "POST",
				body: { current_password: "secret123" },
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/register/verify",
				method: "POST",
				body: { challenge_id: "c1", name: "Phone", credential: { id: "cred" } },
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/4",
				method: "DELETE",
				body: { current_password: "secret123" },
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/login/2fa/passkey/options",
				method: "POST",
				body: { mfa_token: "mfa" },
				auth: undefined,
			},
			{
				path: "/api/reader/login/2fa/passkey/verify",
				method: "POST",
				body: { mfa_token: "mfa", challenge_id: "c2", credential: { id: "cred" } },
				auth: undefined,
			},
		]);
	});

	it("forwards the TOTP step-up code on step-up-gated calls", async () => {
		await beginReaderPasskeyRegistration("secret123", "654321");
		await deleteReaderPasskey(4, "secret123", "654321");
		const bodies = fetchCalls.map(({ options }) => options.body);
		expect(bodies).toEqual([
			{ current_password: "secret123", code: "654321" },
			{ current_password: "secret123", code: "654321" },
		]);
	});

	it("forwards passkey step-up tokens and exchanges assertions for tokens", async () => {
		await beginReaderPasskeyRegistration("secret123", undefined, "step-up");
		await deleteReaderPasskey(4, "secret123", undefined, "step-up");
		await beginReaderPasskeyStepUp();
		await verifyReaderPasskeyStepUp("s1", { id: "cred" });
		const calls = fetchCalls.map(({ path, options }) => ({
			path,
			method: options.method,
			body: options.body,
			auth: (options.headers as Record<string, string> | undefined)?.Authorization,
		}));
		expect(calls).toEqual([
			{
				path: "/api/reader/me/passkeys/register/options",
				method: "POST",
				body: { current_password: "secret123", step_up_token: "step-up" },
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/4",
				method: "DELETE",
				body: { current_password: "secret123", step_up_token: "step-up" },
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/step-up/options",
				method: "POST",
				body: undefined,
				auth: "Bearer reader-jwt",
			},
			{
				path: "/api/reader/me/passkeys/step-up/verify",
				method: "POST",
				body: { challenge_id: "s1", credential: { id: "cred" } },
				auth: "Bearer reader-jwt",
			},
		]);
	});

	it("runs passwordless passkey login without reader/auth headers", async () => {
		await beginReaderPasskeyLogin();
		await verifyReaderPasskeyLogin("c3", { id: "cred" });
		const calls = fetchCalls.map(({ path, options }) => ({
			path,
			method: options.method,
			body: options.body,
			auth: (options.headers as Record<string, string> | undefined)?.Authorization,
		}));
		expect(calls).toEqual([
			{
				path: "/api/reader/login/passkey/options",
				method: "POST",
				body: undefined,
				auth: undefined,
			},
			{
				path: "/api/reader/login/passkey/verify",
				method: "POST",
				body: { challenge_id: "c3", credential: { id: "cred" } },
				auth: undefined,
			},
		]);
	});
});
