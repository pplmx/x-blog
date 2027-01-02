/**
 * Admin Users Page Tests
 *
 * Tests the admin users page: loading state, error state, empty state,
 * creating a user (with input validation + password match), deleting a user
 * with confirmation, and the self-delete guard.
 *
 * Mocks the useAdminUsers, createAdminUser, deleteAdminUser api/admin/users functions.
 * Uses a <Suspense> wrapper since the page uses `await useAdminUsers()` in
 * <script setup>.
 */

import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { mountWithSuspense } from "./helpers.ts";

const {
	mockFetchAdminUsers,
	mockCreateAdminUser,
	mockDeleteAdminUser,
	mockUpdateAdminUser,
	mockUploadAdminUserAvatar,
	mockRemoveAdminUserAvatar,
} = vi.hoisted(() => ({
	mockFetchAdminUsers: vi.fn(),
	mockCreateAdminUser: vi.fn(),
	mockDeleteAdminUser: vi.fn(),
	mockUpdateAdminUser: vi.fn(),
	mockUploadAdminUserAvatar: vi.fn(),
	mockRemoveAdminUserAvatar: vi.fn(),
}));

vi.mock("~~/api/admin/users", () => ({
	useAdminUsers: mockFetchAdminUsers,
	createAdminUser: mockCreateAdminUser,
	deleteAdminUser: mockDeleteAdminUser,
	updateAdminUser: mockUpdateAdminUser,
	uploadAdminUserAvatar: mockUploadAdminUserAvatar,
	removeAdminUserAvatar: mockRemoveAdminUserAvatar,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const originalConfirm = window.confirm;
const originalLocalStorageGetItem = window.localStorage?.getItem;

const mockUsers = [
	{ id: 1, username: "admin", is_superuser: true },
	{ id: 2, username: "editor", is_superuser: false },
];

async function loadPage() {
	const { default: UsersPage } = await import("@/pages/admin/users.vue");
	return UsersPage;
}

describe("Admin Users Page", () => {
	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
		window.confirm = originalConfirm;
		if (window.localStorage) {
			window.localStorage.getItem =
				originalLocalStorageGetItem as typeof window.localStorage.getItem;
		}
	});

	describe("Loading state", () => {
		it("renders loading message when users are pending", async () => {
			mockFetchAdminUsers.mockReturnValue({
				data: ref(null),
				pending: ref(true),
				error: ref(null),
				refresh: vi.fn(),
			});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			expect(wrapper.text()).toContain("加载中");
		});
	});

	describe("Error state", () => {
		it("renders the localized load-failed message (never the raw ofetch string)", async () => {
			mockFetchAdminUsers.mockReturnValue({
				data: ref(null),
				pending: ref(false),
				error: ref({ message: "Fetch error" }),
				refresh: vi.fn(),
			});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			// Round-445 audit: the load-failure block must not leak error.message
			// (ofetch's technical string) — it shows the localized line instead.
			expect(wrapper.text()).toContain("加载用户列表失败，请重试。");
			expect(wrapper.text()).not.toContain("Fetch error");
		});
	});

	describe("Empty state", () => {
		it("renders empty state when no users exist", async () => {
			mockFetchAdminUsers.mockReturnValue({
				data: ref([]),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			expect(wrapper.text()).toContain("暂无用户");
		});
	});

	describe("Populated state", () => {
		beforeEach(() => {
			// Default: no JWT in localStorage, so currentUserId stays null.
			if (window.localStorage) {
				window.localStorage.getItem = vi.fn(() => null);
			}
			mockFetchAdminUsers.mockReturnValue({
				data: ref(structuredClone(mockUsers)),
				pending: ref(false),
				error: ref(null),
				refresh: vi.fn(),
			});
		});

		it("renders the page heading", async () => {
			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			expect(wrapper.text()).toContain("管理用户");
		});

		it("renders existing usernames and superuser badge", async () => {
			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			expect(wrapper.text()).toContain("admin");
			expect(wrapper.text()).toContain("editor");
			expect(wrapper.text()).toContain("超级管理员");
		});

		it("updates another user's role via PATCH", async () => {
			mockUpdateAdminUser.mockResolvedValue({ id: 2, username: "editor", role: "superuser" });
			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);
			const selects = wrapper.findAll("select");
			await selects[1].setValue("superuser");
			await flushPromises();
			expect(mockUpdateAdminUser).toHaveBeenCalledWith(2, { role: "superuser" });
			expect(wrapper.text()).toContain("角色已更新");
		});

		it("creates a user when valid input is provided", async () => {
			mockCreateAdminUser.mockResolvedValue({});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("newadmin");
			await inputs[1].setValue("secretpass1");
			await inputs[2].setValue("secretpass1");
			// Fourth input is the optional pen name; the
			// bio textarea is separate; the submit button follows
			// (4 inputs + 1 button).
			await wrapper.find("button[type=submit]").trigger("submit");
			await flushPromises();

			expect(mockCreateAdminUser).toHaveBeenCalledWith({
				username: "newadmin",
				password: "secretpass1",
				display_name: null,
				bio: null,
			});
		});

		it("passes the public pen name when provided at create", async () => {
			mockCreateAdminUser.mockResolvedValue({});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("newadmin");
			await inputs[1].setValue("secretpass1");
			await inputs[2].setValue("secretpass1");
			await inputs[3].setValue("Riki the Writer");
			await wrapper.find("button[type=submit]").trigger("submit");
			await flushPromises();

			expect(mockCreateAdminUser).toHaveBeenCalledWith({
				username: "newadmin",
				password: "secretpass1",
				display_name: "Riki the Writer",
				bio: null,
			});
		});

		it("does not create a user when passwords mismatch", async () => {
			mockCreateAdminUser.mockResolvedValue({});

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("newadmin");
			await inputs[1].setValue("secretpass1");
			await inputs[2].setValue("different1");
			await wrapper.find("button[type=submit]").trigger("submit");
			await flushPromises();

			expect(mockCreateAdminUser).not.toHaveBeenCalled();
			expect(wrapper.text()).toContain("两次输入的密码不一致");
		});

		it("single-flights a double submit so a duplicate admin is never created (sibling-guard parity)", async () => {
			// The submit button is disabled once processing starts, but a redundant
			// submit event (Enter then click, or a double fire before the disabled
			// state paints) would otherwise issue two createAdminUser calls — two
			// admin accounts with the same credentials. Every sibling create form
			// (categories/tags/series) carries this guard (deep-dive finding).
			let resolveCreate: (v: unknown) => void;
			const pendingCreate = new Promise((resolve) => {
				resolveCreate = resolve;
			});
			mockCreateAdminUser.mockReturnValue(pendingCreate);

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const inputs = wrapper.findAll("input");
			await inputs[0].setValue("newadmin");
			await inputs[1].setValue("secretpass1");
			await inputs[2].setValue("secretpass1");
			// Trigger on the FORM (like the reader-login single-flight spec): the
			// submit button disables once processing starts, so clicking IT twice is
			// already inert — the real double-fire is a form submit that bypasses
			// the disabled button (Enter in the input fires the <form>`s handler).
			const form = wrapper.find("form");
			await form.trigger("submit");
			await form.trigger("submit");
			await flushPromises();

			expect(mockCreateAdminUser).toHaveBeenCalledTimes(1);

			resolveCreate?.({});
			await flushPromises();
		});

		it("deletes a user after confirmation", async () => {
			mockDeleteAdminUser.mockResolvedValue({});
			window.confirm = vi.fn(() => true);

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const deleteButtons = wrapper.findAll("button").filter((b) => b.text().includes("删除"));
			await deleteButtons[0].trigger("click");
			await flushPromises();

			expect(mockDeleteAdminUser).toHaveBeenCalledWith(1);
		});

		it("disables delete for the current user (decoded from JWT sub)", async () => {
			// Fake JWT whose payload sub = 1 (the admin user id).
			const b64u = (s: string) =>
				btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
			const token = `${b64u('{"alg":"HS256"}')}.${b64u('{"sub":1}')}.sig`;
			if (window.localStorage) {
				window.localStorage.getItem = vi.fn(() => token);
			}

			const UsersPage = await loadPage();
			const wrapper = await mountWithSuspense(UsersPage);

			const deleteButtons = wrapper.findAll("button").filter((b) => b.text().includes("删除"));
			// admin (id 1) is the current user -> its delete button is disabled.
			expect(deleteButtons[0].attributes("disabled")).toBeDefined();
			// editor (id 2) is still deletable.
			expect(deleteButtons[1].attributes("disabled")).toBeUndefined();
		});

		describe("public pen name ", () => {
			const editButtons = (wrapper: VueWrapper) => wrapper.findAll("button[aria-label='编辑笔名']");
			// After the editor opens, the row's pen-name input is the last
			// <input> in the DOM. Guard with explicit throws (not `!`) so the
			// non-null assertions neither appear in the test nor fail the gate.
			function editorInput(wrapper: VueWrapper) {
				// The last non-file input in the DOM is the inline pen-name
				// editor (avatar rows add type=file inputs after it).
				const inputs = wrapper.findAll("input").filter((i) => i.attributes("type") !== "file");
				const input = inputs[inputs.length - 1];
				if (!input) throw new Error("expected the pen-name editor input");
				return input;
			}
			function findButton(wrapper: VueWrapper, text: string) {
				const button = wrapper.findAll("button").find((b) => b.text().includes(text));
				if (!button) throw new Error(`expected a button containing "${text}"`);
				return button;
			}

			it("shows an existing pen name under the username", async () => {
				mockFetchAdminUsers.mockReturnValue({
					data: ref([
						{ id: 1, username: "admin", is_superuser: true, display_name: "Riki" },
						{ id: 2, username: "editor", is_superuser: false },
					]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);
				expect(wrapper.text()).toContain("Riki");
				expect(wrapper.text()).toContain("未设置公开笔名");
			});

			it("saves a new pen name inline via PATCH", async () => {
				mockUpdateAdminUser.mockResolvedValue({});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				// Open the editor on the first (admin) row.
				await editButtons(wrapper)[0].trigger("click");
				await editorInput(wrapper).setValue("New Pen");
				// The inline Save button lives in the editing row.
				await findButton(wrapper, "保存").trigger("click");
				await flushPromises();

				expect(mockUpdateAdminUser).toHaveBeenCalledWith(1, { display_name: "New Pen" });
			});

			it("clears the pen name with an empty save (back to no public identity)", async () => {
				mockUpdateAdminUser.mockResolvedValue({});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				await editButtons(wrapper)[0].trigger("click");
				await editorInput(wrapper).setValue("   ");
				await findButton(wrapper, "保存").trigger("click");
				await flushPromises();

				expect(mockUpdateAdminUser).toHaveBeenCalledWith(1, { display_name: null });
			});

			it("cancel discards the draft without calling PATCH", async () => {
				mockUpdateAdminUser.mockResolvedValue({});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				await editButtons(wrapper)[0].trigger("click");
				await editorInput(wrapper).setValue("Discarded");
				// "取消" only appears on the inline cancel — the create form has
				// no cancel button, so the filter needs no further disambiguation.
				await findButton(wrapper, "取消").trigger("click");
				await flushPromises();

				expect(mockUpdateAdminUser).not.toHaveBeenCalled();
			});
		});

		describe("public 'about this writer' bio ", () => {
			const bioButtons = (wrapper: VueWrapper) => wrapper.findAll("button[aria-label='编辑简介']");
			// The bio editor is a <textarea>; the create form's bio textarea is
			// the first one, per-row editors are added after the pen-name input.
			function bioEditor(wrapper: VueWrapper) {
				const textareas = wrapper.findAll("textarea");
				const bio = textareas[textareas.length - 1];
				if (!bio) throw new Error("expected the bio editor textarea");
				return bio;
			}
			function findButton(wrapper: VueWrapper, text: string) {
				const button = wrapper.findAll("button").find((b) => b.text().includes(text));
				if (!button) throw new Error(`expected a button containing "${text}"`);
				return button;
			}

			it("shows an existing writer bio under the username", async () => {
				mockFetchAdminUsers.mockReturnValue({
					data: ref([
						{
							id: 1,
							username: "admin",
							is_superuser: true,
							display_name: "Riki",
							bio: "Long-form on type systems.",
						},
						{ id: 2, username: "editor", is_superuser: false },
					]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);
				expect(wrapper.text()).toContain("Long-form on type systems.");
				expect(wrapper.text()).toContain("无作者简介");
			});

			it("saves a writer bio inline via PATCH", async () => {
				mockUpdateAdminUser.mockResolvedValue({});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				await bioButtons(wrapper)[0].trigger("click");
				await bioEditor(wrapper).setValue("Design researcher by day.");
				await findButton(wrapper, "保存").trigger("click");
				await flushPromises();

				expect(mockUpdateAdminUser).toHaveBeenCalledWith(1, {
					bio: "Design researcher by day.",
				});
			});

			it("clears the writer bio with an empty save (back to no bio)", async () => {
				mockUpdateAdminUser.mockResolvedValue({});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				await bioButtons(wrapper)[0].trigger("click");
				await bioEditor(wrapper).setValue("   ");
				await findButton(wrapper, "保存").trigger("click");
				await flushPromises();

				expect(mockUpdateAdminUser).toHaveBeenCalledWith(1, { bio: null });
			});
		});

		describe("public profile picture ", () => {
			function avatarInputs(wrapper: VueWrapper) {
				return wrapper.findAll("input[type=file]");
			}
			function findButton(wrapper: VueWrapper, text: string) {
				const button = wrapper.findAll("button").find((b) => b.text().includes(text));
				if (!button) throw new Error(`expected a button containing "${text}"`);
				return button;
			}

			it("renders the existing avatar thumbnail and the upload control", async () => {
				mockFetchAdminUsers.mockReturnValue({
					data: ref([
						{ id: 1, username: "admin", is_superuser: true, avatar_url: "/static/avatars/a1.png" },
						{ id: 2, username: "editor", is_superuser: false },
					]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);
				// The avatar thumbnail only exists on the row that has one.
				const avatars = wrapper.findAll("img");
				expect(avatars.length).toBe(1);
				expect(avatars[0].attributes("src")).toBe("/static/avatars/a1.png");
				// Upload control available; no remove button on the avatar-less row.
				expect(avatarInputs(wrapper).length).toBe(2);
			});

			it("uploads a chosen image for the writer", async () => {
				mockUploadAdminUserAvatar.mockResolvedValue({});
				mockFetchAdminUsers.mockReturnValue({
					data: ref([
						{ id: 1, username: "admin", is_superuser: true },
						{ id: 2, username: "editor", is_superuser: false },
					]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				// Simulate the browser setting a File on the hidden input.
				const file = new File(["x"], "face.png", { type: "image/png" });
				const input = avatarInputs(wrapper)[0];
				Object.defineProperty(input.element, "files", {
					configurable: true,
					value: [file],
				});
				await input.trigger("change");
				await flushPromises();

				expect(mockUploadAdminUserAvatar).toHaveBeenCalledWith(1, file);
			});

			it("rejects a non-image pick without calling upload", async () => {
				mockFetchAdminUsers.mockReturnValue({
					data: ref([{ id: 1, username: "admin", is_superuser: true }]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				const input = avatarInputs(wrapper)[0];
				const file = new File(["x"], "note.txt", { type: "text/plain" });
				Object.defineProperty(input.element, "files", {
					configurable: true,
					value: [file],
				});
				await input.trigger("change");
				await flushPromises();

				expect(mockUploadAdminUserAvatar).not.toHaveBeenCalled();
				expect(wrapper.text()).toContain("请选择图片文件");
			});

			it("removes the writer's avatar with the remove button", async () => {
				mockRemoveAdminUserAvatar.mockResolvedValue({});
				mockFetchAdminUsers.mockReturnValue({
					data: ref([
						{ id: 1, username: "admin", is_superuser: true, avatar_url: "/static/avatars/a1.png" },
					]),
					pending: ref(false),
					error: ref(null),
					refresh: vi.fn(),
				});

				const UsersPage = await loadPage();
				const wrapper = await mountWithSuspense(UsersPage);

				await findButton(wrapper, "移除").trigger("click");
				await flushPromises();

				expect(mockRemoveAdminUserAvatar).toHaveBeenCalledWith(1);
			});
		});
	});
});
