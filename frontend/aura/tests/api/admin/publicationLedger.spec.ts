import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	backfillPublicationLedger,
	getPublicationLedger,
	getPublicationManifestCoverage,
	verifyPublicationLedger,
} from "~~/api/admin/publicationLedger";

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

describe("admin publication ledger client", () => {
	it("loads the paginated ledger with an authenticated GET", async () => {
		await getPublicationLedger();

		expect(commandCalls[0].path).toBe("/api/admin/publication-manifests/ledger?page=1&limit=20");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.method).toBeUndefined();
		expect(commandCalls[0].options.body).toBeUndefined();
	});

	it("passes page and limit overrides to the admin ledger endpoint", async () => {
		await getPublicationLedger({ page: 3, limit: 50 });

		expect(commandCalls[0].path).toBe("/api/admin/publication-manifests/ledger?page=3&limit=50");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("backfills with an authenticated POST and no body", async () => {
		await backfillPublicationLedger();

		expect(commandCalls[0].path).toBe("/api/admin/publication-manifests/ledger/backfill");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.body).toBeUndefined();
	});

	it("verifies the ledger with an authenticated GET", async () => {
		await verifyPublicationLedger();

		expect(commandCalls[0].path).toBe("/api/publication-manifests/ledger/verify");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.method).toBeUndefined();
	});

	it("loads manifest coverage with an authenticated GET", async () => {
		await getPublicationManifestCoverage();

		expect(commandCalls[0].path).toBe("/api/admin/publication-manifests/coverage");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		expect(commandCalls[0].options.method).toBeUndefined();
		expect(commandCalls[0].options.body).toBeUndefined();
	});
});
