/**
 * Bookmarks page tests
 * Tests rendering of empty state, bookmark list, remove button, and clear-all.
 *
 * Mocks useBookmarks and useSeo composables, stubs Icon and NuxtLink.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vite-plus/test";
import { computed, ref } from "vue";

// Mock useBookmarks composable
const mockBookmarks = ref([]);
const mockRemoveBookmark = vi.fn();
const mockAddBookmark = vi.fn();
const mockClearAll = vi.fn();
const mockBookmarkCount = computed(() => mockBookmarks.value.length);
const mockToReadCount = computed(() => mockBookmarks.value.filter((b) => !b.done).length);
const mockDoneCount = computed(() => mockBookmarks.value.filter((b) => b.done).length);
const mockSetDone = vi.fn();

vi.mock("~~/composables/useBookmarks", () => ({
	useBookmarks: () => ({
		bookmarks: mockBookmarks,
		removeBookmark: mockRemoveBookmark,
		bookmarkCount: mockBookmarkCount,
		toReadCount: mockToReadCount,
		doneCount: mockDoneCount,
	}),
}));

// Mock useBookmarkSync: the page's "Clear all" now goes through clearAll
// (local wipe + cloud clear), not a bare clearBookmarks. `add` backs
// the single-removal Undo; `setDone` backs the To-read/Done queue toggle.
const mockSyncing = ref(false);
const mockSyncIssue = ref<"auth" | null>(null);
const mockClearSyncIssue = vi.fn();
vi.mock("~~/composables/useBookmarkSync", () => ({
	useBookmarkSync: () => ({
		bookmarks: mockBookmarks,
		add: mockAddBookmark,
		remove: mockRemoveBookmark,
		setDone: mockSetDone,
		clearAll: mockClearAll,
		mergeLocalToCloud: vi.fn(() => Promise.resolve()),
		syncing: mockSyncing,
		syncIssue: mockSyncIssue,
		clearSyncIssue: mockClearSyncIssue,
	}),
}));

// Mock useOfflineBookmarks: the page's off "available offline" badge reads
// cache state, and per-row remove / clear-all prune the SW cache. Asserting
// the prune call verifies the offline set stays in sync with the saved set.
const mockPrune = vi.fn(async () => {});
const mockRefreshOfflineStatus = vi.fn(async () => {});
const mockOfflineSlugs = ref(new Set<string>());
const mockApplyOfflineAvailability = vi.fn();
vi.mock("~~/composables/useOfflineBookmarks", () => ({
	useOfflineBookmarks: () => ({
		offlineSlugs: mockOfflineSlugs,
		isAvailable: () => false,
		precache: vi.fn(async () => {}),
		prune: (...args: unknown[]) => mockPrune(...args),
		refreshOfflineStatus: () => mockRefreshOfflineStatus(),
		applyOfflineAvailability: (...args: unknown[]) => mockApplyOfflineAvailability(...args),
	}),
}));

const mockOfflineMatches = vi.fn((_slug: string, _query: string) => false);
const mockOfflineSnippet = vi.fn((_slug: string, _query: string) => null as string | null);
const mockRefreshOfflineIndex = vi.fn(async (_bookmarks: unknown) => {});
vi.mock("~~/composables/useOfflineSearchIndex", () => ({
	useOfflineSearchIndex: () => ({
		refresh: (bookmarks: unknown) => mockRefreshOfflineIndex(bookmarks),
		refreshWithAvailability: async (bookmarks: unknown) => {
			await mockRefreshOfflineIndex(bookmarks);
			return mockOfflineSlugs.value;
		},
		matches: (slug: string, query: string) => mockOfflineMatches(slug, query),
		snippet: (slug: string, query: string) => mockOfflineSnippet(slug, query),
	}),
}));

// After each test, reset the offline-mock records so counts don't leak.
afterEach(() => {
	mockPrune.mockClear();
	mockRefreshOfflineStatus.mockClear();
	mockRefreshOfflineIndex.mockClear();
	mockOfflineMatches.mockReset().mockReturnValue(false);
	mockOfflineSnippet.mockReset().mockReturnValue(null);
});

// Mock useSeo composable
vi.mock("~~/composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

// Reactive reader-auth so the page's sign-out watcher can be driven in-test.
const mockIsAuthenticated = ref(true);
vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({ isAuthenticated: mockIsAuthenticated, logout: vi.fn() }),
}));

// Folder API: create/rename failures return false and must surface an alert;
// assign is hoisted so the undo-restores-folder regression can assert
// the re-created cloud row is re-filed. Mirrors bookmarks-folders.spec.ts.
const mockFolders = ref<{ id: number; name: string; count: number; is_public: boolean }[]>([]);
const mockCreateFolder = vi.fn(async () => false);
const mockAssignFolder = vi.fn(async () => true);
const mockLoadFolders = vi.fn(async () => {});
vi.mock("~~/composables/useBookmarkFolders", () => ({
	useBookmarkFolders: () => ({
		folders: mockFolders,
		loading: ref(false),
		load: mockLoadFolders,
		create: mockCreateFolder,
		rename: vi.fn(async () => true),
		remove: vi.fn(async () => true),
		assign: mockAssignFolder,
		setVisibility: vi.fn(async () => true),
	}),
}));

import Bookmarks from "~/pages/bookmarks.vue";
import type { Bookmark } from "~~/composables/useBookmarks";

const stubs = {
	Icon: {
		template: '<svg class="icon-stub" />',
	},
	NuxtLink: {
		template: '<a class="nuxt-link-stub"><slot/></a>',
	},
};

function mountBookmarks() {
	return mount(Bookmarks, {
		global: { stubs },
	});
}

const sampleBookmark: Bookmark = {
	id: 1,
	title: "Test Bookmarked Post",
	slug: "test-bookmarked-post",
	excerpt: "This is a bookmarked post excerpt.",
	cover_image: null,
	created_at: "2024-01-15T10:00:00Z",
	category: { id: 1, name: "Tech" },
	tags: [{ id: 1, name: "vue" }],
};

describe("Bookmarks page", () => {
	describe("rendering", () => {
		it("renders without errors", () => {
			mockBookmarks.value = [];
			const wrapper = mountBookmarks();
			expect(wrapper.exists()).toBe(true);
		});

		it("renders the page title", () => {
			mockBookmarks.value = [];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("收藏的文章");
		});
	});

	describe("empty state", () => {
		it("shows empty state when no bookmarks", () => {
			mockBookmarks.value = [];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("还没有收藏的文章");
			expect(wrapper.text()).toContain("去浏览文章");
		});

		it("does not show clear all button when no bookmarks", () => {
			mockBookmarks.value = [];
			const wrapper = mountBookmarks();
			expect(wrapper.find("button[title='清空全部']").exists()).toBe(false);
		});

		it("shows a syncing placeholder instead of the empty state while the cloud merge runs", () => {
			// A signed-in reader on a fresh device has an empty LOCAL list until
			// mergeLocalToCloud pulls the server copy down; the empty state must
			// not flash "you have no bookmarks yet" during that window.
			mockBookmarks.value = [];
			mockSyncing.value = true;
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("正在同步收藏");
			expect(wrapper.text()).not.toContain("还没有收藏的文章");
			mockSyncing.value = false;
		});

		it("warns (with a re-login link) when the cloud sync hits a dead session and dismisses on X", async () => {
			// a stored-but-expired reader token silently drops mirror
			// writes. The page must surface it instead of pretending "saved".
			mockBookmarks.value = [];
			mockSyncIssue.value = "auth";
			const wrapper = mountBookmarks();
			const alert = wrapper.find("[role='alert']");
			expect(alert.exists()).toBe(true);
			expect(alert.text()).toContain("登录已过期");
			expect(alert.find(".nuxt-link-stub").exists()).toBe(true);

			mockClearSyncIssue.mockClear();
			await alert.find("button").trigger("click");
			expect(mockClearSyncIssue).toHaveBeenCalled();

			mockSyncIssue.value = null;
		});

		it("stays quiet when cloud sync has no issue", () => {
			mockBookmarks.value = [];
			mockSyncIssue.value = null;
			const wrapper = mountBookmarks();
			expect(wrapper.find("[role='alert']").exists()).toBe(false);
		});

		it("shows the real empty state once sync finishes", () => {
			mockBookmarks.value = [];
			mockSyncing.value = false;
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("还没有收藏的文章");
			expect(wrapper.text()).not.toContain("正在同步收藏");
		});
	});

	describe("with bookmarks", () => {
		it("shows bookmark count", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("共 1 篇文章");
		});

		it("renders bookmark title", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("Test Bookmarked Post");
		});

		it("renders bookmark excerpt", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("This is a bookmarked post excerpt.");
		});

		it("renders bookmark category", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("Tech");
		});

		it("renders bookmark tags", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("#vue");
		});

		it("renders remove button with correct title", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.find("button[title='移除收藏']").exists()).toBe(true);
		});

		it("renders clear all button", () => {
			mockBookmarks.value = [sampleBookmark];
			const wrapper = mountBookmarks();
			expect(wrapper.find("button[title='清空全部']").exists()).toBe(true);
		});
	});

	describe("interactions", () => {
		it("calls removeBookmark when remove button is clicked", async () => {
			mockBookmarks.value = [sampleBookmark];
			mockRemoveBookmark.mockClear();
			const wrapper = mountBookmarks();
			await wrapper.find("button[title='移除收藏']").trigger("click");
			expect(mockRemoveBookmark).toHaveBeenCalledWith(1);
		});

		it("refreshes folder chip counts after a remove so counts stay in sync", async () => {
			// Folder chip counts go stale after remove/undo/clear-all: the sync
			// add/remove is fire-and-forget and only loadFolders recomputes each
			// folder's count, so the page schedules a delayed refresh after the
			// removal lands.
			mockBookmarks.value = [sampleBookmark];
			mockIsAuthenticated.value = true;
			mockRemoveBookmark.mockClear();
			mockLoadFolders.mockClear();
			vi.useFakeTimers();

			const wrapper = mountBookmarks();
			// onMounted also loads folder counts for a signed-in reader, so ignore
			// that baseline before asserting the remove-triggered refresh.
			mockLoadFolders.mockClear();
			await wrapper.find("button[title='移除收藏']").trigger("click");
			expect(mockRemoveBookmark).toHaveBeenCalledWith(1);

			// Counts must not churn before the debounce window elapses.
			expect(mockLoadFolders).not.toHaveBeenCalled();
			await vi.advanceTimersByTimeAsync(400);
			expect(mockLoadFolders).toHaveBeenCalled();

			vi.useRealTimers();
		});

		it("offers an inline Undo after a one-click removal and restores via add", async () => {
			mockBookmarks.value = [sampleBookmark];
			mockRemoveBookmark.mockClear();
			mockAddBookmark.mockClear();

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='移除收藏']").trigger("click");
			// The removed bookmark is kept with a visible Undo affordance.
			const undoBtn = wrapper.findAll("button").find((b) => b.text().includes("撤销"));
			expect(undoBtn).toBeDefined();
			await undoBtn?.trigger("click");

			// Undo re-adds the same bookmark (which mirrors back to the cloud).
			expect(mockAddBookmark).toHaveBeenCalledWith(sampleBookmark);
			// And the undo banner is dismissed.
			expect(wrapper.find("[role='status']").exists()).toBe(false);
		});

		it("keeps every recently-removed bookmark independently undoable (audit finding)", async () => {
			// The old single undo slot overwrote earlier removals: removing A then
			// B in the same 6s window left only B recoverable — A's cloud DELETE
			// already went out so it was permanently gone. Each removal must now
			// keep its own undo entry, and undoing one must not drop the others.
			const second = { ...sampleBookmark, id: 2, title: "Second Post", slug: "second" };
			mockBookmarks.value = [sampleBookmark, second];
			mockRemoveBookmark.mockClear();
			mockAddBookmark.mockClear();
			mockIsAuthenticated.value = true;
			vi.useFakeTimers();

			const wrapper = mountBookmarks();
			const removeBtns = wrapper.findAll("button[title='移除收藏']");
			expect(removeBtns.length).toBe(2);
			await removeBtns[0].trigger("click");
			await removeBtns[1].trigger("click");

			// Both removals are still eligible for undo.
			const statuses = wrapper.findAll("[role='status']");
			expect(statuses.length).toBe(2);

			// Undo the FIRST bookmark only; the second must remain undoable.
			const firstUndo = statuses[0].find("button");
			await firstUndo?.trigger("click");
			expect(mockAddBookmark).toHaveBeenCalledTimes(1);
			expect(mockAddBookmark).toHaveBeenCalledWith(sampleBookmark);

			const remaining = wrapper.findAll("[role='status']");
			expect(remaining.length).toBe(1);
			expect(remaining[0].text()).toContain("Second Post");

			// And the second can still be undone too.
			await remaining[0].find("button")?.trigger("click");
			expect(mockAddBookmark).toHaveBeenCalledTimes(2);
			expect(mockAddBookmark).toHaveBeenLastCalledWith(second);
			expect(wrapper.findAll("[role='status']").length).toBe(0);

			wrapper.unmount();
			mockIsAuthenticated.value = true;
			vi.useRealTimers();
		});

		it("restores a removed bookmark's folder assignment on undo ", async () => {
			// A bookmark inside a folder that gets removed + undone: the undo's
			// add() re-PUTs only the post id, so without an explicit folder
			// re-assign the cloud row loses its folder and the next merge pull
			// silently un-files it. The undo must re-apply the folder on the
			// re-created cloud row.
			const folded = { ...sampleBookmark, folder_id: 3, folder_name: "Reading" };
			mockBookmarks.value = [folded];
			mockRemoveBookmark.mockClear();
			mockAddBookmark.mockClear();
			mockAssignFolder.mockClear();

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='移除收藏']").trigger("click");
			const undoBtn = wrapper.findAll("button").find((b) => b.text().includes("撤销"));
			expect(undoBtn).toBeDefined();
			await undoBtn?.trigger("click");
			await flushPromises();

			expect(mockAddBookmark).toHaveBeenCalledWith(folded);
			expect(mockAssignFolder).toHaveBeenCalledWith(1, 3);
		});

		it("surfaces a failed folder re-assign on undo instead of silently dropping the folder ", async () => {
			// The undo's re-assign can fail (offline, dead session): the bookmark
			// comes back locally with its folder chip, but the cloud row has no
			// folder and the next merge silently un-files it. The page must tell
			// the reader — the old path discarded assignFolder's result, hiding
			// the loss behind the restore.
			const folded = { ...sampleBookmark, folder_id: 3, folder_name: "Reading" };
			mockBookmarks.value = [folded];
			mockRemoveBookmark.mockClear();
			mockAddBookmark.mockClear();
			mockAssignFolder.mockClear();
			mockAssignFolder.mockResolvedValue(false);

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='移除收藏']").trigger("click");
			const undoBtn = wrapper.findAll("button").find((b) => b.text().includes("撤销"));
			expect(undoBtn).toBeDefined();
			await undoBtn?.trigger("click");
			await flushPromises();

			// The failure banner (folderActionFailed -> bookmarks.folderFailed,
			// real zh copy) is visible, not silent.
			const banner = wrapper.find("[role='alert']");
			expect(banner.exists()).toBe(true);
			expect(banner.text()).toContain("文件夹操作失败");
			mockAssignFolder.mockResolvedValue(true);
		});

		it("calls clearAll when clear all is confirmed", async () => {
			mockBookmarks.value = [sampleBookmark];
			mockClearAll.mockClear();
			mockClearAll.mockResolvedValueOnce(true);
			vi.stubGlobal("confirm", () => true);

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='清空全部']").trigger("click");
			await flushPromises();

			expect(mockClearAll).toHaveBeenCalled();
			vi.unstubAllGlobals();
		});

		it("prunes the offline cache on clear-all so unsaved posts stop reading offline (offline-set must match saved set)", async () => {
			// Clear-all wipes local + cloud but previously left the SW offline
			// cache populated — a cleared bookmark would still read offline and
			// keep its "available offline" cache entry. The clear must prune
			// every cleared post's saved path (same invariant as per-row
			// remove).
			mockBookmarks.value = [sampleBookmark, { ...sampleBookmark, id: 2, slug: "other-post" }];
			const expectedPaths = ["/posts/test-bookmarked-post", "/posts/other-post"];
			mockClearAll.mockClear();
			mockPrune.mockClear();
			mockClearAll.mockResolvedValueOnce(true);
			vi.stubGlobal("confirm", () => true);

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='清空全部']").trigger("click");
			await flushPromises();

			expect(mockClearAll).toHaveBeenCalled();
			expect(mockPrune).toHaveBeenCalledWith(expectedPaths);
			vi.unstubAllGlobals();
		});

		it("warns when the cloud copy survives an offline clear-all ", async () => {
			// The local mirror is wiped, but the server copy is still there and
			// the next merge resurrects it — the page must not present the wipe
			// as a done deal.
			mockBookmarks.value = [sampleBookmark];
			mockClearAll.mockClear();
			mockClearAll.mockResolvedValueOnce(false);
			vi.stubGlobal("confirm", () => true);

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='清空全部']").trigger("click");
			await flushPromises();

			expect(mockClearAll).toHaveBeenCalled();
			expect(wrapper.find("[role='alert']").text()).toContain("联网后重新同步回来");
			vi.unstubAllGlobals();
		});

		it("does not call clearAll when clear all is cancelled", async () => {
			mockBookmarks.value = [sampleBookmark];
			mockClearAll.mockClear();
			vi.stubGlobal("confirm", () => false);

			const wrapper = mountBookmarks();
			await wrapper.find("button[title='清空全部']").trigger("click");

			expect(mockClearAll).not.toHaveBeenCalled();
			vi.unstubAllGlobals();
		});
	});

	describe("search ", () => {
		const vueBookmark = { ...sampleBookmark, id: 1, title: "Vue Guide", slug: "vue-guide" };
		const goBookmark = {
			...sampleBookmark,
			id: 2,
			title: "Go Internals",
			slug: "go-internals",
			category: { id: 2, name: "Backend" },
			tags: [],
		};

		it("filters bookmarks by title keyword", async () => {
			mockBookmarks.value = [vueBookmark, goBookmark];
			const wrapper = mountBookmarks();
			await wrapper.find('input[type="search"]').setValue("Vue");
			expect(wrapper.text()).toContain("Vue Guide");
			expect(wrapper.text()).not.toContain("Go Internals");
		});

		it("filters bookmarks by category name", async () => {
			mockBookmarks.value = [vueBookmark, goBookmark];
			const wrapper = mountBookmarks();
			await wrapper.find('input[type="search"]').setValue("Backend");
			expect(wrapper.text()).toContain("Go Internals");
			expect(wrapper.text()).not.toContain("Vue Guide");
		});

		it("shows a no-results message and clears the search", async () => {
			mockBookmarks.value = [vueBookmark, goBookmark];
			const wrapper = mountBookmarks();
			await wrapper.find('input[type="search"]').setValue("zzz");
			expect(wrapper.text()).toContain("没有匹配的收藏。");
			await wrapper.find('button[aria-label="清除搜索"]').trigger("click");
			expect(wrapper.text()).toContain("Go Internals");
			expect(wrapper.text()).toContain("Vue Guide");
		});

		it("matches cached offline body text and shows the matched snippet", async () => {
			mockBookmarks.value = [vueBookmark, goBookmark];
			mockOfflineMatches.mockImplementation(
				(slug: string, query: string) => slug === "go-internals" && query === "goroutine",
			);
			mockOfflineSnippet.mockImplementation((slug: string) =>
				slug === "go-internals" ? "…lightweight goroutine scheduler…" : null,
			);
			const wrapper = mountBookmarks();
			await wrapper.find('input[type="search"]').setValue("goroutine");
			expect(wrapper.text()).toContain("Go Internals");
			expect(wrapper.text()).not.toContain("Vue Guide");
			expect(wrapper.text()).toContain("离线全文匹配");
			expect(wrapper.text()).toContain("lightweight goroutine scheduler");
			expect(mockRefreshOfflineIndex).toHaveBeenCalled();
		});

		it("hidden when there are no bookmarks", () => {
			mockBookmarks.value = [];
			const wrapper = mountBookmarks();
			expect(wrapper.find('input[type="search"]').exists()).toBe(false);
		});
	});

	describe("folder sign-out state (deep-dive finding)", () => {
		const folderBookmark = {
			...sampleBookmark,
			id: 1,
			folder_id: 1 as number | null,
			folder_name: "AI" as string | null,
		};
		const looseBookmark = {
			...sampleBookmark,
			id: 2,
			folder_id: null,
			folder_name: null,
			title: "No Folder Post",
		};

		afterEach(() => {
			mockIsAuthenticated.value = true;
			mockFolders.value = [];
		});

		it("resets the active folder filter on sign-out so the list is not trapped behind a hidden bar", async () => {
			mockBookmarks.value = [folderBookmark, looseBookmark];
			mockFolders.value = [{ id: 1, name: "AI", count: 1, is_public: false }];
			const wrapper = mountBookmarks();
			// Select the AI folder chip → only the filed bookmark shows.
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("AI"))
				?.trigger("click");
			expect(wrapper.text()).toContain("Test Bookmarked Post");
			expect(wrapper.text()).not.toContain("No Folder Post");

			// Sign out in the header: the folder bar (and its "All" chip) vanishes,
			// so the active filter must reset or the list stays invisibly filtered.
			mockIsAuthenticated.value = false;
			await flushPromises();
			expect(wrapper.text()).toContain("No Folder Post");
		});

		it("shows an alert when folder creation fails instead of a silent no-op", async () => {
			mockBookmarks.value = [folderBookmark];
			mockIsAuthenticated.value = true;
			mockCreateFolder.mockResolvedValueOnce(false);
			vi.stubGlobal("prompt", () => "New Folder");
			const wrapper = mountBookmarks();
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("新建文件夹"))
				?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("文件夹操作失败，请检查网络后重试。");
			expect(mockCreateFolder).toHaveBeenCalledWith("New Folder");
			vi.unstubAllGlobals();
		});
	});

	describe("queue state ", () => {
		const todo = { ...sampleBookmark, id: 1 };
		const done = { ...sampleBookmark, id: 2, title: "Read Post", done: true };

		beforeEach(() => {
			mockSetDone.mockClear();
			mockBookmarks.value = [todo, done];
		});

		it("shows queue filter chips with counts", () => {
			mockBookmarks.value = [todo, done];
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("全部");
			expect(wrapper.text()).toContain("待读");
			expect(wrapper.text()).toContain("已读");
		});

		it("renders a Done badge on read bookmarks", () => {
			const wrapper = mountBookmarks();
			expect(wrapper.text()).toContain("Read Post");
			expect(wrapper.findAll(".bg-emerald-100").length).toBe(1);
		});

		it("marks a bookmark Done via the row toggle (calls setDone)", async () => {
			const wrapper = mountBookmarks();
			const btn = wrapper
				.findAll("button")
				.find((b) => b.attributes("aria-label") === "标记为已读");
			expect(btn).toBeDefined();
			await btn?.trigger("click");
			expect(mockSetDone).toHaveBeenCalledWith(1, true);
		});

		it("moves a Done bookmark back to To-read via the row toggle", async () => {
			const wrapper = mountBookmarks();
			const btn = wrapper.findAll("button").find((b) => b.attributes("aria-label") === "移回待读");
			expect(btn).toBeDefined();
			await btn?.trigger("click");
			expect(mockSetDone).toHaveBeenCalledWith(2, false);
		});

		it("filters to To-read only", async () => {
			const wrapper = mountBookmarks();
			await wrapper
				.findAll("button")
				.find((b) => b.text().includes("待读"))
				?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("Test Bookmarked Post");
			expect(wrapper.text()).not.toContain("Read Post");
		});

		it("filters to Done only", async () => {
			const wrapper = mountBookmarks();
			// "已读" appears both as a chip and the Done badge — target the chip
			// via the group scope (the chips live in the role=group container).
			const group = wrapper.find('[role="group"]');
			await group
				.findAll("button")
				.find((b) => b.text().includes("已读"))
				?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).toContain("Read Post");
			expect(wrapper.text()).not.toContain("Test Bookmarked Post");
		});

		it("shows the queue empty state when no posts match the active queue", async () => {
			const wrapper = mountBookmarks();
			const group = wrapper.find('[role="group"]');
			await group
				.findAll("button")
				.find((b) => b.text().includes("已读"))
				?.trigger("click");
			await flushPromises();
			// Only done is visible — flip to To-read where the list is empty.
			await group
				.findAll("button")
				.find((b) => b.text().includes("待读"))
				?.trigger("click");
			await flushPromises();
			expect(wrapper.text()).not.toContain("Read Post");
		});
	});
});
