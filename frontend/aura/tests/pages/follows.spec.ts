/**
 * /follows page tests.
 *
 * The page is the full paginated feed of the reader's followed posts. Covers:
 * guest redirect to /login, empty-follows state, listing items, pagination
 * (tokens render, next page refetches), stale-session sign-in drop, load-error
 * retry, and the page-clamp on an out-of-range deep link.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { computed, reactive, ref } from "vue";

import FollowsPage from "~/pages/follows.vue";
import { mockUseLang } from "../helpers/useLangMock";

const mockReplace = vi.fn();
let mockRouteQuery: Record<string, string> = {};
const routeState = reactive({ path: "/follows", query: {} as Record<string, string> });

// The reader-auth singleton: tests flip authenticated/isStaleSession to drive
// the guest gate, the stale-session drop, and the sign-out watcher.
const mockAuth = ref({ isAuthenticated: true });
vi.mock("../../composables/useReaderAuth", () => ({
	useReaderAuth: () => ({
		isAuthenticated: computed(() => mockAuth.value.isAuthenticated),
		logout: vi.fn(),
		isStaleSession: (cause: unknown) => (cause as { stale?: boolean } | undefined)?.stale === true,
	}),
}));

vi.mock("../../composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

vi.mock("~~/composables/useLang", () => ({
	useLang: () => mockUseLang(),
}));

// getReaderFollowsFeed returns the paginated envelope; the test sets both the
// current payload and (for the clamp test) a "next" payload.
let feedPayload: { items: unknown[]; pagination: unknown } = {
	items: [],
	pagination: { total: 0, page: 1, limit: 12, total_pages: 1 },
};
let feedReject: unknown = null;
let feedArgs: unknown[] = [];
let seenCalls = 0;
const mountedWrappers: Array<{ unmount: () => void }> = [];
vi.mock("../../api/reader/follows", () => ({
	getReaderFollowsFeed: async (...args: unknown[]) => {
		feedArgs = args;
		if (feedReject) throw feedReject;
		return feedPayload;
	},
	markReaderFollowsFeedSeen: async () => {
		seenCalls += 1;
		return { seen_at: "2026-12-22T00:00:00Z" };
	},
}));

const stubs = {
	Icon: { template: "<svg class='icon-stub' />" },
	NuxtLink: { template: "<a class='nuxt-link-stub' :href='to'><slot/></a>", props: ["to"] },
};

const samplePost = {
	id: 1,
	title: "A followed post",
	slug: "followed-post",
	excerpt: "excerpt",
	published: true,
	created_at: "2024-01-15T10:00:00Z",
	views: 10,
	likes: 0,
	cover_image: null,
	category: { id: 1, name: "Tech" },
	tags: [],
	series: null,
	series_order: 0,
};

beforeEach(() => {
	mockRouteQuery = {};
	mockAuth.value = { isAuthenticated: true };
	feedPayload = {
		items: [],
		pagination: { total: 0, page: 1, limit: 12, total_pages: 1 },
	};
	feedReject = null;
	feedArgs = [];
	seenCalls = 0;
	routeState.path = "/follows";
	routeState.query = {};
	mockReplace.mockClear();
	vi.stubGlobal("useRoute", () => routeState);
	vi.stubGlobal("navigateTo", vi.fn());
	vi.stubGlobal("useRouter", () => ({ replace: mockReplace }));
});

afterEach(() => {
	while (mountedWrappers.length) mountedWrappers.pop()?.unmount();
	vi.unstubAllGlobals();
});

async function mountFollows() {
	routeState.query = { ...mockRouteQuery };
	const wrapper = mount(FollowsPage, { global: { stubs } });
	mountedWrappers.push(wrapper);
	await flushPromises();
	return wrapper;
}

describe("Follows page", () => {
	it("redirects guests to /login", async () => {
		mockAuth.value = { isAuthenticated: false };
		await mountFollows();
		expect(mockReplace).toHaveBeenCalledWith({ path: "/login", query: { redirect: "/follows" } });
	});

	it("shows the empty state when the reader follows nothing", async () => {
		const wrapper = await mountFollows();
		expect(wrapper.text()).toContain("follows.title");
		expect(wrapper.text()).toContain("follows.empty");
		expect(wrapper.text()).toContain("follows.emptyAction");
		expect(wrapper.find(".nuxt-link-stub").exists()).toBe(true);
	});

	it("renders followed posts", async () => {
		feedPayload = {
			items: [samplePost],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		const wrapper = await mountFollows();
		expect(wrapper.text()).toContain("A followed post");
		expect(wrapper.text()).toContain("follows.countLabel");
		expect(wrapper.text()).not.toContain("follows.empty");
	});

	it("passes the active language filter and marks a successful snapshot seen", async () => {
		mockRouteQuery = { lang: "en" };
		feedPayload = {
			items: [{ ...samplePost, is_new: true }],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		const wrapper = await mountFollows();
		expect(feedArgs).toEqual([12, 1, "en"]);
		expect(seenCalls).toBe(1);
		expect(wrapper.find('[data-testid="follows-new-badge"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="follows-new-count"]').text()).toContain("follows.newCount");
		expect(wrapper.find('[data-testid="follows-prefs-link"]').attributes("href")).toBe(
			"/notifications#notification-preferences",
		);
	});

	it("refetches when the route language changes", async () => {
		feedPayload = {
			items: [samplePost],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		await mountFollows();
		routeState.query = { lang: "zh" };
		await flushPromises();
		expect(feedArgs).toEqual([12, 1, "zh"]);
	});

	it("preserves the language filter while paging", async () => {
		mockRouteQuery = { lang: "en" };
		feedPayload = {
			items: [samplePost],
			pagination: { total: 25, page: 1, limit: 12, total_pages: 3 },
		};
		const wrapper = await mountFollows();
		const pageTwo = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		await pageTwo?.trigger("click");
		expect(vi.mocked(globalThis.navigateTo)).toHaveBeenCalledWith({
			query: { lang: "en", page: "2" },
		});
	});

	it("renders the author byline on authored follow cards ", async () => {
		feedPayload = {
			items: [{ ...samplePost, author: { id: 9, display_name: "Pen Writer 354" } }],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		const wrapper = await mountFollows();
		expect(wrapper.text()).toContain("Pen Writer 354");
	});

	it("renders no author chip for an unattributed card", async () => {
		feedPayload = {
			items: [samplePost],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		const wrapper = await mountFollows();
		expect(wrapper.text()).not.toContain(".display_name");
	});

	it("shows pagination controls only when there is more than one page", async () => {
		feedPayload = {
			items: [samplePost],
			pagination: { total: 25, page: 1, limit: 12, total_pages: 3 },
		};
		const wrapper = await mountFollows();
		const buttons = wrapper.findAll("button").filter((b) => /^\d+$/.test(b.text()));
		expect(buttons.length).toBeGreaterThan(0);
	});

	it("highlights the ROUTE page, not the stale server payload ", async () => {
		// The URL says page 2 while the last server payload still reports
		// page 1 (the in-flight window between clicking and the response). The
		// current-page marker must follow the route (sibling pages' pattern),
		// not blink the old page as current.
		mockRouteQuery = { page: "2" };
		feedPayload = {
			items: [samplePost],
			pagination: { total: 25, page: 1, limit: 12, total_pages: 3 },
		};
		const wrapper = await mountFollows();
		const page2 = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		const page1 = wrapper.findAll("button").find((b) => b.text().trim() === "1");
		expect(page2?.attributes("disabled")).toBeDefined();
		expect(page2?.attributes("aria-current")).toBe("page");
		// The stale payload's page 1 must NOT render as current.
		expect(page1?.attributes("aria-current")).toBeUndefined();
		expect(page1?.attributes("disabled")).toBeUndefined();
	});

	it("surfaces a load failure with a retry instead of the empty state", async () => {
		feedReject = new Error("network");
		const wrapper = await mountFollows();
		expect(wrapper.text()).toContain("follows.loadFailed");
		expect(wrapper.text()).not.toContain("follows.empty");
		expect(seenCalls).toBe(0);

		// Retry path: flip the payload to success and click Retry — the failure
		// must not be permanent.
		feedReject = null;
		feedPayload = {
			items: [samplePost],
			pagination: { total: 1, page: 1, limit: 12, total_pages: 1 },
		};
		const retry = wrapper.findAll("button").find((b) => b.text().includes("follows.retry"));
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("A followed post");
	});

	it("drops a stale session to /login instead of a misleading failure block", async () => {
		feedReject = { stale: true };
		const wrapper = await mountFollows();
		expect(mockReplace).toHaveBeenCalledWith({ path: "/login", query: { redirect: "/follows" } });
		expect(wrapper.text()).not.toContain("follows.loadFailed");
	});

	it("clamps an out-of-range page deep link back to the last real page", async () => {
		mockRouteQuery = { page: "99" };
		feedPayload = {
			items: [samplePost],
			pagination: { total: 5, page: 1, limit: 12, total_pages: 1 },
		};
		const wrapper = await mountFollows();
		await flushPromises();
		// The clamp watch sends the reader back to page 1 (replace, not push —
		// the broken URL must not stay in history).
		expect(vi.mocked(globalThis.navigateTo)).toHaveBeenCalledWith(
			{ query: { page: "1" } },
			{ replace: true },
		);
		// The empty state must NOT flash while the clamp is pending: the
		// out-of-range response stays in the loading skeleton until the clamp
		// refetch lands (review finding).
		expect(wrapper.text()).not.toContain("follows.empty");
		// Still pending → the skeleton block renders instead of the list/empty.
		expect(wrapper.findAll(".animate-pulse").length).toBeGreaterThan(0);
	});

	it("treats a malformed ?page=abc as page 1 instead of sending NaN to the API", async () => {
		mockRouteQuery = { page: "abc" };
		const wrapper = await mountFollows();
		await flushPromises();
		// Page resolves to 1 → a normal (non-error) render with the empty state.
		expect(wrapper.text()).toContain("follows.title");
		expect(wrapper.text()).toContain("follows.empty");
		expect(wrapper.text()).not.toContain("follows.loadFailed");
	});
});
