import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import { adminLogin, changeAdminPassword } from "~~/api/admin/auth";

let queryCalls: Array<{ path: unknown; options: Record<string, unknown> }>;
let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	queryCalls = [];
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal(
		"useFetch",
		vi.fn((path: unknown, options: Record<string, unknown> = {}) => {
			queryCalls.push({ path, options });
			return { data: null, error: null };
		}),
	);
	vi.stubGlobal("$fetch", (async (path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return {};
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin auth", () => {
	it("changes the admin password with a JSON POST and admin headers", async () => {
		await changeAdminPassword("old-secret", "new-secret");

		expect(commandCalls[0].path).toBe("/api/admin/password");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.body).toEqual({
			current_password: "old-secret",
			new_password: "new-secret",
		});
	});

	it("logs in against /api/admin/login as a form-urlencoded POST", () => {
		adminLogin("root", "hunter2");

		expect(queryCalls[0].path).toBe("/api/admin/login");
		expect(queryCalls[0].options.method).toBe("POST");
		const headers = queryCalls[0].options.headers as Record<string, string>;
		expect(headers["Content-Type"]).toBe("application/x-www-form-urlencoded");
		const body = queryCalls[0].options.body as URLSearchParams;
		expect(body).toBeInstanceOf(URLSearchParams);
		expect(body.get("username")).toBe("root");
		expect(body.get("password")).toBe("hunter2");
	});
});
