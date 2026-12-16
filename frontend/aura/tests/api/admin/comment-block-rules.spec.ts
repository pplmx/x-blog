import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	createCommentBlockRule,
	deleteCommentBlockRule,
	listCommentBlockRules,
} from "~~/api/admin/comment-block-rules";

let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({});
	}) as Mock);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin comment block rules API", () => {
	it("lists rules with admin headers", async () => {
		await listCommentBlockRules();

		expect(commandCalls[0].path).toBe("/api/admin/comment-block-rules");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("creates a rule with POST and a JSON body", async () => {
		await createCommentBlockRule("domain", "spam.example.com");

		expect(commandCalls[0].path).toBe("/api/admin/comment-block-rules");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({
			kind: "domain",
			value: "spam.example.com",
		});
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
	});

	it("deletes a rule by id", async () => {
		await deleteCommentBlockRule(12);

		expect(commandCalls[0].path).toBe("/api/admin/comment-block-rules/12");
		expect(commandCalls[0].options.method).toBe("DELETE");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});
});
