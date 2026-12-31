/** useReaderAuth composable tests. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const readerLoginMock = vi.fn();
const readerLogin2FAMock = vi.fn();
const readerRegisterMock = vi.fn();
const completeEmailChangeMock = vi.fn();
const confirmPasswordResetMock = vi.fn();
const beginPasskeyLoginMock = vi.fn();
const verifyPasskeyLoginMock = vi.fn();
const beginPasswordlessLoginMock = vi.fn();
const verifyPasswordlessLoginMock = vi.fn();
const getPasskeyAssertionMock = vi.fn();

vi.mock("~~/api/reader/passkeys", () => ({
	beginReaderPasskeyLogin: beginPasswordlessLoginMock,
	verifyReaderPasskeyLogin: verifyPasswordlessLoginMock,
	beginReaderPasskeyLogin2FA: beginPasskeyLoginMock,
	verifyReaderPasskeyLogin2FA: verifyPasskeyLoginMock,
}));
vi.mock("~~/composables/usePasskeys", async (importOriginal) => {
	const actual = await importOriginal<typeof import("../../composables/usePasskeys")>();
	return {
		...actual,
		getPasskeyAssertion: getPasskeyAssertionMock,
	};
});
vi.mock("~~/api/reader/auth", async (importOriginal) => {
	const actual = await importOriginal<typeof import("../../api/reader/auth")>();
	return {
		...actual,
		readerLogin: readerLoginMock,
		readerLogin2FA: readerLogin2FAMock,
		readerRegister: readerRegisterMock,
		completeEmailChange: completeEmailChangeMock,
		confirmPasswordReset: confirmPasswordResetMock,
	};
});

import { useNotificationBadge } from "~~/composables/useNotificationBadge";
import { useReaderAuth } from "~~/composables/useReaderAuth";

const session = {
	access_token: "reader.jwt.token",
	token_type: "bearer",
	reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
};

beforeEach(() => {
	localStorage.clear();
	// Force the module-level singleton back to a known state so tests are
	// order-independent (isAuthenticated/reader persist across tests otherwise).
	useReaderAuth().logout();
	readerLoginMock.mockReset();
	readerLogin2FAMock.mockReset();
	readerRegisterMock.mockReset();
	completeEmailChangeMock.mockReset();
	confirmPasswordResetMock.mockReset();
	beginPasskeyLoginMock.mockReset();
	verifyPasskeyLoginMock.mockReset();
	beginPasswordlessLoginMock.mockReset();
	verifyPasswordlessLoginMock.mockReset();
	getPasskeyAssertionMock.mockReset();
});

afterEach(() => {
	localStorage.clear();
});

function ok(v: unknown) {
	return { data: vi.fn(() => ({ value: v }))(), error: vi.fn(() => ({ value: null }))() };
}

function err(msg: string) {
	return {
		data: vi.fn(() => ({ value: null }))(),
		error: vi.fn(() => ({ value: { message: msg } }))(),
	};
}

function seedReaderLocalState() {
	localStorage.setItem(
		"x_blog_bookmarks",
		JSON.stringify([
			{
				id: 1,
				title: "Private bookmark",
				slug: "private-bookmark",
				created_at: "2026-01-01",
				tags: [],
			},
		]),
	);
	localStorage.setItem("x_blog_liked_posts", "[1,2]");
	localStorage.setItem(
		"recently-viewed",
		JSON.stringify([{ slug: "private-post", title: "Private", viewedAt: Date.now() }]),
	);
}

function expectReaderLocalStateCleared() {
	expect(JSON.parse(localStorage.getItem("x_blog_bookmarks") ?? "null")).toEqual([]);
	expect(JSON.parse(localStorage.getItem("x_blog_liked_posts") ?? "null")).toEqual([]);
	expect(JSON.parse(localStorage.getItem("recently-viewed") ?? "null")).toEqual([]);
}

/** A query() transport failure: `.data` carries the backend's parsed
 *  {"error":{"message":...}} envelope; `.message` is ofetch's technical string. */
function backendErr(technical: string, human: string, statusCode?: number) {
	const value: Record<string, unknown> = {
		message: technical,
		data: { error: { message: human } },
	};
	if (statusCode !== undefined) value.statusCode = statusCode;
	return {
		data: vi.fn(() => ({ value: null }))(),
		error: vi.fn(() => ({ value }))(),
	};
}

describe("useReaderAuth", () => {
	it("is unauthenticated by default", () => {
		const { isAuthenticated } = useReaderAuth();
		expect(isAuthenticated.value).toBe(false);
	});

	it("login stores token + profile and flips auth state", async () => {
		readerLoginMock.mockResolvedValue(ok(session));
		const { isAuthenticated, reader, login } = useReaderAuth();

		await login("r@example.com", "secret123");

		expect(isAuthenticated.value).toBe(true);
		expect(reader.value?.email).toBe("r@example.com");
		expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
	});

	it("login rejects on API error and keeps auth state false", async () => {
		readerLoginMock.mockResolvedValue(err("Incorrect email or password"));
		const { isAuthenticated, login } = useReaderAuth();

		await expect(login("r@example.com", "wrong")).rejects.toThrow("Incorrect");
		expect(isAuthenticated.value).toBe(false);
		expect(localStorage.getItem("reader_token")).toBeNull();
	});

	it("register stores token and returns reader", async () => {
		readerRegisterMock.mockResolvedValue(ok(session));
		const { isAuthenticated, register } = useReaderAuth();

		const res = await register("r@example.com", "secret123", "Riki");
		expect(res.reader.email).toBe("r@example.com");
		expect(isAuthenticated.value).toBe(true);
		expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
	});

	it("logout clears the shared notification badge", async () => {
		const badge = useNotificationBadge();
		badge.unreadCount.value = 5;
		const { logout } = useReaderAuth();
		logout();
		expect(badge.unreadCount.value).toBe(0);
	});

	it("switching accounts clears the shared notification badge", async () => {
		const badge = useNotificationBadge();
		const { login } = useReaderAuth();
		readerLoginMock.mockResolvedValueOnce(ok(session));
		await login("r@example.com", "secret123");
		badge.unreadCount.value = 5;

		readerLoginMock.mockResolvedValueOnce(
			ok({
				...session,
				access_token: "reader.jwt.second",
				reader: { ...session.reader, id: 2, email: "second@example.com" },
			}),
		);
		await login("second@example.com", "secret123");
		expect(badge.unreadCount.value).toBe(0);
	});

	it("logout clears the token and profile", async () => {
		readerLoginMock.mockResolvedValue(ok(session));
		const { login, logout, isAuthenticated, reader } = useReaderAuth();
		await login("r@example.com", "secret123");

		logout();

		expect(isAuthenticated.value).toBe(false);
		expect(reader.value).toBeNull();
		expect(localStorage.getItem("reader_token")).toBeNull();
	});

	it("logout clears reader-scoped local bookmarks, likes, and reading trail", async () => {
		localStorage.setItem("reader_token", "reader.jwt.token");
		localStorage.setItem(
			"x_blog_bookmarks",
			JSON.stringify([
				{
					id: 1,
					title: "Private bookmark",
					slug: "private-bookmark",
					created_at: "2026-01-01",
					tags: [],
				},
			]),
		);
		localStorage.setItem("x_blog_liked_posts", "[1,2]");
		localStorage.setItem(
			"recently-viewed",
			JSON.stringify([{ slug: "private-post", title: "Private", viewedAt: Date.now() }]),
		);
		const { logout } = useReaderAuth();

		logout();

		expect(JSON.parse(localStorage.getItem("x_blog_bookmarks") ?? "null")).toEqual([]);
		expect(JSON.parse(localStorage.getItem("x_blog_liked_posts") ?? "null")).toEqual([]);
		expect(JSON.parse(localStorage.getItem("recently-viewed") ?? "null")).toEqual([]);
	});

	it("isAuthenticated reflects a pre-existing token on a fresh call", () => {
		localStorage.setItem("reader_token", "saved.jwt.token");
		const { isAuthenticated } = useReaderAuth();
		expect(isAuthenticated.value).toBe(true);
	});

	it("login2FAPasskey obtains assertions and stores the returned session", async () => {
		beginPasskeyLoginMock.mockResolvedValue({
			challenge_id: "challenge-1",
			options: { challenge: "AQID", rpId: "example.test" },
		});
		getPasskeyAssertionMock.mockResolvedValue({ id: "cred", response: {} });
		verifyPasskeyLoginMock.mockResolvedValue(session);
		const { login2FAPasskey, isAuthenticated } = useReaderAuth();

		const result = await login2FAPasskey("mfa-token");

		expect(result.access_token).toBe("reader.jwt.token");
		expect(beginPasskeyLoginMock).toHaveBeenCalledWith("mfa-token");
		expect(getPasskeyAssertionMock).toHaveBeenCalledWith({
			challenge: "AQID",
			rpId: "example.test",
		});
		expect(verifyPasskeyLoginMock).toHaveBeenCalledWith("mfa-token", "challenge-1", {
			id: "cred",
			response: {},
		});
		expect(isAuthenticated.value).toBe(true);
		expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
	});

	it("login2FAPasskey rethrows browser cancellation so the page can localize it", async () => {
		beginPasskeyLoginMock.mockResolvedValue({ challenge_id: "c", options: {} });
		getPasskeyAssertionMock.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
		const { login2FAPasskey } = useReaderAuth();
		await expect(login2FAPasskey("mfa-token")).rejects.toMatchObject({ name: "NotAllowedError" });
	});

	it("login2FAPasskey preserves API status codes", async () => {
		beginPasskeyLoginMock.mockResolvedValue({ challenge_id: "c", options: {} });
		getPasskeyAssertionMock.mockResolvedValue({ id: "cred" });
		verifyPasskeyLoginMock.mockRejectedValue(
			Object.assign(new Error("Invalid or expired login attempt"), { statusCode: 401 }),
		);
		const { login2FAPasskey } = useReaderAuth();
		await expect(login2FAPasskey("mfa-token")).rejects.toMatchObject({ statusCode: 401 });
	});

	it("loginWithPasskey runs discoverable login and stores the returned session", async () => {
		beginPasswordlessLoginMock.mockResolvedValue({
			challenge_id: "challenge-pw",
			options: { challenge: "AQID", rpId: "example.test" },
		});
		getPasskeyAssertionMock.mockResolvedValue({ id: "cred-pw", response: {} });
		verifyPasswordlessLoginMock.mockResolvedValue(session);
		const { loginWithPasskey, isAuthenticated } = useReaderAuth();

		const result = await loginWithPasskey();

		expect(result.access_token).toBe("reader.jwt.token");
		expect(beginPasswordlessLoginMock).toHaveBeenCalledWith();
		expect(getPasskeyAssertionMock).toHaveBeenCalledWith({
			challenge: "AQID",
			rpId: "example.test",
		});
		expect(verifyPasswordlessLoginMock).toHaveBeenCalledWith("challenge-pw", {
			id: "cred-pw",
			response: {},
		});
		expect(isAuthenticated.value).toBe(true);
		expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
	});

	it("loginWithPasskey rethrows browser cancellation so the page can localize it", async () => {
		beginPasswordlessLoginMock.mockResolvedValue({ challenge_id: "c", options: {} });
		getPasskeyAssertionMock.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
		const { loginWithPasskey } = useReaderAuth();
		await expect(loginWithPasskey()).rejects.toMatchObject({ name: "NotAllowedError" });
	});

	it("loginWithPasskey forwards conditional mediation and abort signal", async () => {
		beginPasswordlessLoginMock.mockResolvedValue({
			challenge_id: "challenge-conditional",
			options: { challenge: "AQID", rpId: "example.test" },
		});
		getPasskeyAssertionMock.mockResolvedValue({ id: "cred-conditional" });
		verifyPasswordlessLoginMock.mockResolvedValue(session);
		const controller = new AbortController();
		const { loginWithPasskey } = useReaderAuth();

		await loginWithPasskey({ mediation: "conditional", signal: controller.signal });

		expect(getPasskeyAssertionMock).toHaveBeenCalledWith(
			{ challenge: "AQID", rpId: "example.test" },
			{ mediation: "conditional", signal: controller.signal },
		);
	});

	it("loginWithPasskey preserves API status codes", async () => {
		beginPasswordlessLoginMock.mockResolvedValue({ challenge_id: "c", options: {} });
		getPasskeyAssertionMock.mockResolvedValue({ id: "cred" });
		verifyPasswordlessLoginMock.mockRejectedValue(
			Object.assign(new Error("Invalid or expired passkey login"), { statusCode: 401 }),
		);
		const { loginWithPasskey } = useReaderAuth();
		await expect(loginWithPasskey()).rejects.toMatchObject({ statusCode: 401 });
	});

	it("login falls back to 'Login failed' when the API sends no token and no error message", async () => {
		readerLoginMock.mockResolvedValue({ data: { value: null }, error: { value: null } });
		const { login } = useReaderAuth();
		await expect(login("r@example.com", "secret123")).rejects.toThrow("Login failed");
	});

	it("register rejects with the API's message", async () => {
		readerRegisterMock.mockResolvedValue(err("Email already registered"));
		const { register } = useReaderAuth();
		await expect(register("r@example.com", "secret123")).rejects.toThrow(
			"Email already registered",
		);
	});

	it("register falls back to 'Registration failed' when the error carries no message", async () => {
		readerRegisterMock.mockResolvedValue({
			data: { value: null },
			error: { value: { message: "" } },
		});
		const { register } = useReaderAuth();
		await expect(register("r@example.com", "secret123")).rejects.toThrow("Registration failed");
	});

	it("register falls back to 'Registration failed' when no token comes back", async () => {
		readerRegisterMock.mockResolvedValue({ data: { value: null }, error: { value: null } });
		const { register } = useReaderAuth();
		await expect(register("r@example.com", "secret123", "Riki")).rejects.toThrow(
			"Registration failed",
		);
	});

	it("updateToken stores token + profile and flips auth ", () => {
		const { updateToken, isAuthenticated, reader } = useReaderAuth();
		expect(isAuthenticated.value).toBe(false);

		updateToken(session);

		expect(isAuthenticated.value).toBe(true);
		expect(reader.value?.email).toBe("r@example.com");
		expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
		expect(JSON.parse(localStorage.getItem("reader_profile") ?? "{}")).toMatchObject({
			id: 1,
			email: "r@example.com",
		});
	});

	it("clears the previous account's local state when a rotated session belongs to another reader", async () => {
		const { updateToken, resetPassword, reader } = useReaderAuth();
		updateToken(session);
		seedReaderLocalState();
		confirmPasswordResetMock.mockResolvedValue(
			ok({
				access_token: "other.jwt.token",
				token_type: "bearer",
				reader: { id: 2, email: "other@example.com", display_name: null, created_at: null },
			}),
		);

		await resetPassword("abc.def.ghi", "brandnew456");

		expect(reader.value?.id).toBe(2);
		expect(localStorage.getItem("reader_token")).toBe("other.jwt.token");
		expectReaderLocalStateCleared();
	});

	it("login/logout keep working in-memory when localStorage is unavailable", async () => {
		// Environment without localStorage (denied storage / awkward SSR): the
		// composable must not crash and must still manage the in-memory state —
		// it just cannot persist anything.
		const originalLS = window.localStorage;
		Object.defineProperty(window, "localStorage", { value: undefined, configurable: true });
		try {
			readerLoginMock.mockResolvedValue(ok(session));
			const { isAuthenticated, reader, login, logout } = useReaderAuth();
			expect(isAuthenticated.value).toBe(false);

			await login("r@example.com", "secret123");

			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("r@example.com");
			// Nothing was persisted (and no read/write threw).
			expect(typeof (window as unknown as { localStorage: unknown }).localStorage).toBe(
				"undefined",
			);

			logout();
			expect(isAuthenticated.value).toBe(false);
			expect(reader.value).toBeNull();
		} finally {
			Object.defineProperty(window, "localStorage", { value: originalLS, configurable: true });
		}
	});

	it("login/logout keep working in-memory when localStorage access throws", async () => {
		const original = Object.getOwnPropertyDescriptor(window, "localStorage");
		Object.defineProperty(window, "localStorage", {
			get() {
				throw new DOMException("blocked", "SecurityError");
			},
			configurable: true,
		});
		try {
			readerLoginMock.mockResolvedValue(ok(session));
			const { isAuthenticated, reader, login, logout } = useReaderAuth();
			expect(isAuthenticated.value).toBe(false);

			await login("r@example.com", "secret123");

			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("r@example.com");

			logout();
			expect(isAuthenticated.value).toBe(false);
			expect(reader.value).toBeNull();
		} finally {
			if (original) Object.defineProperty(window, "localStorage", original);
		}
	});

	it("login/logout keep working in-memory when storage methods throw", async () => {
		const original = Object.getOwnPropertyDescriptor(window, "localStorage");
		Object.defineProperty(window, "localStorage", {
			value: {
				getItem() {
					throw new DOMException("blocked", "SecurityError");
				},
				setItem() {
					throw new DOMException("quota", "QuotaExceededError");
				},
				removeItem() {
					throw new DOMException("blocked", "SecurityError");
				},
			},
			configurable: true,
		});
		try {
			readerLoginMock.mockResolvedValue(ok(session));
			const { isAuthenticated, reader, login, logout } = useReaderAuth();
			expect(isAuthenticated.value).toBe(false);

			await login("r@example.com", "secret123");

			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("r@example.com");

			logout();
			expect(isAuthenticated.value).toBe(false);
			expect(reader.value).toBeNull();
		} finally {
			if (original) Object.defineProperty(window, "localStorage", original);
		}
	});

	it("a corrupted persisted profile reads as no profile instead of crashing", () => {
		localStorage.setItem("reader_token", "some.jwt");
		localStorage.setItem("reader_profile", "{not json");
		const { isAuthenticated, reader } = useReaderAuth();
		expect(isAuthenticated.value).toBe(true);
		expect(reader.value).toBeNull();
	});

	it("setProfile updates the in-memory profile and persists it without a token change", () => {
		const { isAuthenticated, reader, setProfile } = useReaderAuth();
		setProfile({ id: 2, email: "new@example.com", display_name: "Myst", created_at: null });

		expect(reader.value?.email).toBe("new@example.com");
		expect(isAuthenticated.value).toBe(false); // no token was touched
		expect(JSON.parse(localStorage.getItem("reader_profile") ?? "{}")).toMatchObject({
			id: 2,
			email: "new@example.com",
		});
		expect(localStorage.getItem("reader_token")).toBeNull();
	});

	it("a throwing localStorage write does not break login (in-memory session survives)", async () => {
		// Private-browsing quota / Safari third-party-storage block: setItem throws
		// even though hasLocalStorage() is true. The auth call already succeeded
		// server-side, so it must not fail — the session lives in-memory for the
		// tab (reader-auth deep-dive finding).
		readerLoginMock.mockResolvedValue(ok(session));
		const origSetItem = Storage.prototype.setItem;
		Storage.prototype.setItem = vi.fn(() => {
			throw new Error("QuotaExceededError");
		});
		try {
			const { isAuthenticated, reader, login } = useReaderAuth();
			await login("r@example.com", "secret123");
			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("r@example.com");
		} finally {
			Storage.prototype.setItem = origSetItem;
		}
	});

	describe("backend error envelope (deep-dive fix)", () => {
		// The backend wraps every rejection in {"error":{"message":...}}; query()
		// exposes it on the FetchError's `.data`, while `.message` is only the
		// technical "[POST] "...": 401 Unauthorized" string. The forms must show
		// the human text, not the ofetch noise.
		it("login surfaces the envelope's human message over the technical string", async () => {
			readerLoginMock.mockResolvedValue(
				backendErr(
					'[POST] "http://x/api/reader/login": 401 Unauthorized',
					"Incorrect email or password",
				),
			);
			const { isAuthenticated, login } = useReaderAuth();
			await expect(login("r@example.com", "wrong")).rejects.toThrow("Incorrect email or password");
			expect(isAuthenticated.value).toBe(false);
		});

		it("register surfaces the envelope's human message", async () => {
			readerRegisterMock.mockResolvedValue(
				backendErr('[POST] "http://x/api/reader/register": 422', "Email already registered"),
			);
			const { isAuthenticated, register } = useReaderAuth();
			await expect(register("r@example.com", "secret123", "Riki")).rejects.toThrow(
				"Email already registered",
			);
			expect(isAuthenticated.value).toBe(false);
		});

		it("login2FA surfaces the envelope's human message", async () => {
			readerLogin2FAMock.mockResolvedValue(
				backendErr('[POST] "http://x/api/reader/login/2fa": 401', "Invalid authentication code"),
			);
			const { login2FA } = useReaderAuth();
			await expect(login2FA("mfa-x", "000000")).rejects.toThrow("Invalid authentication code");
		});

		it("falls back to the technical message when no envelope body is present", async () => {
			readerLoginMock.mockResolvedValue(err("network layer error"));
			const { login } = useReaderAuth();
			await expect(login("r@example.com", "pw")).rejects.toThrow("network layer error");
		});

		// Round-442: login/login2FA/register dropped the HTTP status when they
		// rethrew (only resetPassword kept it), so every real failure read as a
		// network error on the login page. The business 400 is the signal the
		// page uses to pick the localized line, so it must ride the thrown Error.
		it("login carries the human message AND the business 401 status", async () => {
			// Wrong email/password is a single indistinguishable 401 on the backend
			// (anti-oracle) — the status is what the page localizes on.
			readerLoginMock.mockResolvedValue(
				backendErr(
					'[POST] "http://x/api/reader/login": 401 Unauthorized',
					"Incorrect email or password",
					401,
				),
			);
			const { login } = useReaderAuth();
			const err = await login("r@example.com", "wrong").catch((e: unknown) => e);
			expect((err as Error).message).toBe("Incorrect email or password");
			expect((err as { statusCode?: number }).statusCode).toBe(401);
		});

		it("register carries the human message AND the business 400 status", async () => {
			readerRegisterMock.mockResolvedValue(
				backendErr(
					'[POST] "http://x/api/reader/register": 400 Bad Request',
					"Email already registered",
					400,
				),
			);
			const { register } = useReaderAuth();
			const err = await register("r@example.com", "secret123").catch((e: unknown) => e);
			expect((err as Error).message).toBe("Email already registered");
			expect((err as { statusCode?: number }).statusCode).toBe(400);
		});

		it("login2FA carries the human message AND the business 401 status", async () => {
			// A bad code and a bogus/expired challenge are one indistinguishable 401
			// (anti-oracle) — the status is what the page localizes on.
			readerLogin2FAMock.mockResolvedValue(
				backendErr(
					'[POST] "http://x/api/reader/login/2fa": 401 Unauthorized',
					"Invalid or expired login attempt",
					401,
				),
			);
			const { login2FA } = useReaderAuth();
			const err = await login2FA("mfa-x", "000000").catch((e: unknown) => e);
			expect((err as Error).message).toBe("Invalid or expired login attempt");
			expect((err as { statusCode?: number }).statusCode).toBe(401);
		});
	});

	describe("resetPassword ", () => {
		it("redeems the token and adopts the rotated session via updateToken", async () => {
			confirmPasswordResetMock.mockResolvedValue(ok(session)).mockClear();
			const { isAuthenticated, reader, resetPassword } = useReaderAuth();
			await resetPassword("abc.def.ghi", "brandnew456");
			expect(confirmPasswordResetMock).toHaveBeenCalledWith({
				token: "abc.def.ghi",
				new_password: "brandnew456",
			});
			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("r@example.com");
			expect(localStorage.getItem("reader_token")).toBe("reader.jwt.token");
		});

		it("clears reader-scoped local data when 2FA forces sign-in after reset", async () => {
			confirmPasswordResetMock.mockResolvedValue(
				ok({
					access_token: null,
					token_type: null,
					two_factor_required: true,
					reader: { id: 1, email: "r@example.com", display_name: null, created_at: null },
				}),
			);
			localStorage.setItem("reader_token", "stale.token");
			seedReaderLocalState();
			const { isAuthenticated, reader, resetPassword } = useReaderAuth();

			await resetPassword("abc.def.ghi", "brandnew456");

			expect(isAuthenticated.value).toBe(false);
			expect(reader.value).toBeNull();
			expect(localStorage.getItem("reader_token")).toBeNull();
			expectReaderLocalStateCleared();
		});

		it("carries the human envelope message AND the business 400 status", async () => {
			confirmPasswordResetMock.mockResolvedValue(
				backendErr(
					'[POST] "http://x/api/reader/password-reset/confirm": 400',
					"Invalid or expired reset link",
					400,
				),
			);
			const { resetPassword } = useReaderAuth();
			const err = await resetPassword("spent", "brandnew456").catch((e: unknown) => e);
			expect((err as Error).message).toBe("Invalid or expired reset link");
			expect((err as { statusCode?: number }).statusCode).toBe(400);
		});
	});

	describe("confirmEmailChange ", () => {
		const rotated = {
			access_token: "rotated.jwt.token",
			token_type: "bearer",
			reader: { id: 1, email: "new@example.com", display_name: null, created_at: null },
		};

		it("adopts the fresh session from the emailed-link redemption", async () => {
			completeEmailChangeMock.mockResolvedValue(rotated);
			const { confirmEmailChange, isAuthenticated, reader } = useReaderAuth();
			expect(isAuthenticated.value).toBe(false);

			const res = await confirmEmailChange("abcd.efgh.ijkl");

			expect(completeEmailChangeMock).toHaveBeenCalledWith("abcd.efgh.ijkl");
			expect(res.reader.email).toBe("new@example.com");
			// The returned (rotated) session supersedes any stored one — the
			// version bump revoked every pre-change token.
			expect(isAuthenticated.value).toBe(true);
			expect(reader.value?.email).toBe("new@example.com");
			expect(localStorage.getItem("reader_token")).toBe("rotated.jwt.token");
		});

		it("clears the local session when the account requires a second factor", async () => {
			completeEmailChangeMock.mockResolvedValue({
				access_token: null,
				token_type: null,
				two_factor_required: true,
				reader: { id: 1, email: "new@example.com", display_name: null, created_at: null },
			});
			const { confirmEmailChange, isAuthenticated, reader } = useReaderAuth();
			localStorage.setItem("reader_token", "stale.token");
			seedReaderLocalState();

			await confirmEmailChange("abcd.efgh.ijkl");

			expect(isAuthenticated.value).toBe(false);
			expect(reader.value).toBeNull();
			expect(localStorage.getItem("reader_token")).toBeNull();
			expectReaderLocalStateCleared();
		});

		it("preserves the business-level status on a spent/invalid link", async () => {
			// 400 = invalid / already-used / expired link — NOT a network
			// failure. The status must ride the rethrown error so the confirm
			// page can tell "spent link" from "outage".
			const spent = Object.assign(new Error("Invalid or expired verification link"), {
				statusCode: 400,
			});
			completeEmailChangeMock.mockRejectedValue(spent);
			const { confirmEmailChange, isAuthenticated } = useReaderAuth();

			const err = await confirmEmailChange("spent.token").catch((e: unknown) => e);
			expect((err as { statusCode?: number }).statusCode).toBe(400);
			expect(isAuthenticated.value).toBe(false);
			expect(localStorage.getItem("reader_token")).toBeNull();
		});
	});

	describe("isStaleSession (dual-401 disambiguation, deep-dive)", () => {
		// The backend raises the SAME 401 status for a dead session (auth
		// dependency: "Could not validate credentials") and for an incorrect
		// current password (/me/password, /me/account: "Incorrect current
		// password"). A reader whose session expired must be sent back to
		// sign-in, not told their password is wrong.
		const { isStaleSession } = useReaderAuth();

		it("is false for non-401 failures", () => {
			expect(isStaleSession(new Error("network down"))).toBe(false);
			expect(isStaleSession({ statusCode: 500 })).toBe(false);
		});

		it("is true for an expired/revoked token 401 (credentials envelope message)", () => {
			// The REAL backend shape: the {"error":{"message":...}} envelope has
			// NO top-level `detail` (fix — the old test's
			// `_data: { detail }` shape never occurs).
			expect(
				isStaleSession({
					statusCode: 401,
					response: {
						status: 401,
						_data: { error: { message: "Could not validate credentials" } },
					},
				}),
			).toBe(true);
			// Dead-session envelope on `error.data` (command() surfaces the body
			// there too).
			expect(
				isStaleSession({
					statusCode: 401,
					data: { error: { message: "Could not validate credentials" } },
				}),
			).toBe(true);
			// No message at all → still a dead session (reader endpoints only
			// 401 for auth unless a business 401 is explicitly detailed).
			expect(isStaleSession({ statusCode: 401 })).toBe(true);
		});

		it("is false for a wrong second-factor code 401 (passkey step-up)", () => {
			expect(
				isStaleSession({
					statusCode: 401,
					response: { status: 401, _data: { error: { message: "Invalid authentication code" } } },
				}),
			).toBe(false);
		});

		it("is false for a wrong-current-password 401 (business envelope message)", () => {
			expect(
				isStaleSession({
					statusCode: 401,
					response: { status: 401, _data: { error: { message: "Incorrect current password" } } },
				}),
			).toBe(false);
			// Same on `error.data`.
			expect(
				isStaleSession({
					statusCode: 401,
					data: { error: { message: "Incorrect current password" } },
				}),
			).toBe(false);
		});
	});
});

describe("two-factor login ", () => {
	const challenge = {
		access_token: null,
		token_type: null,
		reader: null,
		two_factor_required: true,
		mfa_token: "mfa-x",
	};

	it("holds at a 2FA challenge without storing a session", async () => {
		readerLoginMock.mockResolvedValue(ok({ ...challenge })).mockClear();
		const { isAuthenticated, reader, login } = useReaderAuth();
		const res = await login("r@example.com", "secret123");
		expect(res.two_factor_required).toBe(true);
		expect(res.mfa_token).toBe("mfa-x");
		// No session was adopted until the code is proven.
		expect(isAuthenticated.value).toBe(false);
		expect(reader.value).toBe(null);
	});

	it("login2FA exchanges the code for the real session", async () => {
		readerLogin2FAMock.mockResolvedValue(ok({ ...session })).mockClear();
		const { isAuthenticated, reader, login2FA } = useReaderAuth();
		await login2FA("mfa-x", "123456");
		expect(readerLogin2FAMock).toHaveBeenCalledWith({ mfa_token: "mfa-x", code: "123456" });
		expect(isAuthenticated.value).toBe(true);
		expect(reader.value?.email).toBe("r@example.com");
	});

	it("login2FA rejects when the API refuses the code", async () => {
		readerLogin2FAMock.mockResolvedValue(err("Invalid authentication code")).mockClear();
		const { isAuthenticated, login2FA } = useReaderAuth();
		await expect(login2FA("mfa-x", "000000")).rejects.toThrow("Invalid authentication code");
		expect(isAuthenticated.value).toBe(false);
	});
});
