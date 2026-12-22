/**
 * "My comments" page tests.
 *
 * Reader-scoped comment history: logged-out visitors see a sign-in prompt; a
 * signed-in reader sees their comments with moderation-status badges
 * (pending / approved / rejected), a link back to the thread, and a delete
 * action that calls deleteMyComment then refreshes the list.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import type {
	MyComment,
	MyCommentListResponse,
	ParticipatedDiscussionListResponse,
} from "~~/api/reader/comments";

// Fixtures referenced by the deferred (test-time) page import, so the mock
// factories below can close over module-level state without a TDZ error. The
// page module is imported dynamically inside each test (same pattern as
// usePushSubscription.spec.ts) to dodge vi.mock/Vite hoisting.
const isAuthenticated = ref(false);
const mockData = ref<MyCommentListResponse | null>(null);
const mockDiscussionsData = ref<ParticipatedDiscussionListResponse | null>(null);
const mockDeleteMyComment = vi.fn();
const mockFetchMyComments = vi.fn();
const mockFetchMyDiscussions = vi.fn();
let mockRouteQuery: Record<string, string> = {};

// Faithful copy of useReaderAuth.isStaleSession (this page has no
// business-level wrong-password 401, so a bare 401 is always a dead session).
const isStaleSession = vi.fn(
	(cause: unknown) =>
		(cause as { statusCode?: number } | undefined)?.statusCode === 401 ||
		(cause as { response?: { status?: number } } | undefined)?.response?.status === 401,
);
// Flips isAuthenticated like the real logout, so a routed stale session leaves
// the inbox and shows the sign-in prompt instead of a dead-looking state.
const mockLogout = vi.fn(() => {
	isAuthenticated.value = false;
});

vi.mock("../../composables/useReaderAuth", () => ({
	useReaderAuth: () => ({ isAuthenticated, logout: mockLogout, isStaleSession }),
}));

vi.mock("../../composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

vi.mock("~~/api/reader/comments", () => ({
	getMyComments: mockFetchMyComments,
	getMyDiscussions: mockFetchMyDiscussions,
	deleteMyComment: mockDeleteMyComment,
}));

// getMyComments resolves to the response value ($fetch-style); referenced
// only after the page module is dynamically imported (no hoisting TDZ).
mockFetchMyComments.mockImplementation(() =>
	Promise.resolve(mockData.value as MyCommentListResponse),
);
mockFetchMyDiscussions.mockImplementation(() =>
	Promise.resolve(mockDiscussionsData.value as ParticipatedDiscussionListResponse),
);

const stubs = {
	Icon: {
		template: '<svg class="icon-stub" />',
	},
	NuxtLink: {
		props: ["to"],
		template: '<a class="nuxt-link-stub" :href="to"><slot/></a>',
	},
};

// Lazy: the selected page module is not named at import time.
let MyComments: Awaited<ReturnType<typeof importPage>>;

async function importPage() {
	return (await import("~/pages/comments.vue")).default;
}

async function mountPage() {
	MyComments = MyComments ?? (await importPage());
	vi.stubGlobal("useRoute", () => ({ query: mockRouteQuery }));
	const wrapper = mount(MyComments, {
		global: { stubs },
	});
	// The page's setup awaits getMyComments (async setup) — flush before
	// asserting so the slots below actually render.
	await flushPromises();
	return wrapper;
}

function makeComment(overrides: Partial<MyComment> = {}): MyComment {
	return {
		id: 1,
		post_id: 1,
		parent_id: null,
		nickname: "Reader",
		content: "A comment",
		is_approved: false,
		created_at: "2024-01-15T10:00:00Z",
		reader: { id: 1, display_name: "Reader" },
		status: "pending",
		post: { id: 1, title: "Test Post", slug: "test-post" },
		...overrides,
	};
}

afterEach(() => {
	vi.clearAllMocks();
	isAuthenticated.value = false;
	mockData.value = null;
	mockDiscussionsData.value = null;
	mockRouteQuery = {};
	vi.unstubAllGlobals();
});

describe("My comments page", () => {
	it("switches to participated discussions and shows subscription management", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [], total: 0 };
		mockDiscussionsData.value = {
			items: [
				{
					post: { id: 3, title: "Joined Post", slug: "joined-post" },
					my_comment_count: 1,
					approved_comment_count: 2,
					last_activity_at: "2026-12-20T08:00:00Z",
					subscribed: true,
				},
			],
			total: 1,
			page: 1,
			limit: 20,
			total_pages: 1,
		};
		const wrapper = await mountPage();
		await wrapper.find('[data-testid="tab-discussions"]').trigger("click");
		await flushPromises();

		expect(mockFetchMyDiscussions).toHaveBeenCalledWith(1, 20);
		expect(wrapper.text()).toContain("Joined Post");
		expect(wrapper.text()).toContain("我评论 1 条");
		expect(wrapper.text()).toContain("公开评论 2 条");
		expect(wrapper.find('[data-testid="discussion-subscribed"]').exists()).toBe(true);
		expect(
			wrapper.findAll("a").some((a) => a.attributes("href") === "/posts/joined-post#comments"),
		).toBe(true);
		expect(wrapper.find('[data-testid="manage-subscriptions"]').attributes("href")).toBe(
			"/account#followed-discussions",
		);
	});

	it("opens participated discussions directly from ?tab=participated", async () => {
		isAuthenticated.value = true;
		mockRouteQuery = { tab: "participated" };
		mockDiscussionsData.value = { items: [], total: 0, page: 1, limit: 20, total_pages: 0 };
		const wrapper = await mountPage();

		expect(mockFetchMyDiscussions).toHaveBeenCalledWith(1, 20);
		expect(mockFetchMyComments).not.toHaveBeenCalled();
		expect(wrapper.text()).toContain("还没有参与过公开讨论");
	});

	it("surfaces a discussions load failure with a retry", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [], total: 0 };
		mockFetchMyDiscussions.mockRejectedValueOnce(new Error("network"));
		const wrapper = await mountPage();
		await wrapper.find('[data-testid="tab-discussions"]').trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("网络错误，请稍后重试");

		mockDiscussionsData.value = { items: [], total: 0, page: 1, limit: 20, total_pages: 0 };
		const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="discussions-empty"]').exists()).toBe(true);
	});

	it("renders the page title", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [], total: 0 };
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("我的评论");
	});

	it("shows a sign-in prompt when logged out", async () => {
		isAuthenticated.value = false;
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("登录后可以查看和管理你的评论");
	});

	it("does not fire an authenticated fetch (or a redirect) for a guest ", async () => {
		// Guests see the in-page sign-in prompt; the old code called getMyComments
		// on mount, whose 401 raced the prompt into logout()+navigateTo('/login') —
		// stealing the reader's intended post-login landing. The guard must keep
		// the prompt in place without the redirect (mirror notifications/account).
		isAuthenticated.value = false;
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);

		await mountPage();

		expect(mockFetchMyComments).not.toHaveBeenCalled();
		expect(mockLogout).not.toHaveBeenCalled();
		expect(navigateTo).not.toHaveBeenCalled();
		expect(navigateTo).not.toHaveBeenCalledWith("/login");
		vi.unstubAllGlobals();
	});

	it("shows the empty state when the reader has no comments", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [], total: 0 };
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("还没有发表过评论");
	});

	it("shows a distinct error state (not the empty list) when the fetch fails ", async () => {
		isAuthenticated.value = true;
		mockFetchMyComments.mockRejectedValueOnce(new Error("network"));
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("网络错误，请稍后重试");
		expect(wrapper.text()).not.toContain("还没有发表过评论");
		// Retry is offered and recovers the list.
		mockData.value = { items: [makeComment()], total: 1 };
		const retry = wrapper.findAll("button").find((b) => b.text().includes("重试"));
		expect(retry).toBeDefined();
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("共 1 条评论");
	});

	it("shows the comment count", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("共 1 条评论");
	});

	it("deep-links the 'on post' jump to the exact comment, not the headline ", async () => {
		isAuthenticated.value = true;
		mockData.value = {
			items: [makeComment({ id: 42, post: { id: 1, title: "Test Post", slug: "test-post" } })],
			total: 1,
		};
		const wrapper = await mountPage();
		await flushPromises();
		const onPost = wrapper
			.findAll("a.nuxt-link-stub[href]")
			.map((el) => (el.attributes("href") as string) ?? "")
			.find((href) => href.startsWith("/posts/test-post"));
		// The post page's CommentList lands #comment-<id>; the history jump must
		// carry the anchor so a reader lands ON their comment, not the headline.
		expect(onPost).toBe("/posts/test-post#comment-42");
	});

	it("shows a pending status badge with the moderation copy", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("待审核");
		expect(wrapper.text()).toContain("A comment");
		expect(wrapper.text()).toContain("评论于《Test Post》");
	});

	it("shows approved and rejected badges for the other statuses", async () => {
		isAuthenticated.value = true;
		mockData.value = {
			items: [
				makeComment({ id: 1, status: "approved", is_approved: true }),
				makeComment({ id: 2, status: "rejected" }),
			],
			total: 2,
		};
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("已发布");
		expect(wrapper.text()).toContain("未通过");
	});

	it("deletes a comment after confirmation and reloads the list", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		mockDeleteMyComment.mockResolvedValue(undefined);
		vi.stubGlobal("confirm", () => true);

		const wrapper = await mountPage();
		expect(mockFetchMyComments).toHaveBeenCalledTimes(1); // initial load
		const deleteBtn = wrapper.findAll("button").find((b) => b.text().includes("删除"));
		expect(deleteBtn).toBeDefined();
		await deleteBtn?.trigger("click");
		await flushPromises();

		expect(mockDeleteMyComment).toHaveBeenCalledWith(1);
		expect(mockFetchMyComments).toHaveBeenCalledTimes(2); // reloaded after delete
		vi.unstubAllGlobals();
	});

	it("does not delete when the confirmation is dismissed", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		vi.stubGlobal("confirm", () => false);

		const wrapper = await mountPage();
		const deleteBtn = wrapper.findAll("button").find((b) => b.text().includes("删除"));
		expect(deleteBtn).toBeDefined();
		await deleteBtn?.trigger("click");

		expect(mockDeleteMyComment).not.toHaveBeenCalled();
		vi.unstubAllGlobals();
	});

	it("surfaces a failure message when delete fails", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		mockDeleteMyComment.mockRejectedValue(new Error("nope"));
		vi.stubGlobal("confirm", () => true);

		const wrapper = await mountPage();
		const deleteBtn = wrapper.findAll("button").find((b) => b.text().includes("删除"));
		expect(deleteBtn).toBeDefined();
		await deleteBtn?.trigger("click");
		await wrapper.vm.$nextTick();

		expect(wrapper.text()).toContain("删除失败");
		vi.unstubAllGlobals();
	});

	it("routes an expired session to /login instead of a misleading network error ", async () => {
		// A dead reader token 401s with no recoverable meaning; the old path
		// showed a "网络错误 + retry" that could never succeed while the page
		// still looked signed-in. Now it logs out and sends the reader to sign-in,
		// matching account.vue / notifications.vue.
		isAuthenticated.value = true;
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);
		mockFetchMyComments.mockRejectedValueOnce({ statusCode: 401 });

		const wrapper = await mountPage();

		expect(mockLogout).toHaveBeenCalledTimes(1);
		expect(navigateTo).toHaveBeenCalledWith("/login");
		// A failed load must NOT present as a network error the reader can never
		// outgrow; the inbox is auth-scoped, so only the sign-in prompt remains.
		expect(wrapper.text()).not.toContain("网络错误，请稍后重试");
		expect(wrapper.text()).toContain("登录后可以查看和管理你的评论");
		vi.unstubAllGlobals();
	});

	it("routes an expired session to /login when a delete hits a 401 (deep-dive)", async () => {
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment()], total: 1 };
		const navigateTo = vi.fn();
		vi.stubGlobal("navigateTo", navigateTo);
		mockDeleteMyComment.mockRejectedValue({ statusCode: 401 });
		vi.stubGlobal("confirm", () => true);

		const wrapper = await mountPage();
		const deleteBtn = wrapper.findAll("button").find((b) => b.text().includes("删除"));
		await deleteBtn?.trigger("click");
		await flushPromises();

		expect(mockLogout).toHaveBeenCalledTimes(1);
		expect(navigateTo).toHaveBeenCalledWith("/login");
		// No misleading "删除失败" for a dead session — the reader is redirected.
		expect(wrapper.text()).not.toContain("删除失败");
		vi.unstubAllGlobals();
	});

	it("disables the row's delete button while its delete is in flight (deep-dive)", async () => {
		// Two rapid deletes on different rows previously shared one `deleting`
		// slot — the second row's finally re-enabled the first row's button
		// mid-request. Each row tracks its own in-flight marker now.
		isAuthenticated.value = true;
		mockData.value = { items: [makeComment(), makeComment({ id: 2 })], total: 2 };
		let resolveDelete!: (v: unknown) => void;
		mockDeleteMyComment.mockImplementation(
			() =>
				new Promise((resolve) => {
					resolveDelete = resolve;
				}),
		);
		vi.stubGlobal("confirm", () => true);

		const wrapper = await mountPage();
		const deleteBtns = wrapper.findAll("button").filter((b) => b.text().includes("删除"));
		await deleteBtns[0].trigger("click");
		await flushPromises();
		expect((deleteBtns[0].element as HTMLButtonElement).disabled).toBe(true);
		expect(deleteBtns[0].attributes("aria-busy")).toBe("true");
		// A different row's delete may still be clicked while row 1 is pending.
		expect((deleteBtns[1].element as HTMLButtonElement).disabled).toBe(false);

		resolveDelete(undefined);
		await flushPromises();
		// After the reload both rows' deletes are enabled again.
		const after = wrapper.findAll("button").filter((b) => b.text().includes("删除"));
		expect(after.every((b) => !(b.element as HTMLButtonElement).disabled)).toBe(true);
		vi.unstubAllGlobals();
	});

	describe("filter + pagination ", () => {
		it("renders the four status filter buttons", async () => {
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment()], total: 1 };
			const wrapper = await mountPage();
			// The four filters use aria-pressed (mutually exclusive buttons), not
			// a fake role="tab" that would imply unsupported arrow-key navigation.
			const tabs = wrapper.findAll("[aria-pressed]");
			expect(tabs.map((t) => t.text())).toEqual(["全部", "待审核", "已通过", "未通过"]);
		});

		it("re-fetches with the selected status and resets to page 1", async () => {
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment()], total: 1 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			// Value "approved" maps to the "已通过" tab (third), via setStatus.
			const tabs = wrapper.findAll("[aria-pressed]");
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");
			await tabs[2].trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("approved", 1, 20, "");
		});

		it("renders pagination and navigates pages when total_pages > 1", async () => {
			isAuthenticated.value = true;
			mockData.value = {
				items: Array.from({ length: 2 }, (_, i) => makeComment({ id: i + 1 })),
				total: 3,
				page: 1,
				limit: 2,
				total_pages: 2,
			};
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			await flushPromises();

			const nav = wrapper.find("nav");
			expect(nav.exists()).toBe(true);
			// navigate to page 2
			await nav.findAll("button")[1].trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 2, 20, "");
		});

		it("does not render pagination when there is a single page", async () => {
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment()], total: 1, total_pages: 1 };
			const wrapper = await mountPage();
			expect(wrapper.find("nav").exists()).toBe(false);
		});

		it("keeps the filter bar and search box mounted while a refetch is in flight", async () => {
			// Round 399: the status filter bar and keyword-search box were gated
			// on !loading, so a filter/page tap dropped focus off the search
			// input and unmounted the controls mid-interaction (same chrome
			// class the tags/categories/archive fix addressed). They
			// must stay mounted during the refetch; only the list region swaps.
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment()], total: 1 };
			const wrapper = await mountPage();
			// A filter tap begins a refetch whose response is deferred — the
			// chrome must not unmount while the list reloads.
			let release!: (v: MyCommentListResponse) => void;
			mockFetchMyComments.mockImplementationOnce(
				() => new Promise<MyCommentListResponse>((resolve) => (release = resolve)),
			);
			await wrapper.findAll("[aria-pressed]")[2].trigger("click");
			await Promise.resolve(); // let the loading flag flip before settling
			expect(wrapper.findAll("[aria-pressed]").length).toBe(4);
			expect(wrapper.find('input[type="search"]').exists()).toBe(true);
			// Release the deferred response so the suite's teardown is clean.
			release({ items: [makeComment()], total: 1 });
			await flushPromises();
		});

		it("says this filter is empty (not 'never commented') with a show-all reset ", async () => {
			// A reader with approved comments on the Pending tab got told "you
			// haven't commented yet" and steered to Browse posts — a lie that hid
			// where their content is. A filtered-empty view must name the filter
			// and offer a one-click reset to the full list.
			isAuthenticated.value = true;
			mockData.value = { items: [], total: 0, total_pages: 1 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();

			// Switch to the Pending tab → zero results.
			const pendingTab = wrapper.findAll("[aria-pressed]")[1];
			await pendingTab.trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("pending", 1, 20, "");

			// The empty branch names the filter and offers "show all", not the
			// browse-to-posts CTA.
			expect(wrapper.text()).toContain("没有待审核的评论");
			expect(wrapper.text()).toContain("查看全部评论");
			expect(wrapper.text()).not.toContain("还没有发表过评论");
			expect(wrapper.text()).not.toContain("去发表评论");

			// The show-all reset refetches the unfiltered list.
			const showAll = wrapper.findAll("button").find((b) => b.text().includes("查看全部评论"));
			await showAll?.trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");
		});

		it("offers first/last + ellipsis far-page navigation on deep history ", async () => {
			// Regression (survey #4): the previous hand-rolled 5-window showed
			// only pages 3..7 around page 5 on a 10-page history — no path to the
			// far pages. The shared paginationPages tokens now include page 1,
			// page 10 and an ellipsis so the first/last pages are one click away.
			isAuthenticated.value = true;
			mockData.value = {
				items: [],
				total: 200,
				page: 5,
				limit: 20,
				total_pages: 10,
			};
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			await flushPromises();

			const buttons = wrapper.findAll("nav button");
			const labels = buttons.map((b) => b.text());
			expect(labels[0]).toBe("1");
			expect(labels).toContain("5");
			expect(labels[labels.length - 1]).toBe("10");
			expect(labels).toContain("…");
			// The ellipsis is a non-clickable spacer, not a page link.
			const ellipsis = buttons.find((b) => b.text() === "…");
			expect(ellipsis?.attributes("disabled")).toBeDefined();

			// Clicking the far last page navigates there.
			await buttons[buttons.length - 1].trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 10, 20, "");
		});

		it("clamps back to the last valid page after deleting the only comment on it (deep-dive)", async () => {
			// Reader is on page 2 (the last page). After deleting its only
			// comment, the reload sees an empty page under a non-zero total —
			// this must clamp currentPage back to the last valid page and re-fetch
			// instead of rendering a fake "you haven't commented yet" under a
			// stale count.
			isAuthenticated.value = true;
			const page1 = {
				items: [makeComment()],
				total: 2,
				page: 1,
				limit: 20,
				total_pages: 2,
			};
			const page2 = {
				items: [makeComment({ id: 2, content: "Second comment" })],
				total: 2,
				page: 2,
				limit: 20,
				total_pages: 2,
			};
			mockFetchMyComments.mockImplementation((_status: string, page: number) =>
				Promise.resolve(page === 2 ? page2 : page1),
			);
			mockDeleteMyComment.mockResolvedValue(undefined);
			vi.stubGlobal("confirm", () => true);

			const wrapper = await mountPage(); // initial load → page 1
			const nav = wrapper.find("nav");
			expect(nav.exists()).toBe(true);
			await nav.findAll("button")[1].trigger("click"); // go to page 2
			await flushPromises();
			expect(wrapper.text()).toContain("Second comment");

			// Now the reload after delete returns the drained page 2 (empty items
			// but total still > 0 because page 1 holds comments); the clamp's
			// recursive refetch of page 1 must see the still-populated page 1.
			mockFetchMyComments.mockImplementation((_status: string, page: number) =>
				Promise.resolve(
					page === 2
						? { items: [], total: 1, page: 2, limit: 20, total_pages: 1 }
						: { ...page1, items: page1.items.slice(0, 1), total: 1 },
				),
			);
			const deleteBtn = wrapper.findAll("button").find((b) => b.text().includes("删除"));
			expect(deleteBtn).toBeDefined();
			await deleteBtn?.trigger("click");
			await flushPromises();

			// Clamped to page 1 and re-fetched: the drained page 2 was visited,
			// then the clamp's re-fetch landed back on the populated page 1.
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");
			expect(wrapper.text()).toContain("A comment");
			expect(wrapper.text()).not.toContain("还没有发表过评论");
			vi.unstubAllGlobals();
		});
	});

	describe("keyword search ", () => {
		// Fake timers drive the 300ms recall-search debounce deterministically.
		// The page clears its pending timer onUnmounted, so unmount every wrapper
		// to avoid leaking a real timer into later tests.
		// Restore the default q-aware mock: an earlier filter test installs a
		// custom mockImplementation that persists across the file (vi.clearAllMocks
		// keeps implementations), and the search tests rely on mockData.value.
		beforeEach(() => {
			mockFetchMyComments.mockImplementation(() =>
				Promise.resolve(mockData.value as MyCommentListResponse),
			);
		});
		afterEach(() => {
			vi.clearAllTimers();
			vi.useRealTimers();
		});

		async function typeSearch(wrapper: ReturnType<typeof mountPage>, text: string) {
			const input = wrapper.find('input[type="search"]');
			await input.setValue(text);
			await input.trigger("input");
			await vi.advanceTimersByTime(300);
			await flushPromises();
		}

		function searchBox(wrapper: ReturnType<typeof mountPage>) {
			return wrapper.find('input[type="search"]');
		}

		it("renders the search box for a signed-in reader", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = { items: [], total: 0 };
			const wrapper = await mountPage();
			expect(searchBox(wrapper).exists()).toBe(true);
			expect(searchBox(wrapper).attributes("placeholder")).toBe("搜索我的评论…");
			// Guests get the sign-in prompt, not a search box.
			wrapper.unmount();
			isAuthenticated.value = false;
			const guest = await mountPage();
			expect(guest.find('input[type="search"]').exists()).toBe(false);
			guest.unmount();
		});

		it("debounces typing and refetches with the q term", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment({ content: "Rust borrow checker" })], total: 1 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			// Initial load uses a blank q.
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");

			await typeSearch(wrapper, "rust");
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "rust");
			wrapper.unmount();
		});

		it("collapses fast keystrokes into a single request (300ms debounce)", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = { items: [], total: 0 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			const input = searchBox(wrapper);

			await input.setValue("r");
			await input.trigger("input");
			await input.setValue("ru");
			await input.trigger("input");
			await input.setValue("rus");
			await input.trigger("input");
			// Only the trailing term fires once the quiet window elapses.
			await vi.advanceTimersByTime(300);
			await flushPromises();
			const fetchCalls = mockFetchMyComments.mock.calls.length;
			expect(fetchCalls).toBe(2); // initial load + one debounced search
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "rus");
			wrapper.unmount();
		});

		it("a new search restarts from page 1, not a deep page", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = {
				items: [makeComment()],
				total: 2,
				page: 1,
				limit: 1,
				total_pages: 2,
			};
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();
			const nav = wrapper.find("nav");
			await nav.findAll("button")[1].trigger("click"); // page 2
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 2, 20, "");

			// A search from the deep page must reset to page 1 (the filtered
			// total is smaller, so a stale deep page would overshoot it).
			await typeSearch(wrapper, "needle");
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "needle");
			wrapper.unmount();
		});

		it("shows a searching-aware empty state with a clear-search reset", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = { items: [], total: 0, total_pages: 1 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();

			await typeSearch(wrapper, "nothing-here");
			// Neither the "never commented" copy nor the browse CTA — the search
			// names the term and offers a one-click reset shape.
			expect(wrapper.text()).toContain("没有匹配「nothing-here」的评论");
			expect(wrapper.text()).toContain("清除搜索");
			expect(wrapper.text()).not.toContain("还没有发表过评论");

			const clear = wrapper.findAll("button").find((b) => b.text().includes("清除搜索"));
			await clear?.trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");
			wrapper.unmount();
		});

		it("the box's x button clears the term and refetches the full list", async () => {
			vi.useFakeTimers();
			isAuthenticated.value = true;
			mockData.value = { items: [makeComment()], total: 1 };
			mockFetchMyComments.mockClear();
			const wrapper = await mountPage();

			await typeSearch(wrapper, "rust");
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "rust");

			// The clear (x) button is rendered only while a term is present.
			const x = wrapper.find('button[aria-label="清除搜索词"]');
			expect(x.exists()).toBe(true);
			await x.trigger("click");
			await flushPromises();
			expect(mockFetchMyComments).toHaveBeenLastCalledWith("all", 1, 20, "");
			expect(wrapper.find('button[aria-label="清除搜索词"]').exists()).toBe(false);
			wrapper.unmount();
		});
	});
});
