import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";

import SearchSavedSearches from "~~/components/SearchSavedSearches.vue";
import { mockUseLang } from "../helpers/useLangMock";

const isAuthenticated = ref(true);
const mockGet = vi.fn();
const mockCreate = vi.fn();
const mockSetNotify = vi.fn();
const mockDelete = vi.fn();
const mockNavigateTo = vi.fn();
const mockScrollTop = vi.fn();

vi.mock("~~/composables/useReaderAuth", () => ({
	useReaderAuth: () => ({ isAuthenticated }),
}));
vi.mock("~~/composables/scrollToTop", () => ({
	scrollToPageTop: () => mockScrollTop(),
}));
vi.mock("~~/api/reader/savedSearches", () => ({
	getReaderSavedSearches: (...args: unknown[]) => mockGet(...args),
	createReaderSavedSearch: (...args: unknown[]) => mockCreate(...args),
	setReaderSavedSearchNotify: (...args: unknown[]) => mockSetNotify(...args),
	deleteReaderSavedSearch: (...args: unknown[]) => mockDelete(...args),
}));
vi.mock("~~/composables/useLang", () => ({
	useLang: () => mockUseLang(),
}));

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
};

const saved = (id: number, name: string, notify = true) => ({
	id,
	name,
	q: "quantum",
	category: "Physics",
	tag: null,
	series: null,
	author_id: null,
	language: "en",
	sort: "newest",
	date_from: null,
	date_to: null,
	notify,
	created_at: "2026-12-23T00:00:00",
});

let activeWrapper: ReturnType<typeof mount> | null = null;

function mountBar(props = {}) {
	activeWrapper = mount(SearchSavedSearches, {
		props: {
			canSave: true,
			current: {
				q: "quantum",
				category: "Physics",
				author_id: 7,
				language: "en" as const,
				sort: "newest" as const,
			},
			...props,
		},
		global: { stubs },
	});
	return activeWrapper;
}

beforeEach(() => {
	isAuthenticated.value = true;
	mockGet.mockReset().mockResolvedValue({ items: [saved(1, "Quantum posts")], total: 1 });
	mockCreate.mockReset().mockResolvedValue(saved(2, "New search"));
	mockSetNotify
		.mockReset()
		.mockImplementation(async (id: number, notify: boolean) => saved(id, "Quantum posts", notify));
	mockDelete.mockReset().mockResolvedValue(null);
	mockNavigateTo.mockReset();
	mockScrollTop.mockReset();
	vi.stubGlobal("navigateTo", mockNavigateTo);
	(window as unknown as { prompt: () => string | null }).prompt = vi.fn(() => null);
	(window as unknown as { confirm: () => boolean }).confirm = vi.fn(() => true);
});

afterEach(() => {
	activeWrapper?.unmount();
	activeWrapper = null;
	vi.unstubAllGlobals();
});

describe("SearchSavedSearches", () => {
	it("stays hidden for guests without fetching", async () => {
		isAuthenticated.value = false;
		const wrapper = mountBar();
		await flushPromises();
		expect(wrapper.find('[data-testid="saved-searches"]').exists()).toBe(false);
		expect(mockGet).not.toHaveBeenCalled();
	});

	it("loads and renders saved searches for signed-in readers", async () => {
		const wrapper = mountBar();
		await flushPromises();
		expect(mockGet).toHaveBeenCalledTimes(1);
		expect(wrapper.find('[data-testid="saved-searches"]').exists()).toBe(true);
		expect(wrapper.find('[data-testid="saved-search-open"]').text()).toBe("Quantum posts");
		expect(wrapper.find('[data-testid="saved-search-notify"]').attributes("aria-pressed")).toBe(
			"true",
		);
		const rss = new URL(
			wrapper.find('[data-testid="saved-search-rss"]').attributes("href") ?? "",
			"https://example.com",
		);
		expect(rss.pathname).toBe("/rss/search.xml");
		expect(rss.searchParams.get("q")).toBe("quantum");
		expect(rss.searchParams.get("category")).toBe("Physics");
		expect(rss.searchParams.get("language")).toBe("en");
		expect(rss.searchParams.get("sort")).toBe("newest");
		const json = new URL(
			wrapper.find('[data-testid="saved-search-json"]').attributes("href") ?? "",
			"https://example.com",
		);
		expect(json.pathname).toBe("/rss/search.json");
		expect(json.searchParams.get("q")).toBe("quantum");
	});

	it("restores every saved filter when a chip is clicked", async () => {
		const wrapper = mountBar();
		await flushPromises();
		await wrapper.find('[data-testid="saved-search-open"]').trigger("click");
		expect(mockNavigateTo).toHaveBeenCalledWith({
			query: {
				q: "quantum",
				page: "1",
				category: "Physics",
				lang: "en",
				sort: "newest",
			},
		});
		expect(mockScrollTop).toHaveBeenCalled();
	});

	it("saves the current search under a prompted name and reloads", async () => {
		(window as unknown as { prompt: () => string | null }).prompt = vi.fn(() => " My search ");
		const wrapper = mountBar();
		await flushPromises();
		mockGet.mockClear();
		await wrapper.find('[data-testid="saved-search-save"]').trigger("click");
		await flushPromises();

		expect(mockCreate).toHaveBeenCalledWith({
			name: "My search",
			q: "quantum",
			category: "Physics",
			tag: null,
			series: null,
			author_id: 7,
			language: "en",
			sort: "newest",
			date_from: null,
			date_to: null,
			notify: true,
		});
		expect(mockGet).toHaveBeenCalledTimes(1);
	});

	it("does not create when the name prompt is cancelled", async () => {
		const wrapper = mountBar();
		await flushPromises();
		await wrapper.find('[data-testid="saved-search-save"]').trigger("click");
		expect(mockCreate).not.toHaveBeenCalled();
	});

	it("toggles new-post alerts for a saved search", async () => {
		const wrapper = mountBar();
		await flushPromises();
		await wrapper.find('[data-testid="saved-search-notify"]').trigger("click");
		await flushPromises();
		expect(mockSetNotify).toHaveBeenCalledWith(1, false);
		expect(wrapper.find('[data-testid="saved-search-notify"]').attributes("aria-pressed")).toBe(
			"false",
		);
	});

	it("deletes a saved search after confirmation and removes its chip", async () => {
		const wrapper = mountBar();
		await flushPromises();
		await wrapper.find('[data-testid="saved-search-delete"]').trigger("click");
		await flushPromises();
		expect(mockDelete).toHaveBeenCalledWith(1);
		expect(wrapper.find('[data-testid="saved-search-open"]').exists()).toBe(false);
	});

	it("shows a load error with a retry button", async () => {
		mockGet.mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce({
			items: [saved(3, "Recovered")],
			total: 1,
		});
		const wrapper = mountBar();
		await flushPromises();
		expect(wrapper.text()).toContain("search.saved.failed");
		await wrapper.find('[data-testid="saved-search-retry"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="saved-search-open"]').text()).toBe("Recovered");
	});

	it("hides the save button when the query is not saveable", async () => {
		const wrapper = mountBar({ canSave: false, current: null });
		await flushPromises();
		expect(wrapper.find('[data-testid="saved-search-save"]').exists()).toBe(false);
	});

	it("offers OPML export for saved searches", async () => {
		const wrapper = mountBar();
		await flushPromises();
		const button = wrapper.find('[data-testid="saved-search-export-opml"]');
		expect(button.exists()).toBe(true);
		expect(button.text()).toContain("search.saved.exportOpml");
	});
});
