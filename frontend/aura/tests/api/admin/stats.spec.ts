import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	getAdminCommentActivity,
	getAdminDecayStats,
	getAdminFeedbackStats,
	getAdminFollowStats,
	getAdminSearchStats,
	getAdminViewsTrend,
} from "~~/api/admin/stats";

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

describe("admin stats", () => {
	it("fetches the views trend with the requested day window", async () => {
		await getAdminViewsTrend(7);

		expect(commandCalls[0].path).toBe("/api/admin/stats/views?days=7");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("fetches follow stats with admin headers", async () => {
		await getAdminFollowStats();

		expect(commandCalls[0].path).toBe("/api/admin/stats/follows");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("fetches structured search stats with admin headers", async () => {
		await getAdminSearchStats();

		expect(commandCalls[0].path).toBe("/api/admin/stats/searches");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("fetches feedback stats with admin headers", async () => {
		await getAdminFeedbackStats();

		expect(commandCalls[0].path).toBe("/api/admin/stats/feedback");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("fetches content decay stats with admin headers", async () => {
		await getAdminDecayStats();

		expect(commandCalls[0].path).toBe("/api/admin/stats/views/decay");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("fetches comment activity with admin headers", async () => {
		await getAdminCommentActivity();

		expect(commandCalls[0].path).toBe("/api/admin/stats/comments");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});
});
