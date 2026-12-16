import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";
import { ref } from "vue";
import {
	createAdminRedirect,
	deleteAdminRedirect,
	toggleAdminRedirect,
	updateAdminRedirect,
	useAdminRedirects,
} from "~~/api/admin/redirects";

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

describe("admin redirects API", () => {
	it("builds a reactive filtered redirect path with admin headers", () => {
		const filters = ref({
			page: 1,
			limit: 20,
			kind: "",
			q: "",
			target: "",
			enabled: undefined as boolean | undefined,
			is_manual: undefined as boolean | undefined,
		});
		useAdminRedirects(() => ({
			page: filters.value.page,
			limit: filters.value.limit,
			kind: filters.value.kind || undefined,
			q: filters.value.q || undefined,
			target: filters.value.target || undefined,
			enabled: filters.value.enabled,
			is_manual: filters.value.is_manual,
		}));

		const path = queryCalls[0].path as () => string;
		expect(path()).toBe("/api/admin/redirects?page=1&limit=20");
		expect(queryCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(queryCalls[0].options.server).toBe(false);

		filters.value = {
			page: 2,
			limit: 50,
			kind: "post",
			q: "old",
			target: "live-post",
			enabled: false,
			is_manual: true,
		};
		expect(path()).toBe(
			"/api/admin/redirects?page=2&limit=50&kind=post&q=old&target=live-post&enabled=false&is_manual=true",
		);
	});

	it("sends create/update/toggle/delete commands with admin auth", async () => {
		await createAdminRedirect({
			kind: "post",
			old_slug: "old-post",
			new_slug: "new-post",
			enabled: true,
		});
		await updateAdminRedirect(3, { new_slug: "next-post" });
		await toggleAdminRedirect(3);
		await deleteAdminRedirect(3);

		expect(commandCalls[0].path).toBe("/api/admin/redirects");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.body).toEqual({
			kind: "post",
			old_slug: "old-post",
			new_slug: "new-post",
			enabled: true,
		});
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[1].path).toBe("/api/admin/redirects/3");
		expect(commandCalls[1].options.method).toBe("PATCH");
		expect(commandCalls[1].options.body).toEqual({ new_slug: "next-post" });
		expect(commandCalls[2].path).toBe("/api/admin/redirects/3/toggle");
		expect(commandCalls[2].options.method).toBe("POST");
		expect(commandCalls[3].path).toBe("/api/admin/redirects/3");
		expect(commandCalls[3].options.method).toBe("DELETE");
	});
});
