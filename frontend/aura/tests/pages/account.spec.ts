/**
 * Account settings page tests.
 *
 * Four sections: edit display name (PATCH + setProfile), change sign-in email
 * (POST request + emailed link), rotate password (POST +
 * updateToken with the fresh session), and push-device management (list +
 * revoke with confirm). Logged-out visitors see a sign-in prompt.
 *
 * Several tests used global input/form/button indices (e.g. form[1] for the
 * password section); the email section added more inputs/forms/buttons, so the
 * affected selectors are section-scoped (find the section by its title) rather
 * than fragile whole-page indices.
 */

import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import type { ReaderProfile } from "~~/api/reader/auth";
import type { ReaderPushSubscription } from "~~/api/reader/notifications";

const isAuthenticated = ref(false);
const reader = ref<ReaderProfile | null>(null);
// Mirrors the real useReaderAuth.setProfile, which replaces the reader state —
// so avatar upload/remove tests observe the image actually disappearing (they
// assert on the rendered DOM, not just the mock call).
const setProfile = vi.fn((profile: ReaderProfile) => {
	reader.value = profile;
});
const updateToken = vi.fn();
const logout = vi.fn();
// Faithful copy of useReaderAuth.isStaleSession so account.vue's dual-401
// handling (dead session vs wrong current password) is exercised realistically
// — the page passes the raw rejected error straight through to it.
const isStaleSession = vi.fn((cause: unknown) => {
	const e = cause as {
		statusCode?: number;
		response?: { status?: number; _data?: { detail?: string } };
	};
	const status = e?.statusCode ?? e?.response?.status;
	if (status !== 401) return false;
	const detail = e?.response?._data?.detail;
	if (typeof detail === "string" && /(?:password|passkey verification)/i.test(detail)) {
		return false;
	}
	return true;
});

vi.mock("../../composables/useReaderAuth", () => ({
	useReaderAuth: () => ({
		isAuthenticated,
		reader,
		setProfile,
		updateToken,
		logout,
		isStaleSession,
	}),
}));

vi.mock("../../composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

const mockUpdateMyProfile = vi.fn();
const mockSetupReader2FA = vi.fn();
const mockEnableReader2FA = vi.fn();
const mockDisableReader2FA = vi.fn();
const mockRegenerateReaderRecoveryCodes = vi.fn();
const mockRequestEmailChange = vi.fn();
const mockChangeMyPassword = vi.fn();
const mockFetchPushSubscriptions = vi.fn();
const mockRevokePushSubscription = vi.fn();
const mockFetchCategories = vi.fn();
const mockUpdatePushSubscriptionPrefs = vi.fn();
const mockDeleteReaderAccount = vi.fn();
const mockFetchReaderDataExport = vi.fn();
const mockUploadReaderAvatar = vi.fn();
const mockRemoveReaderAvatar = vi.fn();
const mockFetchReaderSeriesFollows = vi.fn();
const mockFetchReaderAuthorFollows = vi.fn();
const mockUnfollowReaderAuthor = vi.fn();
const mockSetAuthorFollowNotify = vi.fn();
// Reader-to-reader follow — no notify toggle yet, so
// only the list + unfollow are wired.
const mockFetchReaderFollows = vi.fn();
const mockUnfollowReader = vi.fn();
// Reader blocks — list + one-click unblock.
const mockFetchReaderBlocks = vi.fn();
const mockUnblockReader = vi.fn();
const mockUnfollowReaderSeries = vi.fn();
const mockSetSeriesFollowNotify = vi.fn();
const mockFetchReaderCategoryFollows = vi.fn();
const mockUnfollowReaderCategory = vi.fn();
const mockSetCategoryFollowNotify = vi.fn();
const mockFetchReaderTagFollows = vi.fn();
const mockUnfollowReaderTag = vi.fn();
const mockSetTagFollowNotify = vi.fn();
const mockFetchMyPostSubscriptions = vi.fn();
const mockUnsubscribeFromPostThread = vi.fn();
const mockGetReaderPasskeys = vi.fn();
const mockDeleteReaderPasskey = vi.fn();
const mockRegisterReaderPasskey = vi.fn();
const mockStepUpReaderPasskey = vi.fn();
const mockPasskeysSupported = vi.fn(() => false);
const mockIsPasskeyCancellation = vi.fn(() => false);

vi.mock("~~/api/reader/follows", () => ({
	getReaderSeriesFollows: mockFetchReaderSeriesFollows,
	unfollowReaderSeries: mockUnfollowReaderSeries,
	setSeriesFollowNotify: mockSetSeriesFollowNotify,
	getReaderCategoryFollows: mockFetchReaderCategoryFollows,
	unfollowReaderCategory: mockUnfollowReaderCategory,
	setCategoryFollowNotify: mockSetCategoryFollowNotify,
	getReaderTagFollows: mockFetchReaderTagFollows,
	unfollowReaderTag: mockUnfollowReaderTag,
	setTagFollowNotify: mockSetTagFollowNotify,
	getReaderAuthorFollows: mockFetchReaderAuthorFollows,
	unfollowReaderAuthor: mockUnfollowReaderAuthor,
	setAuthorFollowNotify: mockSetAuthorFollowNotify,
	getReaderFollows: mockFetchReaderFollows,
	unfollowReader: mockUnfollowReader,
}));
vi.mock("~~/api/reader/blocks", () => ({
	getBlockedReaders: mockFetchReaderBlocks,
	unblockReader: mockUnblockReader,
}));
vi.mock("~~/api/reader/account", () => ({
	changeReaderPassword: mockChangeMyPassword,
	deleteReaderAccount: mockDeleteReaderAccount,
	getReaderDataExport: mockFetchReaderDataExport,
	updateReaderProfile: mockUpdateMyProfile,
	uploadReaderAvatar: mockUploadReaderAvatar,
	removeReaderAvatar: mockRemoveReaderAvatar,
	setupReader2FA: mockSetupReader2FA,
	enableReader2FA: mockEnableReader2FA,
	disableReader2FA: mockDisableReader2FA,
	regenerateReaderRecoveryCodes: mockRegenerateReaderRecoveryCodes,
}));

// account.vue renders the enrollment QR client-side from the provisioning URI
// with the `qrcode` package (dynamic import inside startTwoFactorSetup) — mock a
// tiny data URL so the happy path is deterministic and does no real work.
vi.mock("qrcode", () => ({
	default: { toDataURL: vi.fn(() => Promise.resolve("data:image/png;base64,QUJD")) },
}));
vi.mock("~~/api/reader/auth", () => ({
	requestEmailChange: mockRequestEmailChange,
}));
vi.mock("~~/api/reader/notifications", () => ({
	getMyPushSubscriptions: mockFetchPushSubscriptions,
	revokeMyPushSubscription: mockRevokePushSubscription,
	updateMyPushSubscriptionPrefs: mockUpdatePushSubscriptionPrefs,
}));
vi.mock("~~/api/reader/subscriptions", () => ({
	getMyPostSubscriptions: mockFetchMyPostSubscriptions,
	unsubscribeFromPostThread: mockUnsubscribeFromPostThread,
}));
vi.mock("~~/api/public/taxonomy", () => ({
	getCategories: mockFetchCategories,
}));
vi.mock("~~/api/reader/passkeys", () => ({
	getReaderPasskeys: mockGetReaderPasskeys,
	deleteReaderPasskey: mockDeleteReaderPasskey,
}));
vi.mock("~~/composables/usePasskeys", () => ({
	passkeysSupported: mockPasskeysSupported,
	isPasskeyCancellation: mockIsPasskeyCancellation,
}));
vi.mock("~~/composables/useReaderPasskeys", () => ({
	registerReaderPasskey: mockRegisterReaderPasskey,
	stepUpReaderPasskey: mockStepUpReaderPasskey,
}));

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
	// Render the `to` prop as data-to so tests can assert link targets (e.g.
	// a followed category deep-links to the home filter).
	NuxtLink: {
		props: ["to"],
		template: '<a class="nuxt-link-stub" :data-to="JSON.stringify(to)"><slot/></a>',
	},
};

let Account: unknown;

async function mountPage() {
	Account = Account ?? (await import("~/pages/account.vue")).default;
	const wrapper = mount(Account as never, { global: { stubs } });
	await flushPromises();
	return wrapper;
}

/** Scope a whole section by its h2-title text so per-section selector work is
 * independent of how many inputs/forms/buttons other sections add to the page
 * (the email section added more of all three; whole-page indices are brittle). */
function sectionByText(wrapper: VueWrapper, text: string) {
	const section = wrapper.findAll("section").find((s) => s.text().includes(text));
	if (!section) throw new Error(`section containing "${text}" not found`);
	return section;
}

function makeDevice(overrides: Partial<ReaderPushSubscription> = {}): ReaderPushSubscription {
	return {
		id: 1,
		endpoint: "https://fcm.example.com/wpush/v2/abcd",
		created_at: "2024-01-15T10:00:00Z",
		want_new_posts: false,
		new_post_category_id: null,
		...overrides,
	};
}

afterEach(() => {
	vi.clearAllMocks();
	isAuthenticated.value = false;
	reader.value = null;
	mockPasskeysSupported.mockReturnValue(false);
	mockGetReaderPasskeys.mockResolvedValue([]);
	mockIsPasskeyCancellation.mockReturnValue(false);
});

describe("Account settings page", () => {
	it("lists reader passkeys and registers/removes one with password proof", async () => {
		isAuthenticated.value = true;
		mockPasskeysSupported.mockReturnValue(true);
		mockStepUpReaderPasskey.mockResolvedValue("step-up-token");
		mockGetReaderPasskeys
			.mockResolvedValueOnce([
				{
					id: 3,
					name: "Phone",
					created_at: "2026-01-02T03:04:05",
					last_used_at: null,
					transports: ["internal"],
				},
			])
			.mockResolvedValueOnce([
				{
					id: 3,
					name: "Phone",
					created_at: "2026-01-02T03:04:05",
					last_used_at: null,
					transports: ["internal"],
				},
				{
					id: 4,
					name: "Laptop",
					created_at: "2026-01-03T03:04:05",
					last_used_at: null,
					transports: ["internal"],
				},
			])
			.mockResolvedValueOnce([
				{
					id: 4,
					name: "Laptop",
					created_at: "2026-01-03T03:04:05",
					last_used_at: null,
					transports: ["internal"],
				},
			]);
		mockRegisterReaderPasskey.mockResolvedValue({
			id: 4,
			name: "Laptop",
			created_at: "2026-01-03T03:04:05",
			last_used_at: null,
			transports: ["internal"],
		});
		mockDeleteReaderPasskey.mockResolvedValue(undefined);
		const confirmMock = vi.fn().mockReturnValue(true);
		Object.defineProperty(window, "confirm", { value: confirmMock, configurable: true });

		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "Passkey");
		expect(section.text()).toContain("Phone");
		const passwordInput = section.find('input[type="password"]');
		await passwordInput.setValue("readerpass123");
		await section.find('input[type="text"]').setValue("Laptop");
		await section.find("form").trigger("submit.prevent");
		await flushPromises();
		expect(mockStepUpReaderPasskey).toHaveBeenCalledTimes(1);
		expect(mockRegisterReaderPasskey).toHaveBeenCalledWith(
			"Laptop",
			"readerpass123",
			undefined,
			"step-up-token",
		);
		expect(section.text()).toContain("Passkey 已添加。");

		// Delete with the re-entered password and confirmation.
		await section.find('input[type="password"]').setValue("readerpass123");
		const remove = section.findAll("button").find((button) => button.text() === "移除");
		await remove!.trigger("click");
		await flushPromises();
		expect(mockDeleteReaderPasskey).toHaveBeenCalledWith(
			3,
			"readerpass123",
			undefined,
			"step-up-token",
		);
		Reflect.deleteProperty(window, "confirm");
	});

	it("shows a sign-in prompt when logged out", async () => {
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("登录后可以管理你的账号设置");
	});

	it("lists push devices and shows an empty state when none", async () => {
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("还没有绑定任何推送设备");
	});

	it("shows a load-failure message with Retry instead of the empty state when the list fetch fails", async () => {
		// A network failure must not masquerade as "no devices":
		// the section renders the error + a Retry action, never the empty copy.
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockRejectedValueOnce(new Error("network down"));
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("列表加载失败，请检查网络后重试");
		expect(wrapper.text()).toContain("重试");
		expect(wrapper.text()).not.toContain("还没有绑定任何推送设备");

		// Retry re-runs the loader and recovers to the real empty state.
		mockFetchPushSubscriptions.mockResolvedValueOnce({ items: [], total: 0 });
		const retry = wrapper.findAll("button").find((b) => b.text() === "重试");
		expect(retry).toBeDefined();
		await retry?.trigger("click");
		await flushPromises();
		expect(mockFetchPushSubscriptions).toHaveBeenCalledTimes(2);
		expect(wrapper.text()).toContain("还没有绑定任何推送设备");
	});

	it("explains when the device follow-category options fail to load (survey finding)", async () => {
		// A failed public /api/categories load must not look like "no categories":
		// the device follow-category select would silently shrink to just "All new
		// posts" with no explanation — show why + offer a retry.
		isAuthenticated.value = true;
		mockFetchCategories.mockRejectedValueOnce(new Error("network down"));
		mockFetchPushSubscriptions.mockResolvedValue({
			items: [makeDevice({ want_new_posts: true })],
			total: 1,
		});
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("分类加载失败，筛选选项可能缺失。");
		const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
		expect(retry).toBeDefined();

		// Retry recovers: the select options populate.
		mockFetchCategories.mockResolvedValueOnce([{ id: 7, name: "Python" }]);
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).not.toContain("分类加载失败，筛选选项可能缺失。");
		expect(wrapper.findAll("option").some((o) => o.text() === "Python")).toBe(true);
	});

	it("routes an expired reader session back to sign-in instead of per-section load failures", async () => {
		// A stale reader JWT 401s every account loader at once; the page must
		// logout + redirect (matching notifications.vue and the password/delete
		// flows) rather than sit in unrecoverable "Failed to load" states that
		// still look signed-in.
		isAuthenticated.value = true;
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);
		mockFetchPushSubscriptions.mockRejectedValue({
			statusCode: 401,
			response: { status: 401, _data: { detail: "Could not validate credentials" } },
		});
		const wrapper = await mountPage();
		await flushPromises();
		expect(logout).toHaveBeenCalled();
		expect(navigateTo).toHaveBeenCalledWith("/login");
		wrapper.unmount();
	});

	it("renders a bound device with a revoke action", async () => {
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
		const wrapper = await mountPage();
		// endpoint host is surfaced for identification
		expect(wrapper.text()).toContain("fcm.example.com");
	});

	it("revokes a device after confirmation and reloads the list", async () => {
		isAuthenticated.value = true;
		mockFetchPushSubscriptions
			.mockResolvedValueOnce({ items: [makeDevice()], total: 1 })
			.mockResolvedValueOnce({ items: [], total: 0 });
		mockRevokePushSubscription.mockResolvedValue(undefined);
		vi.stubGlobal("confirm", () => true);

		const wrapper = await mountPage();
		// Scope to the push-devices section (its own "移除"/revoke button) —
		// NOT a global positional index, which the avatar "上传头像" button in
		// the profile section would shift.
		const devices = wrapper.findAll("section").find((s) => s.text().includes("推送设备"));
		const revokeBtn = devices?.findAll("button").find((b) => b.text() === "移除");
		await revokeBtn?.trigger("click");
		await flushPromises();

		expect(mockRevokePushSubscription).toHaveBeenCalledWith(1);
		expect(mockFetchPushSubscriptions).toHaveBeenCalledTimes(2); // reloaded
		vi.unstubAllGlobals();
	});

	it("tracks each device's revoke in flight independently and guards duplicates ", async () => {
		// A single `revokingId` slot let device 2's revoke COMPLETE while
		// device 1's was still running and clear the shared marker —
		// re-enabling device 1's (destructive) revoke button mid-flight. The
		// per-row Set keeps device 1's button busy until ITS OWN promise
		// settles, and a duplicate click on the in-flight row is guarded.
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({
			items: [
				makeDevice({ id: 1 }),
				makeDevice({ id: 2, endpoint: "https://fcm.example.com/wpush/v2/efgh" }),
			],
			total: 2,
		});
		vi.stubGlobal("confirm", () => true);
		let resolveDev1!: () => void;
		mockRevokePushSubscription
			.mockImplementationOnce(
				() =>
					new Promise<void>((res) => {
						resolveDev1 = res;
					}),
			)
			.mockResolvedValue(undefined);

		const wrapper = await mountPage();
		// Two rows → two revoke buttons, scoped to the devices section so the
		// avatar remove control (also "移除") stays out of this count.
		const revokeBtns = () => {
			const devices = wrapper.findAll("section").find((s) => s.text().includes("推送设备"));
			return devices ? devices.findAll("button").filter((b) => b.text() === "移除") : [];
		};
		expect(revokeBtns()).toHaveLength(2);

		// Revoke device 1 — stays in flight.
		await revokeBtns()[0].trigger("click");
		await flushPromises();
		expect((revokeBtns()[0].element as HTMLButtonElement).disabled).toBe(true);
		// Duplicate click on the same in-flight row is guarded — no 2nd DELETE.
		await revokeBtns()[0].trigger("click");
		await flushPromises();
		expect(mockRevokePushSubscription).toHaveBeenCalledTimes(1);

		// Device 2's revoke RUNS AND COMPLETES while device 1 is pending.
		await revokeBtns()[1].trigger("click");
		await flushPromises();
		expect(mockRevokePushSubscription).toHaveBeenCalledTimes(2);
		// Device 1's marker was NOT cleared by device 2's completion.
		expect((revokeBtns()[0].element as HTMLButtonElement).disabled).toBe(true);

		// Only when device 1's own promise resolves does its row leave busy.
		resolveDev1();
		await flushPromises();
		expect((revokeBtns()[0].element as HTMLButtonElement).disabled).toBe(false);
		vi.unstubAllGlobals();
	});

	it("guards a second device-prefs toggle while one is in flight ", async () => {
		// The prefs checkbox/select disable on `savingPrefsId !== null`, but a
		// change queued in the same tick passes the disabled attribute — the
		// handler guard is what single-flights the write; without it a second
		// device's toggle fired a second PATCH racing the first.
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({
			items: [
				makeDevice({ id: 1 }),
				makeDevice({ id: 2, endpoint: "https://fcm.example.com/wpush/v2/efgh" }),
			],
			total: 2,
		});
		let resolvePrefs!: (v: unknown) => void;
		mockUpdatePushSubscriptionPrefs.mockImplementation(
			() =>
				new Promise((res) => {
					resolvePrefs = res;
				}),
		);

		const wrapper = await mountPage();
		// Scope to the push-devices section — the profile section above also has
		// privacy opt-in checkboxes, so whole-page checkbox indices are brittle.
		const devices = wrapper.findAll("section").find((s) => s.text().includes("推送设备"));
		const checkboxes = devices?.findAll("input[type='checkbox']") ?? [];
		await checkboxes[0].setValue(true); // device 1 — in flight
		await flushPromises();
		// Device 2's checkbox is now `:disabled="savingPrefsId !== null"` — VTU
		// setValue wouldn't fire a change event on a disabled input in happy-dom,
		// so the handler guard would never be reached and the single-call
		// assertion would pass with or without it (review finding: trivial pass).
		// Dispatch change directly on the disabled element to reach the handler
		// and prove the re-entry guard drops the competing write.
		const second = checkboxes[1].element as HTMLInputElement;
		second.checked = true;
		second.dispatchEvent(new Event("change"));
		await flushPromises();
		expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledTimes(1);

		resolvePrefs({});
		await flushPromises();
		expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledTimes(1);
	});

	it("routes a dead reader session to sign-in when a device revoke 401s (deep-dive)", async () => {
		// Mutation handlers used to swallow every rejection as a section error, so
		// an expired token left the reader on a signed-in-looking page where every
		// action failed permanently. They now share the loaders' stale-session
		// routing.
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
		mockRevokePushSubscription.mockRejectedValue({
			statusCode: 401,
			response: { status: 401, _data: { detail: "Could not validate credentials" } },
		});
		vi.stubGlobal("confirm", () => true);
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);

		const wrapper = await mountPage();
		// Revoke button scoped to the devices section (positional index breaks
		// with the avatar upload button in the profile section above).
		const devices = wrapper.findAll("section").find((s) => s.text().includes("推送设备"));
		const revokeBtn = devices?.findAll("button").find((b) => b.text() === "移除");
		await revokeBtn?.trigger("click");
		await flushPromises();

		expect(logout).toHaveBeenCalled();
		expect(navigateTo).toHaveBeenCalledWith("/login");
		vi.unstubAllGlobals();
	});

	it("defaults a device to no new-post notifications", async () => {
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
		const wrapper = await mountPage();

		const checkbox = wrapper.get("ul input[type='checkbox']") as unknown as {
			element: { checked: boolean };
		};
		expect(checkbox.element.checked).toBe(false);
		expect(wrapper.find("select").exists()).toBe(false);
	});

	it("opts a device into all new posts per the toggle", async () => {
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
		mockUpdatePushSubscriptionPrefs.mockResolvedValue(makeDevice({ want_new_posts: true }));
		const wrapper = await mountPage();

		await wrapper.get("ul input[type='checkbox']").setValue(true);
		await flushPromises();

		expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledWith(1, {
			want_new_posts: true,
			new_post_category_id: null,
		});
	});

	it("scopes a followed device to a chosen category", async () => {
		isAuthenticated.value = true;
		mockFetchCategories.mockResolvedValue([{ id: 7, name: "Python" }]);
		mockFetchPushSubscriptions.mockResolvedValue({
			items: [makeDevice({ want_new_posts: true })],
			total: 1,
		});
		mockUpdatePushSubscriptionPrefs.mockResolvedValue(
			makeDevice({ want_new_posts: true, new_post_category_id: 7 }),
		);
		const wrapper = await mountPage();

		await wrapper.get("select").setValue("7");
		await flushPromises();

		expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledWith(1, {
			want_new_posts: true,
			new_post_category_id: 7,
		});
	});

	it("flips the new-post toggle optimistically, before the server round-trip ", async () => {
		// The checkbox is `:checked`-bound to the device model; a pessimistic
		// write (model mutated only after the response) made the control visually
		// unsnap to its old value for the whole flight. Assert the model moves
		// the instant the change fires, while the PATCH is still unresolved.
		isAuthenticated.value = true;
		mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
		let resolvePrefs!: (v: unknown) => void;
		mockUpdatePushSubscriptionPrefs.mockImplementation(
			() =>
				new Promise((res) => {
					resolvePrefs = res;
				}),
		);
		const wrapper = await mountPage();
		await wrapper.get("ul input[type='checkbox']").setValue(true);
		// No flushPromises: the render after the pending change reflects the
		// optimistic model, not a server reply.
		const checkbox = wrapper.get("ul input[type='checkbox']") as unknown as {
			element: { checked: boolean };
		};
		expect(checkbox.element.checked).toBe(true);
		resolvePrefs(makeDevice({ want_new_posts: true }));
		await flushPromises();
	});

	it("rolls the follow-category select back when the PATCH fails ", async () => {
		// The optimistic mirror must not leave the select pinned to a category
		// the server rejected — revert to the pre-change value.
		isAuthenticated.value = true;
		mockFetchCategories.mockResolvedValue([{ id: 7, name: "Python" }]);
		mockFetchPushSubscriptions.mockResolvedValue({
			items: [makeDevice({ want_new_posts: true, new_post_category_id: 7 })],
			total: 1,
		});
		mockUpdatePushSubscriptionPrefs.mockRejectedValue(new Error("network down"));
		const wrapper = await mountPage();
		await wrapper.get("select").setValue("");
		await flushPromises();
		const select = wrapper.get("select") as unknown as { element: { value: string } };
		expect(select.element.value).toBe("7");
		expect(wrapper.text()).toContain("保存失败，请稍后再试");
	});

	it("saves the display name and refreshes the profile", async () => {
		isAuthenticated.value = true;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "NewName",
		});
		const wrapper = await mountPage();

		const input = wrapper.get("input[type='text']");
		await input.setValue("NewName");
		// Profile + password + delete sections are real <form>s (submit-on-Enter);
		// submit the first form instead of clicking the now-type=submit button.
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		// The bio textarea ships with the same save (empty -> empty string).
		expect(mockUpdateMyProfile).toHaveBeenCalledWith({
			display_name: "NewName",
			bio: "",
			public_likes: false,
			public_bookmarks: false,
		});
		expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ display_name: "NewName" }));
		expect(wrapper.text()).toContain("已保存");
	});

	it("saves the profile bio with the display name and shows it in the textarea", async () => {
		isAuthenticated.value = true;
		reader.value = {
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: "I like charts.",
			avatar_url: null,
			created_at: "2024-01-01T00:00:00Z",
		} as ReaderProfile;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: "I like charts and lists.",
		} as ReaderProfile);
		const wrapper = await mountPage();

		// The loaded bio pre-fills the textarea.
		const textarea = wrapper.get("textarea");
		expect((textarea.element as HTMLTextAreaElement).value).toBe("I like charts.");

		await textarea.setValue("I like charts and lists.");
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		expect(mockUpdateMyProfile).toHaveBeenCalledWith({
			display_name: "Existing",
			bio: "I like charts and lists.",
			public_likes: false,
			public_bookmarks: false,
		});
		expect(setProfile).toHaveBeenCalledWith(
			expect.objectContaining({ bio: "I like charts and lists." }),
		);
	});

	it("opts the reader into the public liked-posts tab ", async () => {
		isAuthenticated.value = true;
		reader.value = {
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: null,
			avatar_url: null,
			public_likes: false,
			public_bookmarks: false,
			created_at: "2024-01-01T00:00:00Z",
		} as ReaderProfile;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: null,
			public_likes: true,
			public_bookmarks: false,
		} as ReaderProfile);
		const wrapper = await mountPage();

		// Both privacy opt-ins ship with the profile save; the likes checkbox
		// comes first in the profile section.
		const checkbox = wrapper.findAll('input[type="checkbox"]')[0];
		expect((checkbox.element as HTMLInputElement).checked).toBe(false);
		await checkbox.setValue(true);
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		expect(mockUpdateMyProfile).toHaveBeenCalledWith({
			display_name: "Existing",
			bio: "",
			public_likes: true,
			public_bookmarks: false,
		});
		expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ public_likes: true }));
	});

	it("shows the public reading-list link only after the saved-posts tab is public", async () => {
		isAuthenticated.value = true;
		reader.value = {
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: null,
			avatar_url: null,
			public_likes: false,
			public_bookmarks: true,
			created_at: "2024-01-01T00:00:00Z",
		} as ReaderProfile;
		const wrapper = await mountPage();
		const linkRow = wrapper.find('[data-testid="public-reading-list-link"]');
		expect(linkRow.exists()).toBe(true);
		expect(linkRow.find("a").attributes("data-to")).toContain("/readers/1?view=saved");
		expect(linkRow.text()).toContain("查看公开阅读列表");
	});

	it("opts the reader into the public saved-posts tab ", async () => {
		isAuthenticated.value = true;
		reader.value = {
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: null,
			avatar_url: null,
			public_likes: false,
			public_bookmarks: false,
			created_at: "2024-01-01T00:00:00Z",
		} as ReaderProfile;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "Existing",
			bio: null,
			public_likes: false,
			public_bookmarks: true,
		} as ReaderProfile);
		const wrapper = await mountPage();

		// The saved-posts opt-in is the second profile checkbox (off by default).
		const checkbox = wrapper.findAll('input[type="checkbox"]')[1];
		expect((checkbox.element as HTMLInputElement).checked).toBe(false);
		await checkbox.setValue(true);
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		expect(mockUpdateMyProfile).toHaveBeenCalledWith({
			display_name: "Existing",
			bio: "",
			public_likes: false,
			public_bookmarks: true,
		});
		expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ public_bookmarks: true }));
	});

	it("clearing the display name does not disable Save ", async () => {
		isAuthenticated.value = true;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "X",
		});
		const wrapper = await mountPage();

		const input = wrapper.get("input[type='text']");
		await input.setValue("");
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		expect(mockUpdateMyProfile).not.toHaveBeenCalled();
		expect(wrapper.get("button").attributes("disabled")).toBeUndefined();

		// Still functional afterwards — a valid name saves fine.
		await input.setValue("NewName");
		await wrapper.get("form").trigger("submit");
		await flushPromises();
		expect(mockUpdateMyProfile).toHaveBeenCalledWith({
			display_name: "NewName",
			bio: "",
			public_likes: false,
			public_bookmarks: false,
		});
	});

	it("explains an empty-name submit instead of silently doing nothing ", async () => {
		// Save stays enabled on an empty field, so a click or Enter
		// with nothing typed used to be a silent no-op with zero feedback. The
		// form must surface the reason inline and recover once the reader types.
		isAuthenticated.value = true;
		mockUpdateMyProfile.mockResolvedValue({
			id: 1,
			email: "r@example.com",
			display_name: "X",
		});
		const wrapper = await mountPage();

		const input = wrapper.get("input[type='text']");
		await input.setValue("");
		await wrapper.get("form").trigger("submit");
		await flushPromises();

		// No API call, and the required-name message appears (not a silent no-op).
		expect(mockUpdateMyProfile).not.toHaveBeenCalled();
		const alert = wrapper.find('[role="alert"]');
		expect(alert.text()).toBe("显示名称不能为空");

		// Typing a name clears the inline error so a subsequent save is clean.
		await input.setValue("NewName");
		await flushPromises();
		expect(wrapper.find('[role="alert"]').exists()).toBe(false);
	});

	describe("avatar ", () => {
		it("renders the reader's avatar and a Remove action when one is set", async () => {
			isAuthenticated.value = true;
			reader.value = {
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: "/static/avatars/abc.png",
				created_at: "2024-01-01T00:00:00Z",
			};
			const wrapper = await mountPage();
			const img = wrapper.get("img");
			expect(img.attributes("src")).toBe("/static/avatars/abc.png");
			expect(wrapper.text()).toContain("上传头像");
			expect(wrapper.text()).toContain("移除");
		});

		it("renders the initial-letter placeholder when no avatar is set", async () => {
			isAuthenticated.value = true;
			reader.value = {
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: null,
				created_at: "2024-01-01T00:00:00Z",
			};
			const wrapper = await mountPage();
			expect(wrapper.find("img").exists()).toBe(false);
			expect(wrapper.text()).toContain("A"); // first letter of display name
		});

		it("uploads a picked file and refreshes the profile", async () => {
			isAuthenticated.value = true;
			reader.value = {
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: null,
				created_at: "2024-01-01T00:00:00Z",
			};
			mockUploadReaderAvatar.mockResolvedValue({
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: "/static/avatars/xyz.png",
				created_at: "2024-01-01T00:00:00Z",
			});
			vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:avatar") });
			const wrapper = await mountPage();

			const input = wrapper.get("input[type='file']");
			const file = new File([""], "avatar.png", { type: "image/png" });
			Object.defineProperty(input.element, "files", { value: [file], configurable: true });
			await input.trigger("change");
			await flushPromises();

			expect(mockUploadReaderAvatar).toHaveBeenCalledWith(file);
			expect(setProfile).toHaveBeenCalledWith(
				expect.objectContaining({ avatar_url: "/static/avatars/xyz.png" }),
			);
			expect(wrapper.text()).toContain("头像已保存");
			vi.unstubAllGlobals();
		});

		it("removes the avatar and clears the image", async () => {
			isAuthenticated.value = true;
			reader.value = {
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: "/static/avatars/abc.png",
				created_at: "2024-01-01T00:00:00Z",
			};
			mockRemoveReaderAvatar.mockResolvedValue({
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: null,
				created_at: "2024-01-01T00:00:00Z",
			});
			const wrapper = await mountPage();

			// Removing the avatar is irreversible — the action now confirms
			// first, so the test accepts it like the sibling
			// revoke/delete confirm flows.
			const confirmSpy = vi.fn(() => true);
			vi.stubGlobal("confirm", confirmSpy);

			const remove = wrapper.findAll("button").find((b) => b.text() === "移除");
			expect(remove).toBeDefined();
			await remove?.trigger("click");
			await flushPromises();

			expect(confirmSpy).toHaveBeenCalled();
			expect(mockRemoveReaderAvatar).toHaveBeenCalled();
			expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ avatar_url: null }));
			expect(wrapper.find("img").exists()).toBe(false);
		});

		it("rejects a non-image file client-side without an API call", async () => {
			isAuthenticated.value = true;
			reader.value = {
				id: 1,
				email: "r@example.com",
				display_name: "Avatar User",
				avatar_url: null,
				created_at: "2024-01-01T00:00:00Z",
			};
			const wrapper = await mountPage();

			const input = wrapper.get("input[type='file']");
			const file = new File(["x"], "note.txt", { type: "text/plain" });
			Object.defineProperty(input.element, "files", { value: [file], configurable: true });
			await input.trigger("change");
			await flushPromises();

			expect(mockUploadReaderAvatar).not.toHaveBeenCalled();
			expect(wrapper.find('[role="alert"]').text()).toContain("头像更新失败");
		});
	});

	it("rejects a short new password without calling the API", async () => {
		isAuthenticated.value = true;
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("currentpass");
		await inputs[1].setValue("short");
		await inputs[2].setValue("short");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(mockChangeMyPassword).not.toHaveBeenCalled();
		expect(wrapper.text()).toContain("新密码至少 8 位");
	});

	it("rejects a password mismatch without calling the API", async () => {
		isAuthenticated.value = true;
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("currentpass");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass000");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(mockChangeMyPassword).not.toHaveBeenCalled();
		expect(wrapper.text()).toContain("两次输入的新密码不一致");
	});

	it("changes the password and persists the fresh session token", async () => {
		isAuthenticated.value = true;
		mockChangeMyPassword.mockResolvedValue({
			access_token: "fresh.jwt",
			token_type: "bearer",
			reader: { id: 1, email: "r@example.com", display_name: "R" },
		});
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("currentpass123");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass456");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(mockChangeMyPassword).toHaveBeenCalledWith({
			current_password: "currentpass123",
			new_password: "newpass456",
		});
		expect(updateToken).toHaveBeenCalledWith(
			expect.objectContaining({ access_token: "fresh.jwt" }),
		);
		expect(wrapper.text()).toContain("密码已修改");
	});

	it("ignores a second password submit while the first is in flight (deep-dive)", async () => {
		// `busy` disables the submit BUTTON, but Enter in any of the three
		// password inputs fires the form submit regardless; without a re-entry
		// guard the second submit would 401 (post-rotation token) and the stale-
		// session branch would sign the reader out right after a success.
		isAuthenticated.value = true;
		let resolveChange!: (v: unknown) => void;
		mockChangeMyPassword.mockImplementation(
			() =>
				new Promise((resolve) => {
					resolveChange = resolve;
				}),
		);
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("currentpass123");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass456");
		const form = section.find("form");
		await form.trigger("submit");
		await form.trigger("submit"); // rapid second submit before the first resolves
		await form.trigger("submit");
		expect(mockChangeMyPassword).toHaveBeenCalledTimes(1);

		resolveChange({
			access_token: "fresh.jwt",
			token_type: "bearer",
			reader: { id: 1, email: "x@x.com", display_name: "R" },
		});
		await flushPromises();
		expect(updateToken).toHaveBeenCalledTimes(1);
		expect(logout).not.toHaveBeenCalled();
	});

	it("retries password change with a passkey step-up token when the account requires it", async () => {
		isAuthenticated.value = true;
		mockChangeMyPassword
			.mockRejectedValueOnce({
				statusCode: 401,
				response: { status: 401, _data: { detail: "Passkey verification required" } },
			})
			.mockResolvedValueOnce({
				access_token: "fresh.jwt",
				token_type: "bearer",
				reader: { id: 1, email: "r@example.com", display_name: "R" },
			});
		mockStepUpReaderPasskey.mockResolvedValue("step-up-token");
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("currentpass123");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass456");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(mockStepUpReaderPasskey).toHaveBeenCalledTimes(1);
		expect(mockChangeMyPassword).toHaveBeenNthCalledWith(1, {
			current_password: "currentpass123",
			new_password: "newpass456",
		});
		expect(mockChangeMyPassword).toHaveBeenNthCalledWith(2, {
			current_password: "currentpass123",
			new_password: "newpass456",
			step_up_token: "step-up-token",
		});
		expect(updateToken).toHaveBeenCalledWith(
			expect.objectContaining({ access_token: "fresh.jwt" }),
		);
		expect(wrapper.text()).toContain("密码已修改");
	});

	it("shows a wrong-current-password error surfaced from the API", async () => {
		isAuthenticated.value = true;
		mockChangeMyPassword.mockRejectedValue({ status: 401 });
		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("nope");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass456");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(wrapper.text()).toContain("当前密码不正确");
	});

	it("returns a stale session to sign-in instead of reporting a wrong password", async () => {
		// The same 401 status covers BOTH a dead token (auth dependency, detail
		// "Could not validate credentials") and an incorrect current password —
		// the page must tell them apart or a reader with an expired session is
		// told their password is simply wrong.
		isAuthenticated.value = true;
		mockChangeMyPassword.mockRejectedValue({
			statusCode: 401,
			response: { status: 401, _data: { detail: "Could not validate credentials" } },
		});
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);

		const wrapper = await mountPage();
		const section = sectionByText(wrapper, "修改密码");
		const inputs = section.findAll("input[type='password']");
		await inputs[0].setValue("whatever123");
		await inputs[1].setValue("newpass456");
		await inputs[2].setValue("newpass456");
		await section.find("form").trigger("submit");
		await flushPromises();

		expect(logout).toHaveBeenCalled();
		expect(navigateTo).toHaveBeenCalledWith("/login");
		expect(wrapper.text()).not.toContain("当前密码不正确");
		vi.unstubAllGlobals();
	});

	describe("email change ", () => {
		function emailSection(wrapper: VueWrapper) {
			return sectionByText(wrapper, "修改登录邮箱");
		}

		it("sends a verification link to the new address and reports success", async () => {
			isAuthenticated.value = true;
			mockRequestEmailChange.mockResolvedValue({ message: "A verification link is on its way" });
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			const em = section.findAll("input[type='email']");
			await em[1].setValue("new@example.com"); // [0] is the readonly current email
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(mockRequestEmailChange).toHaveBeenCalledWith({
				new_email: "new@example.com",
				current_password: "readerpass123",
			});
			expect(wrapper.text()).toContain("验证链接已发送");
		});

		it("does not call the API until a new address and current password are given", async () => {
			isAuthenticated.value = true;
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("new@example.com");
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(mockRequestEmailChange).not.toHaveBeenCalled();
		});

		it("shows a wrong-current-password error on a 401 from the request", async () => {
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue({
				status: 401,
				response: { status: 401, _data: { detail: "Incorrect current password" } },
			});
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("new@example.com");
			await section.findAll("input[type='password']")[0].setValue("nope");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.text()).toContain("当前密码不正确");
			expect(wrapper.text()).not.toContain("验证链接已发送");
		});

		it("returns a stale session to sign-in instead of a wrong-password error", async () => {
			// Same dual-401 as the password change: a dead token has detail
			// "Could not validate credentials" — isStaleSession must send the
			// reader to /login, not claim the current password was wrong.
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue({
				statusCode: 401,
				response: { status: 401, _data: { detail: "Could not validate credentials" } },
			});
			const navigateTo = vi.fn();
			vi.stubGlobal("navigateTo", navigateTo);
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("new@example.com");
			await section.findAll("input[type='password']")[0].setValue("whatever123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(logout).toHaveBeenCalled();
			expect(navigateTo).toHaveBeenCalledWith("/login");
			expect(wrapper.text()).not.toContain("当前密码不正确");
			vi.unstubAllGlobals();
		});

		it("explains an address already used by another account (409)", async () => {
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue({ status: 409 });
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("taken@example.com");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.text()).toContain("该邮箱已被其他账号使用");
		});

		it("shows a generic failure when the request fails with a non-auth error", async () => {
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue(new Error("network down"));
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("new@example.com");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.text()).toContain("发送失败，请稍后再试");
		});

		it("explains when the typed address is the current one (backend 400)", async () => {
			// The backend answers 400 ("new email must differ from the current")
			// when the reader typed their own address — that must not be billed as
			// SMTP/infrastructure trouble.
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue({ status: 400 });
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			await section.findAll("input[type='email']")[1].setValue("r@example.com");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.text()).toContain("这就是你的当前邮箱");
			expect(wrapper.text()).not.toContain("发送失败");
		});

		it("clears a surfaced error as soon as the reader edits the fields", async () => {
			isAuthenticated.value = true;
			mockRequestEmailChange.mockRejectedValue({ status: 409 });
			const wrapper = await mountPage();
			const section = emailSection(wrapper);
			const newEmail = section.findAll("input[type='email']")[1];
			await newEmail.setValue("taken@example.com");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(wrapper.text()).toContain("该邮箱已被其他账号使用");

			// A stale error must not nag over a now-fixed input (mirrors the
			// display-name nameError watch review).
			await newEmail.setValue("free@example.com");
			await flushPromises();
			expect(wrapper.text()).not.toContain("该邮箱已被其他账号使用");
		});
	});

	describe("delete account ", () => {
		it("deletes the account after confirming the password", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockDeleteReaderAccount.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);
			const navigateTo = vi.fn();
			vi.stubGlobal("navigateTo", navigateTo);

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			expect(section).toBeDefined();
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(mockDeleteReaderAccount).toHaveBeenCalledWith("readerpass123");
			expect(logout).toHaveBeenCalled();
			expect(navigateTo).toHaveBeenCalledWith("/");
			vi.unstubAllGlobals();
		});

		it("retries account deletion with a passkey step-up token", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockDeleteReaderAccount
				.mockRejectedValueOnce({
					statusCode: 401,
					response: { status: 401, _data: { detail: "Passkey verification required" } },
				})
				.mockResolvedValueOnce(undefined);
			mockStepUpReaderPasskey.mockResolvedValue("reader-step-up-token");
			vi.stubGlobal("confirm", () => true);
			const navigateTo = vi.fn();
			vi.stubGlobal("navigateTo", navigateTo);

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(mockStepUpReaderPasskey).toHaveBeenCalledTimes(1);
			expect(mockDeleteReaderAccount).toHaveBeenNthCalledWith(
				2,
				"readerpass123",
				undefined,
				"reader-step-up-token",
			);
			expect(logout).toHaveBeenCalled();
			expect(navigateTo).toHaveBeenCalledWith("/");
			vi.unstubAllGlobals();
		});

		it("shows a wrong-password error when deletion is rejected 401", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockDeleteReaderAccount.mockRejectedValue({
				statusCode: 401,
				response: { status: 401, _data: { detail: "Incorrect current password" } },
			});
			vi.stubGlobal("confirm", () => true);
			vi.stubGlobal("navigateTo", vi.fn());

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("nope");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(wrapper.text()).toContain("密码错误");
			vi.unstubAllGlobals();
		});

		it("returns a stale session to sign-in instead of a wrong-password error on delete", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockDeleteReaderAccount.mockRejectedValue({
				statusCode: 401,
				response: { status: 401, _data: { detail: "Could not validate credentials" } },
			});
			vi.stubGlobal("confirm", () => true);
			const navigateTo = vi.fn();
			vi.stubGlobal("navigateTo", navigateTo);

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("whatever123");
			await section.find("form").trigger("submit");
			await flushPromises();

			expect(logout).toHaveBeenCalled();
			expect(navigateTo).toHaveBeenCalledWith("/login");
			expect(wrapper.text()).not.toContain("密码错误");
			vi.unstubAllGlobals();
		});
	});

	describe("data export ", () => {
		beforeEach(() => {
			// A fake download anchor's click() must not trigger a real page
			// navigation: happy-dom's frame navigator can't build a URL from a
			// blob: href and logs a noisy "URL is not a constructor" on every
			// export test (test-hygiene fix — the production flow is
			// correct, this silences the environment's navigation attempt).
			vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
		});
		afterEach(() => {
			vi.restoreAllMocks();
			vi.unstubAllGlobals();
		});

		it("downloads the data bundle after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderDataExport.mockResolvedValue({
				account: { email: "x@x.com" },
				bookmarks: [],
				comments: [],
				history: [],
			});
			const createObjectURL = vi.fn(() => "blob:test");
			vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL: vi.fn() });
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			const btn = wrapper.findAll("button").find((b) => b.text().includes("下载我的数据"));
			await btn?.trigger("click");
			await flushPromises();

			expect(mockFetchReaderDataExport).toHaveBeenCalled();
			expect(createObjectURL).toHaveBeenCalled();
			expect(wrapper.text()).toContain("数据已导出");
			vi.unstubAllGlobals();
		});

		it("does not download when cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			vi.stubGlobal("confirm", () => false);

			const wrapper = await mountPage();
			const btn = wrapper.findAll("button").find((b) => b.text().includes("下载我的数据"));
			await btn?.trigger("click");

			expect(mockFetchReaderDataExport).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows a failure message on export error", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderDataExport.mockRejectedValue(new Error("boom"));
			vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(), revokeObjectURL: vi.fn() });
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			const btn = wrapper.findAll("button").find((b) => b.text().includes("下载我的数据"));
			await btn?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("导出失败");
			vi.unstubAllGlobals();
		});
	});

	describe("followed series ", () => {
		function mockFollows(items: Array<{ id: number; title: string; slug: string }> = []) {
			mockFetchReaderSeriesFollows.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when following no series", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFollows([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有关注任何系列");
		});

		it("lists followed series and unfollows after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows
				.mockResolvedValueOnce({
					items: [{ id: 5, title: "Tutorial", slug: "tutorial", notify: true }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderSeries.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("Tutorial");

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			expect(section).toBeDefined();
			if (!section) throw new Error("series section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			expect(unfollowBtn).toBeDefined();
			if (!unfollowBtn) throw new Error("unfollow button not found");
			await unfollowBtn.trigger("click");
			await flushPromises();

			expect(mockUnfollowReaderSeries).toHaveBeenCalledWith(5);
			expect(mockFetchReaderSeriesFollows).toHaveBeenCalledTimes(2); // initial + reload
			expect(wrapper.text()).toContain("还没有关注任何系列");
			vi.unstubAllGlobals();
		});

		it("tracks each series unfollow in flight independently ", async () => {
			// Same single-slot race as the device revoke: row 2's unfollow
			// completing must not clear row 1's in-flight marker / re-enable its
			// button. Per-row Set fixes it; the old `seriesUnfollowId !== null`
			// shared disable still let row 2's completion re-enable row 1.
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [
					{ id: 5, title: "Tutorial", slug: "tutorial", notify: true },
					{ id: 6, title: "Other", slug: "other", notify: false },
				],
				total: 2,
			});
			vi.stubGlobal("confirm", () => true);
			let resolveS1!: () => void;
			mockUnfollowReaderSeries
				.mockImplementationOnce(
					() =>
						new Promise<void>((res) => {
							resolveS1 = res;
						}),
				)
				.mockResolvedValue(undefined);

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			const unfollowBtns = () => section.findAll("button").filter((b) => b.text() === "取消关注");
			expect(unfollowBtns()).toHaveLength(2);

			await unfollowBtns()[0].trigger("click"); // series 5 — in flight
			await flushPromises();
			expect((unfollowBtns()[0].element as HTMLButtonElement).disabled).toBe(true);
			await unfollowBtns()[0].trigger("click"); // duplicate — guarded
			await flushPromises();
			expect(mockUnfollowReaderSeries).toHaveBeenCalledTimes(1);

			await unfollowBtns()[1].trigger("click"); // series 6 completes
			await flushPromises();
			expect(mockUnfollowReaderSeries).toHaveBeenCalledTimes(2);
			// Row 1 stayed busy across row 2's completion.
			expect((unfollowBtns()[0].element as HTMLButtonElement).disabled).toBe(true);

			resolveS1();
			await flushPromises();
			expect((unfollowBtns()[0].element as HTMLButtonElement).disabled).toBe(false);
			vi.unstubAllGlobals();
		});

		it("toggles new-part notifications for a followed series ", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [{ id: 5, title: "Tutorial", slug: "tutorial", notify: true }],
				total: 1,
			});
			mockSetSeriesFollowNotify.mockResolvedValue({
				series_id: 5,
				series_slug: "tutorial",
				following: true,
				notify: false,
			});

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			expect(section.text()).toContain("通知已开");

			const notifyBtn = section.findAll("button").find((b) => b.text() === "通知已开");
			expect(notifyBtn).toBeDefined();
			if (!notifyBtn) throw new Error("notify toggle not found");
			await notifyBtn.trigger("click");
			await flushPromises();

			expect(mockSetSeriesFollowNotify).toHaveBeenCalledWith(5, false);
			expect(mockUnfollowReaderSeries).not.toHaveBeenCalled();
			expect(section.text()).toContain("通知已关");
		});

		it("exposes the notify toggle state via aria-pressed (deep-dive)", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [
					{ id: 5, title: "Tutorial", slug: "tutorial", notify: true },
					{ id: 6, title: "Other", slug: "other", notify: false },
				],
				total: 2,
			});

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			const notifyBtns = section
				.findAll("button")
				.filter((b) => ["通知已开", "通知已关"].includes(b.text()));
			expect(notifyBtns.length).toBe(2);
			expect(notifyBtns[0].attributes("aria-pressed")).toBe("true");
			expect(notifyBtns[1].attributes("aria-pressed")).toBe("false");
		});

		it("disables every notify toggle in the section while any one is in flight (deep-dive)", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [
					{ id: 5, title: "Tutorial", slug: "tutorial", notify: true },
					{ id: 6, title: "Other", slug: "other", notify: false },
				],
				total: 2,
			});
			mockSetSeriesFollowNotify.mockImplementation(() => new Promise(() => {})); // hangs

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			const notifyBtns = () =>
				section.findAll("button").filter((b) => ["通知已开", "通知已关"].includes(b.text()));
			await notifyBtns()[0].trigger("click");
			await flushPromises();
			// Both toggles (not just the in-flight one) are disabled while the
			// single-flight request runs — no clickable-but-silent rows.
			expect(notifyBtns()[0].attributes("disabled")).toBeDefined();
			expect(notifyBtns()[1].attributes("disabled")).toBeDefined();
		});
	});

	describe("followed writers ", () => {
		function mockWriters(
			items: Array<{ author_id: number; display_name: string; notify: boolean }> = [],
		) {
			mockFetchReaderAuthorFollows.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when following no writers", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockWriters([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有关注任何作者");
		});

		it("lists followed writers and unfollows after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderAuthorFollows
				.mockResolvedValueOnce({
					items: [{ author_id: 7, display_name: "Pen Author", notify: true }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderAuthor.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("Pen Author");

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的作者"));
			expect(section).toBeDefined();
			if (!section) throw new Error("writers section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			expect(unfollowBtn).toBeDefined();
			if (!unfollowBtn) throw new Error("unfollow button not found");
			await unfollowBtn.trigger("click");
			await flushPromises();

			expect(mockUnfollowReaderAuthor).toHaveBeenCalledWith(7);
			expect(mockFetchReaderAuthorFollows).toHaveBeenCalledTimes(2); // initial + reload
			expect(wrapper.text()).toContain("还没有关注任何作者");
			vi.unstubAllGlobals();
		});

		it("toggles new-post notifications for a followed writer", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderAuthorFollows.mockResolvedValue({
				items: [{ author_id: 7, display_name: "Pen Author", notify: true }],
				total: 1,
			});
			mockSetAuthorFollowNotify.mockResolvedValue({ notify: false });
			const wrapper = await mountPage();

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的作者"));
			if (!section) throw new Error("writers section not found");
			// Bell toggle for the single writer row.
			const bell = section.findAll("button").find((b) => b.text()?.includes("通知"));
			expect(bell).toBeDefined();
			if (!bell) throw new Error("notify button not found");

			await bell.trigger("click");
			await flushPromises();
			expect(mockSetAuthorFollowNotify).toHaveBeenCalledWith(7, false);
		});
	});

	describe("followed readers ", () => {
		function mockReaders(
			items: Array<{
				reader_id: number;
				display_name: string | null;
				avatar_url: string | null;
				notify: boolean;
			}> = [],
		) {
			mockFetchReaderFollows.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when following no readers", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockReaders([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有关注任何读者");
		});

		it("lists followed readers and unfollows after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderFollows
				.mockResolvedValueOnce({
					items: [{ reader_id: 12, display_name: "Riki", avatar_url: null, notify: true }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReader.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("Riki");

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的读者"));
			expect(section).toBeDefined();
			if (!section) throw new Error("readers section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			expect(unfollowBtn).toBeDefined();
			if (!unfollowBtn) throw new Error("reader unfollow button not found");
			await unfollowBtn.trigger("click");
			await flushPromises();

			expect(mockUnfollowReader).toHaveBeenCalledWith(12);
			expect(mockFetchReaderFollows).toHaveBeenCalledTimes(2); // initial + reload
			expect(wrapper.text()).toContain("还没有关注任何读者");
			vi.unstubAllGlobals();
		});

		it("skips the unfollow when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockReaders([{ reader_id: 12, display_name: "Riki", avatar_url: null, notify: true }]);
			vi.stubGlobal("confirm", () => false);

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的读者"));
			if (!section) throw new Error("readers section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();

			expect(mockUnfollowReader).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});
	});

	describe("blocked readers ", () => {
		function mockBlocks(
			items: Array<{
				reader_id: number;
				display_name: string | null;
				avatar_url: string | null;
				blocked_at: string | null;
			}> = [],
		) {
			mockFetchReaderBlocks.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when no one is blocked", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockBlocks([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有屏蔽任何人");
		});

		it("lists blocked readers and unblocks in one click", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderBlocks
				.mockResolvedValueOnce({
					items: [{ reader_id: 12, display_name: "Riki", avatar_url: null, blocked_at: "x" }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnblockReader.mockResolvedValue(null);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("Riki");

			const section = wrapper.findAll("section").find((s) => s.text().includes("已屏蔽的读者"));
			expect(section).toBeDefined();
			if (!section) throw new Error("blocked-readers section not found");
			const unblockBtn = section.findAll("button").find((b) => b.text() === "取消屏蔽");
			expect(unblockBtn).toBeDefined();
			if (!unblockBtn) throw new Error("unblock button not found");

			// Unblock needs no confirmation (unlike blocking) — restoring is
			// always safe and it is the recovery path.
			await unblockBtn.trigger("click");
			await flushPromises();

			expect(mockUnblockReader).toHaveBeenCalledWith(12);
			expect(mockFetchReaderBlocks).toHaveBeenCalledTimes(2); // initial + reload
			expect(wrapper.text()).toContain("还没有屏蔽任何人");
		});

		it("surfaces an unblock failure instead of silently dropping the row", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockBlocks([{ reader_id: 12, display_name: "Riki", avatar_url: null, blocked_at: "x" }]);
			mockUnblockReader.mockRejectedValue(new Error("down"));

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("已屏蔽的读者"));
			if (!section) throw new Error("blocked-readers section not found");
			const unblockBtn = section.findAll("button").find((b) => b.text() === "取消屏蔽");
			await unblockBtn?.trigger("click");
			await flushPromises();

			expect(wrapper.text()).toContain("操作失败，请稍后再试");
		});
	});

	describe("followed categories ", () => {
		function mockCatFollows(items: Array<{ id: number; name: string; notify: boolean }> = []) {
			mockFetchReaderCategoryFollows.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when following no categories", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockCatFollows([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有关注任何分类");
		});

		it("lists categories and unfollows after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows
				.mockResolvedValueOnce({
					items: [{ id: 4, name: "AI", notify: true }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderCategory.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("AI");

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			expect(section).toBeDefined();
			if (!section) throw new Error("categories section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			expect(unfollowBtn).toBeDefined();
			if (!unfollowBtn) throw new Error("category unfollow button not found");
			await unfollowBtn.trigger("click");
			await flushPromises();

			expect(mockUnfollowReaderCategory).toHaveBeenCalledWith(4);
			expect(mockFetchReaderCategoryFollows).toHaveBeenCalledTimes(2);
			expect(wrapper.text()).toContain("还没有关注任何分类");
			vi.unstubAllGlobals();
		});

		it("deep-links a followed category to the category-filtered home feed", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows.mockResolvedValue({
				items: [{ id: 4, name: "AI", notify: true }],
				total: 1,
			});

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			expect(section).toBeDefined();
			if (!section) throw new Error("categories section not found");

			// The followed-category name links to the homepage's category filter
			// (which honors /?category_id=X) — not a query-only
			// location that would resolve to the account page itself.
			const link = section?.find("a");
			const to = link?.attributes("data-to") ?? link?.props("to");
			expect(JSON.parse(String(to))).toEqual({
				path: "/",
				query: { category_id: "4" },
			});
		});

		it("toggles notifications for a followed category ", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows.mockResolvedValue({
				items: [{ id: 4, name: "AI", notify: true }],
				total: 1,
			});
			mockSetCategoryFollowNotify.mockResolvedValue({
				category_id: 4,
				category_name: "AI",
				following: true,
				notify: false,
			});

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			if (!section) throw new Error("categories section not found");
			expect(section.text()).toContain("通知已开");

			const notifyBtn = section.findAll("button").find((b) => b.text() === "通知已开");
			expect(notifyBtn).toBeDefined();
			if (!notifyBtn) throw new Error("category notify toggle not found");
			await notifyBtn.trigger("click");
			await flushPromises();

			expect(mockSetCategoryFollowNotify).toHaveBeenCalledWith(4, false);
			expect(mockUnfollowReaderCategory).not.toHaveBeenCalled();
			expect(section.text()).toContain("通知已关");
		});
	});

	describe("followed tags ", () => {
		function mockTagFollows(items: Array<{ id: number; name: string; notify: boolean }> = []) {
			mockFetchReaderTagFollows.mockResolvedValue({ items, total: items.length });
		}

		it("shows an empty state when following no tags", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockTagFollows([]);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有关注任何标签");
		});

		it("lists followed tags, #-prefixed and unfollows after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderTagFollows
				.mockResolvedValueOnce({
					items: [{ id: 3, name: "Rust", notify: true }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderTag.mockResolvedValue(null);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("#Rust");

			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的标签"));
			expect(section).toBeDefined();
			if (!section) throw new Error("tags section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			expect(unfollowBtn).toBeDefined();
			if (!unfollowBtn) throw new Error("tag unfollow button not found");
			await unfollowBtn.trigger("click");
			await flushPromises();

			expect(mockUnfollowReaderTag).toHaveBeenCalledWith(3);
			expect(mockFetchReaderTagFollows).toHaveBeenCalledTimes(2); // initial + reload
			expect(wrapper.text()).toContain("还没有关注任何标签");
			vi.unstubAllGlobals();
		});

		it("toggles notifications for a followed tag ", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderTagFollows.mockResolvedValue({
				items: [{ id: 3, name: "Rust", notify: true }],
				total: 1,
			});
			mockSetTagFollowNotify.mockResolvedValue({
				tag_id: 3,
				tag_name: "Rust",
				following: true,
				notify: false,
			});

			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的标签"));
			if (!section) throw new Error("tags section not found");
			expect(section.text()).toContain("通知已开");

			const notifyBtn = section.findAll("button").find((b) => b.text() === "通知已开");
			expect(notifyBtn).toBeDefined();
			if (!notifyBtn) throw new Error("tag notify toggle not found");
			await notifyBtn.trigger("click");
			await flushPromises();

			expect(mockSetTagFollowNotify).toHaveBeenCalledWith(3, false);
			expect(mockUnfollowReaderTag).not.toHaveBeenCalled();
			expect(section.text()).toContain("通知已关");
		});
	});

	describe("profile + password failure surfaces", () => {
		it("shows a save-failure message when the profile update fails", async () => {
			isAuthenticated.value = true;
			// An HTTP failure with no readable envelope renders the localized
			// fallback — never ofetch's technical string.
			mockUpdateMyProfile.mockRejectedValue({ status: 500 });
			const wrapper = await mountPage();
			const input = wrapper.get("input[type='text']");
			await input.setValue("NewName");
			await wrapper.get("form").trigger("submit");
			await flushPromises();
			expect(wrapper.text()).toContain("保存失败，请稍后再试");
		});

		it("surfaces the backend's specific reason when the profile save is rejected ", async () => {
			// The shared apiErrorMessage prefers the backend envelope message —
			// e.g. a 429 rate-limit explains WHEN to retry instead of a blind
			// "saved failed" that deepens the lockout.
			isAuthenticated.value = true;
			mockUpdateMyProfile.mockRejectedValue({
				status: 429,
				data: { error: { message: "Too many attempts, try again in 60s" } },
			});
			const wrapper = await mountPage();
			const input = wrapper.get("input[type='text']");
			await input.setValue("NewName");
			await wrapper.get("form").trigger("submit");
			await flushPromises();
			expect(wrapper.text()).toContain("Too many attempts, try again in 60s");
		});

		it("empties the input when the profile response omits a display name", async () => {
			isAuthenticated.value = true;
			mockUpdateMyProfile.mockResolvedValue({
				id: 1,
				email: "r@example.com",
				display_name: "" as string,
			});
			const wrapper = await mountPage();
			const input = wrapper.get("input[type='text']");
			await input.setValue("NewName");
			await wrapper.get("form").trigger("submit");
			await flushPromises();
			// `updated.display_name ?? ""` back-patches the input to the response.
			expect((input.element as HTMLInputElement).value).toBe("");
			expect(wrapper.text()).toContain("已保存");
		});

		it("shows a generic failure message when the password change fails with a non-401 error", async () => {
			isAuthenticated.value = true;
			mockChangeMyPassword.mockRejectedValue({ status: 500 });
			const wrapper = await mountPage();
			const section = sectionByText(wrapper, "修改密码");
			const inputs = section.findAll("input[type='password']");
			await inputs[0].setValue("currentpass123");
			await inputs[1].setValue("newpass456");
			await inputs[2].setValue("newpass456");
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(wrapper.text()).toContain("修改失败，请稍后再试");
		});
	});

	describe("device revoke/prefs failure surfaces", () => {
		it("does not revoke a device when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			// Scope to the device row's revoke control rather than a whole-page
			// button index (the email section added buttons before this section).
			// Fail loudly if the control isn't located so a mis-scoped selector
			// can't make the assertion pass vacuously.
			const devices = sectionByText(wrapper, "推送设备");
			const revokeBtn = devices.findAll("button").find((b) => b.text() === "移除");
			if (revokeBtn === undefined) throw new Error("device revoke button not found");
			await revokeBtn.trigger("click");
			await flushPromises();
			expect(mockRevokePushSubscription).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows a revoke-failed message when the revoke fails with a non-401 error", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
			mockRevokePushSubscription.mockRejectedValue(new Error("boom"));
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const devices = wrapper.findAll("section").find((s) => s.text().includes("推送设备"));
			const revokeBtn = devices?.findAll("button").find((b) => b.text() === "移除");
			await revokeBtn?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("移除失败，请稍后再试");
			vi.unstubAllGlobals();
		});

		it("shows a prefs-save failure when the new-post toggle fails", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [makeDevice()], total: 1 });
			mockUpdatePushSubscriptionPrefs.mockRejectedValue(new Error("boom"));
			const wrapper = await mountPage();
			await wrapper.get("ul input[type='checkbox']").setValue(true);
			await flushPromises();
			expect(wrapper.text()).toContain("保存失败，请稍后再试");
		});

		it("renders an em dash for a device without a created date", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({
				items: [makeDevice({ created_at: null as unknown as string })],
				total: 1,
			});
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("—");
		});

		it("clears the category scope when new-post notifications are switched off", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({
				items: [makeDevice({ want_new_posts: true, new_post_category_id: 7 })],
				total: 1,
			});
			mockUpdatePushSubscriptionPrefs.mockResolvedValue(makeDevice());
			const wrapper = await mountPage();
			await wrapper.get("ul input[type='checkbox']").setValue(false);
			await flushPromises();
			// want=false drops the category scope (null), not the stale id.
			expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledWith(1, {
				want_new_posts: false,
				new_post_category_id: null,
			});
		});

		it("clearing the follow-category select pins the device to all new posts", async () => {
			isAuthenticated.value = true;
			mockFetchCategories.mockResolvedValue([{ id: 7, name: "Python" }]);
			mockFetchPushSubscriptions.mockResolvedValue({
				items: [makeDevice({ want_new_posts: true, new_post_category_id: 7 })],
				total: 1,
			});
			mockUpdatePushSubscriptionPrefs.mockResolvedValue(
				makeDevice({ want_new_posts: true, new_post_category_id: null }),
			);
			const wrapper = await mountPage();
			await wrapper.get("select").setValue("");
			await flushPromises();
			expect(mockUpdatePushSubscriptionPrefs).toHaveBeenCalledWith(1, {
				want_new_posts: true,
				new_post_category_id: null,
			});
		});
	});

	describe("followed discussions ", () => {
		it("shows the empty state when subscribing to no discussions", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchMyPostSubscriptions.mockResolvedValue({ items: [], total: 0 });
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("还没有订阅任何讨论");
		});

		it("lists followed discussions and unsubscribes after confirmation", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchMyPostSubscriptions
				.mockResolvedValueOnce({
					items: [{ id: 9, title: "Thread A", slug: "thread-a" }],
					total: 1,
				})
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnsubscribeFromPostThread.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			expect(wrapper.text()).toContain("Thread A");

			const section = wrapper.findAll("section").find((s) => s.text().includes("订阅的讨论"));
			expect(section).toBeDefined();
			if (!section) throw new Error("threads section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消订阅");
			expect(unfollowBtn).toBeDefined();
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnsubscribeFromPostThread).toHaveBeenCalledWith(9);
			expect(wrapper.text()).toContain("还没有订阅任何讨论");
			vi.unstubAllGlobals();
		});

		it("does not unsubscribe when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchMyPostSubscriptions.mockResolvedValue({
				items: [{ id: 9, title: "Thread A", slug: "thread-a" }],
				total: 1,
			});
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("订阅的讨论"));
			if (!section) throw new Error("threads section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消订阅");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnsubscribeFromPostThread).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows an error line when unsubscribing fails", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchMyPostSubscriptions.mockResolvedValue({
				items: [{ id: 9, title: "Thread A", slug: "thread-a" }],
				total: 1,
			});
			mockUnsubscribeFromPostThread.mockRejectedValue(new Error("boom"));
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("订阅的讨论"));
			if (!section) throw new Error("threads section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消订阅");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(section.text()).toContain("操作失败，请稍后再试");
			vi.unstubAllGlobals();
		});
	});

	describe("cancel-guard + failure surfaces for series/category/tag unfollows", () => {
		it("does not unfollow a series when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [{ id: 5, title: "Tutorial", slug: "tutorial", notify: true }],
				total: 1,
			});
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnfollowReaderSeries).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows an error line when a series unfollow fails", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderSeriesFollows.mockResolvedValue({
				items: [{ id: 5, title: "Tutorial", slug: "tutorial", notify: true }],
				total: 1,
			});
			mockUnfollowReaderSeries.mockRejectedValue(new Error("boom"));
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的系列"));
			if (!section) throw new Error("series section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(section.text()).toContain("操作失败，请稍后再试");
			vi.unstubAllGlobals();
		});

		it("unfollows a followed category after confirmation and reloads the section", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows
				.mockResolvedValueOnce({ items: [{ id: 4, name: "AI", notify: true }], total: 1 })
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderCategory.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			if (!section) throw new Error("categories section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnfollowReaderCategory).toHaveBeenCalledWith(4);
			expect(section.text()).toContain("还没有关注任何分类");
			vi.unstubAllGlobals();
		});

		it("does not unfollow a category when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows.mockResolvedValue({
				items: [{ id: 4, name: "AI", notify: true }],
				total: 1,
			});
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			if (!section) throw new Error("categories section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnfollowReaderCategory).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows an error line when a category notify toggle fails", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderCategoryFollows.mockResolvedValue({
				items: [{ id: 4, name: "AI", notify: true }],
				total: 1,
			});
			mockSetCategoryFollowNotify.mockRejectedValue(new Error("boom"));
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的分类"));
			if (!section) throw new Error("categories section not found");
			const notifyBtn = section.findAll("button").find((b) => b.text() === "通知已开");
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(section.text()).toContain("操作失败，请稍后再试");
		});

		it("unfollows a followed tag after confirmation and reloads the section", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderTagFollows
				.mockResolvedValueOnce({ items: [{ id: 3, name: "Rust", notify: true }], total: 1 })
				.mockResolvedValueOnce({ items: [], total: 0 });
			mockUnfollowReaderTag.mockResolvedValue(null);
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的标签"));
			if (!section) throw new Error("tags section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnfollowReaderTag).toHaveBeenCalledWith(3);
			expect(section.text()).toContain("还没有关注任何标签");
			vi.unstubAllGlobals();
		});

		it("does not unfollow a tag when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderTagFollows.mockResolvedValue({
				items: [{ id: 3, name: "Rust", notify: true }],
				total: 1,
			});
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的标签"));
			if (!section) throw new Error("tags section not found");
			const unfollowBtn = section.findAll("button").find((b) => b.text() === "取消关注");
			await unfollowBtn?.trigger("click");
			await flushPromises();
			expect(mockUnfollowReaderTag).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows an error line when a tag notify toggle fails", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderTagFollows.mockResolvedValue({
				items: [{ id: 3, name: "Rust", notify: true }],
				total: 1,
			});
			mockSetTagFollowNotify.mockRejectedValue(new Error("boom"));
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("关注的标签"));
			if (!section) throw new Error("tags section not found");
			const notifyBtn = section.findAll("button").find((b) => b.text() === "通知已开");
			await notifyBtn?.trigger("click");
			await flushPromises();
			expect(section.text()).toContain("操作失败，请稍后再试");
		});
	});

	describe("delete account guards + generic failure", () => {
		it("does not delete the account when the confirmation is cancelled", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			vi.stubGlobal("confirm", () => false);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(mockDeleteReaderAccount).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("does not call the delete API when the password is empty", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			// Enter on the empty form still reaches deleteAccount — the empty-
			// password guard must keep it from calling the API.
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(mockDeleteReaderAccount).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("shows a generic failure message when deletion fails with a non-401 error", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockDeleteReaderAccount.mockRejectedValue({ status: 500 });
			vi.stubGlobal("confirm", () => true);
			const wrapper = await mountPage();
			const section = wrapper.findAll("section").find((s) => s.text().includes("删除账号"));
			if (!section) throw new Error("delete section not found");
			await section.findAll("input[type='password']")[0].setValue("readerpass123");
			await section.find("form").trigger("submit");
			await flushPromises();
			expect(wrapper.text()).toContain("删除账号失败，请重试。");
			vi.unstubAllGlobals();
		});
	});

	describe("data export with an empty payload", () => {
		beforeEach(() => {
			vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
		});
		afterEach(() => {
			vi.restoreAllMocks();
			vi.unstubAllGlobals();
		});

		it("surfaces a failure when the export returns no data", async () => {
			isAuthenticated.value = true;
			mockFetchPushSubscriptions.mockResolvedValue({ items: [], total: 0 });
			mockFetchReaderDataExport.mockResolvedValue(null as unknown as never);
			vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(), revokeObjectURL: vi.fn() });
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage();
			const btn = wrapper.findAll("button").find((b) => b.text().includes("下载我的数据"));
			await btn?.trigger("click");
			await flushPromises();

			expect(mockFetchReaderDataExport).toHaveBeenCalled();
			expect(wrapper.text()).toContain("导出失败，请重试。");
		});
	});
});

describe("two-factor authentication section ", () => {
	const baseReader = {
		id: 1,
		email: "r@example.com",
		display_name: "Existing",
		bio: null,
		avatar_url: null,
		public_likes: false,
		public_bookmarks: false,
		two_factor_enabled: false,
		created_at: "2024-01-01T00:00:00Z",
	};

	it("shows the enable trigger when 2FA is off", async () => {
		isAuthenticated.value = true;
		reader.value = { ...baseReader } as ReaderProfile;
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("两步验证");
		const enableBtn = wrapper.findAll("button").find((b) => b.text() === "开启两步验证");
		expect(enableBtn).toBeTruthy();
	});

	it("walks the enrollment flow to a QR + secret and enables with a code", async () => {
		isAuthenticated.value = true;
		reader.value = { ...baseReader } as ReaderProfile;
		mockSetupReader2FA.mockResolvedValue({
			secret: "JBSWY3DPEHPK3PXP",
			otpauth_uri: "otpauth://totp/X-Blog:r@example.com?secret=JBSWY3DPEHPK3PXP&issuer=X-Blog",
		});
		mockEnableReader2FA.mockResolvedValue({
			reader: { ...baseReader, two_factor_enabled: true } as ReaderProfile,
			recovery_codes: ["ABCD-EFGH"],
		});

		const wrapper = await mountPage();
		const enableBtn = wrapper.findAll("button").find((b) => b.text() === "开启两步验证");
		await enableBtn?.trigger("click");
		await flushPromises();

		// Enrollment view: QR + the backup secret + password + code fields.
		expect(wrapper.find("img").exists()).toBe(true);
		expect(wrapper.text()).toContain("JBSWY3DPEHPK3PXP");

		// The password field ships in the enrollment view too — a session alone
		// must not be able to register a factor (security review).
		// Scoped to the 2FA section: the password-change section above also has
		// a current-password input.
		const twoFactorSection = wrapper.findAll("section").find((s) => s.text().includes("两步验证"));
		await twoFactorSection
			?.find('input[autocomplete="current-password"]')
			.setValue("readerpass123");
		await twoFactorSection?.find('input[inputmode="numeric"]').setValue("123456");
		const confirmBtn = twoFactorSection?.findAll("button").find((b) => b.text() === "确认开启");
		await confirmBtn?.trigger("click");
		await flushPromises();

		expect(mockEnableReader2FA).toHaveBeenCalledWith("readerpass123", "123456");
		expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ two_factor_enabled: true }));
		// Back to the enabled state with the disable form.
		expect(wrapper.text()).toContain("已开启");
	});

	it("regenerates recovery codes with password and code", async () => {
		isAuthenticated.value = true;
		reader.value = { ...baseReader, two_factor_enabled: true } as ReaderProfile;
		mockRegenerateReaderRecoveryCodes.mockResolvedValue({ recovery_codes: ["NEW-CODE"] });
		const wrapper = await mountPage();
		const section = wrapper.findAll("section").find((s) => s.text().includes("两步验证"));
		const start = section?.findAll("button").find((b) => b.text() === "重新生成恢复码");
		await start?.trigger("click");
		await flushPromises();
		const regenForm = section?.findAll("form")[0];
		const inputs = regenForm?.findAll("input");
		await inputs?.[0].setValue("readerpass123");
		await inputs?.[1].setValue("123456");
		await regenForm?.trigger("submit");
		await flushPromises();

		expect(mockRegenerateReaderRecoveryCodes).toHaveBeenCalledWith("readerpass123", "123456");
		expect(wrapper.text()).toContain("NEW-CODE");
	});

	it("keeps the enrollment view on a wrong code with an error", async () => {
		isAuthenticated.value = true;
		reader.value = { ...baseReader } as ReaderProfile;
		mockSetupReader2FA.mockResolvedValue({
			secret: "JBSWY3DPEHPK3PXP",
			otpauth_uri: "otpauth://totp/X-Blog:r@example.com?secret=JBSWY3DPEHPK3PXP&issuer=X-Blog",
		});
		mockEnableReader2FA.mockRejectedValue(new Error("Invalid authentication code"));

		const wrapper = await mountPage();
		const enableBtn = wrapper.findAll("button").find((b) => b.text() === "开启两步验证");
		await enableBtn?.trigger("click");
		await flushPromises();

		const twoFactorSection = wrapper.findAll("section").find((s) => s.text().includes("两步验证"));
		await twoFactorSection
			?.find('input[autocomplete="current-password"]')
			.setValue("readerpass123");
		await twoFactorSection?.find('input[inputmode="numeric"]').setValue("000000");
		const confirmBtn = twoFactorSection?.findAll("button").find((b) => b.text() === "确认开启");
		await confirmBtn?.trigger("click");
		await flushPromises();

		expect(wrapper.text()).toContain("验证码不正确");
		// Still enrolling so a fresh code can be read from the authenticator.
		expect(wrapper.text()).toContain("JBSWY3DPEHPK3PXP");
	});

	it("turning 2FA off needs the password AND a code", async () => {
		isAuthenticated.value = true;
		reader.value = { ...baseReader, two_factor_enabled: true } as ReaderProfile;
		mockDisableReader2FA.mockResolvedValue({
			...baseReader,
			two_factor_enabled: false,
		} as ReaderProfile);

		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("已开启");
		// The password section has its own fields; the 2FA disable row is the
		// one sibling to the one-time-code field — scope via the section.
		const twoFactorSection = wrapper.findAll("section").find((s) => s.text().includes("两步验证"));
		const passwordsInSection = twoFactorSection?.findAll('input[type="password"]');
		await passwordsInSection?.[0].setValue("readerpass123");
		await twoFactorSection?.find('input[inputmode="numeric"]').setValue("654321");
		// The disable control is a real <form> submit (like the password row);
		// VTU doesn't auto-submit on a button click, so fire the submit event.
		await twoFactorSection?.find("form").trigger("submit");
		await flushPromises();

		expect(mockDisableReader2FA).toHaveBeenCalledWith("readerpass123", "654321");
		expect(setProfile).toHaveBeenCalledWith(expect.objectContaining({ two_factor_enabled: false }));
	});
});
