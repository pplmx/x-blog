/**
 * Admin Content Health Page tests.
 *
 * Verifies the page awaits the typed admin API module and wires the panel's
 * refresh event to the AsyncData refresh action (single-flight).
 */
import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import { ref } from "vue";
import { mountWithSuspense } from "./helpers.ts";

const { mockUseAdminContentHealth } = vi.hoisted(() => ({
	mockUseAdminContentHealth: vi.fn(),
}));

vi.mock("~~/api/admin/content-health", () => ({
	useAdminContentHealth: mockUseAdminContentHealth,
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { apiUrl: "http://localhost:18888" },
}));
vi.stubGlobal("navigateTo", vi.fn());
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

const emptyReport = {
	summary: {
		broken_links: 0,
		missing_media: 0,
		missing_alt_text: 0,
		unreferenced_uploads: 0,
		stale_drafts: 0,
		stale_page_drafts: 0,
		invalid_redirects: 0,
		total: 0,
	},
	limits: { finding_limit: 50, stale_draft_days: 30 },
	broken_links: [],
	missing_media: [],
	missing_alt_text: [],
	unreferenced_uploads: [],
	stale_drafts: [],
	stale_page_drafts: [],
	invalid_redirects: [],
};

async function loadPage() {
	const { default: ContentHealthPage } = await import("@/pages/admin/content-health.vue");
	return ContentHealthPage;
}

describe("Admin Content Health Page", () => {
	beforeEach(() => {
		mockUseAdminContentHealth.mockReturnValue({
			data: ref(emptyReport),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn().mockResolvedValue(undefined),
		});
	});

	afterEach(() => {
		vi.restoreAllMocks();
		vi.clearAllMocks();
	});

	it("renders the report panel and refreshes the report", async () => {
		const state = {
			data: ref(emptyReport),
			pending: ref(false),
			error: ref(null),
			refresh: vi.fn().mockResolvedValue(undefined),
		};
		mockUseAdminContentHealth.mockReturnValue(state);
		const Page = await loadPage();
		const wrapper = await mountWithSuspense(Page, {
			ContentHealthPanel: {
				props: ["report", "pending", "error", "refreshing"],
				emits: ["refresh"],
				template: "<button data-refresh @click=\"$emit('refresh')\">refresh</button>",
			},
		});
		expect(wrapper.text()).toContain("refresh");
		expect(state.refresh).not.toHaveBeenCalled();
		await wrapper.find("[data-refresh]").trigger("click");
		await flushPromises();
		expect(state.refresh).toHaveBeenCalledTimes(1);
	});
});
