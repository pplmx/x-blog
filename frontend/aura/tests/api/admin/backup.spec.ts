import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vite-plus/test";

import {
	getAdminBackup,
	getAdminMediaArchive,
	previewAdminBackup,
	restoreAdminBackup,
	restoreAdminMediaArchive,
} from "~~/api/admin/backup";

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

describe("admin backup", () => {
	it("downloads the full backup snapshot with admin headers", async () => {
		await getAdminBackup();

		expect(commandCalls[0].path).toBe("/api/admin/backup");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
	});

	it("previews a snapshot with a JSON POST and admin headers", async () => {
		await previewAdminBackup({ format: "x-blog-backup", version: 1, posts: [] });

		expect(commandCalls[0].path).toBe("/api/admin/backup/preview");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.body).toEqual({
			format: "x-blog-backup",
			version: 1,
			posts: [],
		});
	});

	it("restores a snapshot with a JSON POST and admin headers", async () => {
		await restoreAdminBackup({ format: "x-blog-backup", version: 1, posts: [] });

		expect(commandCalls[0].path).toBe("/api/admin/backup/restore");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({
			"Content-Type": "application/json",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.body).toEqual({
			format: "x-blog-backup",
			version: 1,
			posts: [],
		});
	});

	it("downloads the media archive as a ZIP blob with admin headers", async () => {
		await getAdminMediaArchive();

		expect(commandCalls[0].path).toBe("/api/admin/backup/media");
		expect(commandCalls[0].options.headers).toEqual({
			Accept: "application/zip",
			Authorization: "Bearer admin-jwt",
		});
		expect(commandCalls[0].options.responseType).toBe("blob");
	});

	it("restores a media archive as multipart FormData with admin headers", async () => {
		const file = new File(["zip"], "media.zip", { type: "application/zip" });
		await restoreAdminMediaArchive(file);

		expect(commandCalls[0].path).toBe("/api/admin/backup/media/restore");
		expect(commandCalls[0].options.method).toBe("POST");
		expect(commandCalls[0].options.headers).toEqual({ Authorization: "Bearer admin-jwt" });
		const body = commandCalls[0].options.body as FormData;
		expect(body).toBeInstanceOf(FormData);
		expect(body.get("file")).toBe(file);
	});
});
