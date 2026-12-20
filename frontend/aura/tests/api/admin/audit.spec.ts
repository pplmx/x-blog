import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";
import { ref } from "vue";
import { AUDIT_ACTIONS, exportAdminAuditLogs, useAdminAuditLogs } from "~~/api/admin/audit";

let queryCalls: Array<{ path: unknown; options: Record<string, unknown> }>;
let commandCalls: Array<{ path: string; options: Record<string, unknown> }>;

beforeEach(() => {
	queryCalls = [];
	commandCalls = [];
	vi.stubGlobal("useRuntimeConfig", () => ({
		public: { apiUrl: "https://api.example.test" },
	}));
	vi.stubGlobal("$fetch", ((path: string, options: Record<string, unknown> = {}) => {
		commandCalls.push({ path, options });
		return Promise.resolve({});
	}) as Mock);
	vi.stubGlobal(
		"useFetch",
		vi.fn((path: unknown, options: Record<string, unknown> = {}) => {
			queryCalls.push({ path, options });
			return { data: null, error: null };
		}) as Mock,
	);
	vi.stubGlobal("localStorage", {
		getItem: (key: string) => (key === "admin_token" ? "admin-jwt" : null),
	});
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("admin audit query", () => {
	it("builds a reactive filtered path with admin headers and no SSR fetch", () => {
		const filters = ref({
			page: 1,
			limit: 20,
			action: "",
			target: "",
			actor_id: undefined as number | undefined,
			date_from: "",
			date_to: "",
		});
		useAdminAuditLogs(() => {
			const actor = filters.value.actor_id;
			return {
				page: filters.value.page,
				limit: filters.value.limit,
				action: filters.value.action || undefined,
				target: filters.value.target || undefined,
				actor_id: actor,
				date_from: filters.value.date_from || undefined,
				date_to: filters.value.date_to || undefined,
			};
		});

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/admin/audit-logs?page=1&limit=20");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(queryCalls[0].options.server).toBe(false);

		filters.value = {
			page: 2,
			limit: 50,
			action: "media.delete",
			target: "privacy",
			actor_id: 7,
			date_from: "2026-12-01",
			date_to: "2026-12-16",
		};
		expect(path()).toBe(
			"/api/admin/audit-logs?page=2&limit=50&action=media.delete&target=privacy&actor_id=7&date_from=2026-12-01&date_to=2026-12-16",
		);
	});

	it("exports filtered audit events with admin headers", async () => {
		await exportAdminAuditLogs();
		expect(commandCalls[0].path).toBe("/api/admin/audit-logs/export");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });

		await exportAdminAuditLogs({
			action: "media.delete",
			target: "privacy",
			actor_id: 7,
			date_from: "2026-12-01",
			date_to: "2026-12-16",
		});
		expect(commandCalls[1].path).toBe(
			"/api/admin/audit-logs/export?action=media.delete&target=privacy&actor_id=7&date_from=2026-12-01&date_to=2026-12-16",
		);
		expect(commandCalls[1].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("exposes unique known action keys for the filter", () => {
		expect(new Set(AUDIT_ACTIONS).size).toBe(AUDIT_ACTIONS.length);
		expect(AUDIT_ACTIONS).toContain("backup.restore");
		expect(AUDIT_ACTIONS).toContain("media.cleanup");
		expect(AUDIT_ACTIONS).toContain("admin_user.role_change");
		expect(AUDIT_ACTIONS).toContain("admin_passkey.register");
		expect(AUDIT_ACTIONS).toContain("admin_passkey.delete");
		expect(AUDIT_ACTIONS).toContain("webmention.approve");
		expect(AUDIT_ACTIONS).toContain("webmention.reject");
		expect(AUDIT_ACTIONS).toContain("webmention.send");
		expect(AUDIT_ACTIONS).toContain("ai_translation.generate");
		expect(AUDIT_ACTIONS).toContain("ai_summary.generate");
		expect(AUDIT_ACTIONS).toContain("ai_review.generate");
		expect(AUDIT_ACTIONS).toContain("publication_manifest.issue");
		expect(AUDIT_ACTIONS).toContain("publication_manifest.ledger_backfill");
	});
});
