import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	applyAdminPostTemplate,
	createAdminPostTemplate,
	deleteAdminPostTemplate,
	listAdminPostTemplates,
	updateAdminPostTemplate,
	useAdminPostTemplates,
} from "~~/api/admin/templates";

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

const payload = {
	name: "Weekly digest",
	body: "# body",
	category_name: "AI",
	tags: ["python"],
	series_slug: "deep-dive",
};

describe("admin post template queries", () => {
	it("lists templates reactively with admin headers and no SSR fetch", () => {
		useAdminPostTemplates();

		expect(queryCalls[0]?.path).toBe("/api/admin/post-templates");
		expect(queryCalls[0]?.options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(queryCalls[0]?.options.server).toBe(false);
	});
});

describe("admin post template commands", () => {
	it("lists templates imperatively", async () => {
		await listAdminPostTemplates();
		expect(commandCalls[0]?.path).toBe("/api/admin/post-templates");
		expect(commandCalls[0]?.options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("creates, updates and deletes templates", async () => {
		await createAdminPostTemplate(payload);
		expect(commandCalls[0]).toMatchObject({
			path: "/api/admin/post-templates",
			options: {
				method: "POST",
				body: payload,
				headers: { "Content-Type": "application/json", Authorization: "Bearer admin-jwt" },
			},
		});

		await updateAdminPostTemplate(4, payload);
		expect(commandCalls[1]).toMatchObject({
			path: "/api/admin/post-templates/4",
			options: { method: "PUT", body: payload },
		});

		await deleteAdminPostTemplate(4);
		expect(commandCalls[2]?.path).toBe("/api/admin/post-templates/4");
		expect(commandCalls[2]?.options.method).toBe("DELETE");
	});

	it("applies a template with optional explicit fields", async () => {
		await applyAdminPostTemplate(4);
		expect(commandCalls[0]).toMatchObject({
			path: "/api/admin/post-templates/4/apply",
			options: { method: "POST", body: {} },
		});

		await applyAdminPostTemplate(4, { post_id: 9, fields: ["body"] });
		expect(commandCalls[1]?.options.body).toEqual({ post_id: 9, fields: ["body"] });
	});
});
