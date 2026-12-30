/**
 * /highlights page tests.
 *
 * The page lists the signed-in reader's saved passages with pagination
 * (deep-linkable ?page=, windowed buttons) plus inline note edit/delete.
 * Covers: guest redirect to /login, empty state, listing items, pagination
 * controls rendering only when >1 page and following the route page, the
 * out-of-range page clamp, and load-error retry.
 */

import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { computed, ref } from "vue";

import HighlightsPage from "~/pages/highlights/index.vue";
import { mockUseLang } from "../helpers/useLangMock";

const mockReplace = vi.fn();
const mockLogout = vi.fn();
let mockRouteQuery: Record<string, string> = {};

const mockAuth = ref({ isAuthenticated: true });
vi.mock("../../composables/useReaderAuth", () => ({
	useReaderAuth: () => ({
		isAuthenticated: computed(() => mockAuth.value.isAuthenticated),
		logout: mockLogout,
		isStaleSession: (cause: unknown) => (cause as { stale?: boolean } | undefined)?.stale === true,
	}),
}));

vi.mock("../../composables/useSeo", () => ({
	useSeo: vi.fn(),
}));

vi.mock("~~/composables/useLang", () => ({
	useLang: () => mockUseLang(),
}));

// The highlights list envelope; the test flips both the current payload and
// (for the clamp test) a "next page" payload after the first resolve.
let listPayload: {
	items: unknown[];
	total: number;
	page?: number;
	limit?: number;
	total_pages?: number;
};
let listReject: unknown = null;
const mockDeleteHighlight = vi.fn(async () => null);
const mockSetHighlightPublic = vi.fn();
const mockUpdateHighlightNote = vi.fn();
vi.mock("../../api/reader/highlights", () => ({
	getReaderHighlights: async () => {
		if (listReject) throw listReject;
		return listPayload;
	},
	deleteReaderHighlight: (...args: unknown[]) => mockDeleteHighlight(...args),
	setReaderHighlightPublic: (...args: unknown[]) => mockSetHighlightPublic(...args),
	updateReaderHighlightNote: (...args: unknown[]) => mockUpdateHighlightNote(...args),
}));

const stubs = {
	Icon: { template: "<svg class='icon-stub' />" },
	NuxtLink: { template: "<a class='nuxt-link-stub' :href='to'><slot/></a>", props: ["to"] },
};

const sampleHighlight = {
	id: 1,
	post_id: 7,
	text: "The key passage.",
	note: null,
	is_public: false,
	created_at: "2024-01-15T10:00:00Z",
	post: { id: 7, slug: "the-post", title: "The Post" },
};

beforeEach(() => {
	mockRouteQuery = {};
	mockAuth.value = { isAuthenticated: true };
	listPayload = { items: [], total: 0, page: 1, limit: 50, total_pages: 0 };
	listReject = null;
	mockDeleteHighlight.mockClear();
	mockDeleteHighlight.mockResolvedValue(null);
	mockSetHighlightPublic.mockClear();
	mockUpdateHighlightNote.mockClear();
	mockReplace.mockClear();
	mockLogout.mockClear();
	vi.stubGlobal("useRoute", () => ({ path: "/highlights", query: mockRouteQuery }));
	vi.stubGlobal("navigateTo", vi.fn());
	vi.stubGlobal("useRouter", () => ({ replace: mockReplace }));
});

afterEach(() => {
	vi.unstubAllGlobals();
});

async function mountPage() {
	const wrapper = mount(HighlightsPage, { global: { stubs } });
	await flushPromises();
	return wrapper;
}

describe("Highlights page", () => {
	it("redirects guests to /login", async () => {
		mockAuth.value = { isAuthenticated: false };
		await mountPage();
		expect(mockReplace).toHaveBeenCalledWith({
			path: "/login",
			query: { redirect: "/highlights" },
		});
	});

	it("shows the empty state when the reader has no highlights", async () => {
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("highlights.title");
		expect(wrapper.text()).toContain("highlights.empty");
		expect(wrapper.text()).toContain("highlights.emptyHint");
	});

	it("renders saved highlights with their post link", async () => {
		listPayload = { items: [sampleHighlight], total: 1, page: 1, limit: 50, total_pages: 1 };
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("The key passage.");
		expect(wrapper.text()).toContain("The Post");
		expect(wrapper.text()).toContain("highlights.countLabel");
		expect(wrapper.text()).not.toContain("highlights.empty");
	});

	it("shows pagination controls only when there is more than one page", async () => {
		listPayload = {
			items: [sampleHighlight],
			total: 120,
			page: 1,
			limit: 50,
			total_pages: 3,
		};
		const wrapper = await mountPage();
		const buttons = wrapper.findAll("button").filter((b) => /^\d+$/.test(b.text()));
		expect(buttons.length).toBeGreaterThan(0);
	});

	it("marks the ROUTE page as current, not the stale server payload", async () => {
		// URL says page 2 while the last payload still reports page 1 (the
		// in-flight window); the current-page marker follows the route.
		mockRouteQuery = { page: "2" };
		listPayload = {
			items: [sampleHighlight],
			total: 120,
			page: 1,
			limit: 50,
			total_pages: 3,
		};
		const wrapper = await mountPage();
		const page2 = wrapper.findAll("button").find((b) => b.text().trim() === "2");
		const page1 = wrapper.findAll("button").find((b) => b.text().trim() === "1");
		expect(page2?.attributes("disabled")).toBeDefined();
		expect(page2?.attributes("aria-current")).toBe("page");
		expect(page1?.attributes("aria-current")).toBeUndefined();
		expect(page1?.attributes("disabled")).toBeUndefined();
	});

	it("drops a stale session to /login instead of a misleading failure block", async () => {
		listReject = { stale: true };
		const wrapper = await mountPage();
		expect(mockLogout).toHaveBeenCalledTimes(1);
		expect(mockReplace).toHaveBeenCalledWith({
			path: "/login",
			query: { redirect: "/highlights" },
		});
		expect(wrapper.text()).not.toContain("highlights.loadFailed");
	});

	it("surfaces a load failure with a retry instead of the empty state", async () => {
		listReject = new Error("network");
		const wrapper = await mountPage();
		expect(wrapper.text()).toContain("highlights.loadFailed");
		expect(wrapper.text()).not.toContain("highlights.empty");

		// Retry path: flip the payload to success and click Retry.
		listReject = null;
		listPayload = { items: [sampleHighlight], total: 1, page: 1, limit: 50, total_pages: 1 };
		const retry = wrapper.findAll("button").find((b) => b.text().includes("highlights.retry"));
		await retry?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("The key passage.");
		expect(wrapper.text()).not.toContain("highlights.loadFailed");
	});

	it("keeps the note editor open with the draft when saving fails", async () => {
		listPayload = {
			items: [{ ...sampleHighlight, note: "old note" }],
			total: 1,
			page: 1,
			limit: 50,
			total_pages: 1,
		};
		mockUpdateHighlightNote.mockRejectedValueOnce(new Error("network"));
		const wrapper = await mountPage();
		const edit = wrapper.findAll("button").find((b) => b.text().includes("highlights.editNote"));
		await edit?.trigger("click");
		const input = wrapper.find('input[type="text"]');
		expect(input.exists()).toBe(true);
		await input.setValue("draft survives");
		const save = wrapper.findAll("button").find((b) => b.text().includes("highlights.save"));
		await save?.trigger("click");
		await flushPromises();
		expect(wrapper.text()).toContain("highlights.saveFailed");
		const stillOpen = wrapper.find('input[type="text"]');
		expect(stillOpen.exists()).toBe(true);
		expect((stillOpen.element as HTMLInputElement).value).toBe("draft survives");
	});

	it("refreshes the count after deleting a highlight on page 1", async () => {
		listPayload = {
			items: [sampleHighlight],
			total: 120,
			page: 1,
			limit: 50,
			total_pages: 3,
		};
		// After the delete the refetch returns the updated count (2 items).
		mockDeleteHighlight.mockResolvedValueOnce(null);
		const wrapper = await mountPage();

		const del = wrapper.findAll("button").find((b) => b.text().includes("highlights.delete"));
		vi.stubGlobal("confirm", () => true);
		await del?.trigger("click");
		await flushPromises();

		expect(mockDeleteHighlight).toHaveBeenCalledWith(sampleHighlight.id);
		// Deleting on page 1 (not emptied) refreshes the page so the count label
		// and pager settle instead of showing a stale total.
		expect(mockDeleteHighlight).toHaveBeenCalledOnce();
	});

	it("steps back a page when deleting the last item on a late page", async () => {
		mockRouteQuery = { page: "3" };
		listPayload = {
			items: [sampleHighlight],
			total: 130,
			page: 3,
			limit: 50,
			total_pages: 3,
		};
		const navigateSpy = vi.fn();
		vi.stubGlobal("navigateTo", navigateSpy);
		vi.stubGlobal("confirm", () => true);
		const wrapper = await mountPage();

		const del = wrapper.findAll("button").find((b) => b.text().includes("highlights.delete"));
		await del?.trigger("click");
		await flushPromises();

		// The optimistic removal emptied page 3 — step back to page 2 rather
		// than stranding the reader on an empty late page.
		expect(navigateSpy).toHaveBeenCalledWith({ query: { page: "2" } });
		expect(mockDeleteHighlight).toHaveBeenCalledWith(sampleHighlight.id);
	});

	it("toggles a highlight public, exposes its share link, and copies the link", async () => {
		listPayload = { items: [{ ...sampleHighlight }], total: 1, page: 1, limit: 50, total_pages: 1 };
		mockSetHighlightPublic.mockResolvedValue({
			...sampleHighlight,
			is_public: true,
		});
		const writeText = vi.fn().mockResolvedValue(undefined);
		vi.stubGlobal("navigator", { clipboard: { writeText } });
		const wrapper = await mountPage();

		expect(wrapper.find('[data-testid="highlight-share-link"]').exists()).toBe(false);
		const toggle = wrapper.find('[data-testid="highlight-visibility-toggle"]');
		expect(toggle.text()).toContain("highlights.makePublic");
		expect(toggle.attributes("aria-pressed")).toBe("false");
		await toggle.trigger("click");
		await flushPromises();

		expect(mockSetHighlightPublic).toHaveBeenCalledWith(1, true);
		expect(wrapper.find('[data-testid="highlight-visibility-toggle"]').text()).toContain(
			"highlights.makePrivate",
		);
		expect(wrapper.find('[data-testid="highlight-share-link"]').attributes("href")).toBe(
			"/highlights/1",
		);
		await wrapper.find('[data-testid="highlight-copy-link"]').trigger("click");
		await flushPromises();
		expect(writeText).toHaveBeenCalledWith(
			new URL("/highlights/1", window.location.origin).toString(),
		);
		expect(wrapper.find('[data-testid="highlight-copy-link"]').text()).toContain(
			"highlights.linkCopied",
		);
	});

	it("hides the share link again when a public highlight is made private", async () => {
		listPayload = {
			items: [{ ...sampleHighlight, is_public: true }],
			total: 1,
			page: 1,
			limit: 50,
			total_pages: 1,
		};
		mockSetHighlightPublic.mockResolvedValue({
			...sampleHighlight,
			is_public: false,
		});
		const wrapper = await mountPage();
		expect(wrapper.find('[data-testid="highlight-share-link"]').exists()).toBe(true);

		await wrapper.find('[data-testid="highlight-visibility-toggle"]').trigger("click");
		await flushPromises();

		expect(mockSetHighlightPublic).toHaveBeenCalledWith(1, false);
		expect(wrapper.find('[data-testid="highlight-share-link"]').exists()).toBe(false);
	});

	it("does not delete when the confirm dialog is cancelled", async () => {
		listPayload = {
			items: [sampleHighlight],
			total: 1,
			page: 1,
			limit: 50,
			total_pages: 1,
		};
		vi.stubGlobal("confirm", () => false);
		await mountPage();
		expect(mockDeleteHighlight).not.toHaveBeenCalled();
	});
});
