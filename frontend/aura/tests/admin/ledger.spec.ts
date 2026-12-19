import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const { mockGetPublicationLedger, mockBackfillPublicationLedger, state } = vi.hoisted(() => ({
	mockGetPublicationLedger: vi.fn(),
	mockBackfillPublicationLedger: vi.fn(),
	state: { enabled: true },
}));

vi.mock("~~/api/admin/publicationLedger", () => ({
	getPublicationLedger: (...args: unknown[]) => mockGetPublicationLedger(...args),
	backfillPublicationLedger: (...args: unknown[]) => mockBackfillPublicationLedger(...args),
}));

vi.stubGlobal("useRuntimeConfig", () => ({
	public: { publicationManifestEnabled: state.enabled ? "1" : "" },
}));
vi.stubGlobal("useHead", vi.fn());
vi.stubGlobal("definePageMeta", vi.fn());

import LedgerPage from "@/pages/admin/ledger.vue";

const stubs = {
	Icon: { template: '<svg class="icon-stub" />' },
};

const keyId = "ed25519:0123456789abcdef";

function entry(sequence: number, slug: string, version: number) {
	const manifestSha = (sequence === 1 ? "a" : "b").repeat(64);
	const entryHash = (sequence === 1 ? "c" : "d").repeat(64);
	return {
		schema_version: "xblog.publication-ledger-entry-envelope.v1",
		entry: {
			schema: "xblog.publication-ledger-entry.v1",
			canonicalization: "xblog-canonical-json-v1",
			sequence,
			recorded_at: `2026-12-19T12:0${sequence}:00Z`,
			event: "manifest.issued",
			post: {
				slug,
				manifest_version: version,
				manifest_sha256: manifestSha,
			},
			previous_entry_hash: sequence === 1 ? null : "c".repeat(64),
			key_id: keyId,
		},
		entry_hash: entryHash,
		signature: {
			algorithm: "Ed25519",
			key_id: keyId,
			value: "signature-value",
		},
	};
}

const empty = { schema_version: "xblog.publication-ledger.v1", entries: [] };
const populated = {
	schema_version: "xblog.publication-ledger.v1",
	entries: [entry(1, "hello-world", 1), entry(2, "second-post", 2)],
};

describe("admin publication ledger page", () => {
	beforeEach(() => {
		state.enabled = true;
		mockGetPublicationLedger.mockResolvedValue(populated);
		mockBackfillPublicationLedger.mockResolvedValue({ appended: 2, ledger_size: 2 });
	});

	afterEach(() => {
		vi.clearAllMocks();
	});

	it("shows the disabled notice without fetching when the flag is off", async () => {
		state.enabled = false;
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.text()).toContain("发布版本 Manifest 未开启");
		expect(mockGetPublicationLedger).not.toHaveBeenCalled();
	});

	it("renders the empty state and backfills existing manifests", async () => {
		mockGetPublicationLedger.mockResolvedValueOnce(empty).mockResolvedValueOnce(populated);
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("发布账本为空");

		await wrapper.find('[data-testid="ledger-backfill"]').trigger("click");
		await flushPromises();
		expect(mockBackfillPublicationLedger).toHaveBeenCalledTimes(1);
		expect(wrapper.find('[data-testid="ledger-action-notice"]').text()).toContain(
			"已回填 2 条账本记录",
		);
		expect(wrapper.findAll('[data-testid="ledger-row"]')).toHaveLength(2);
		expect(wrapper.find('[data-testid="ledger-total"]').text()).toBe("2");
	});

	it("renders ledger summary, rows, hashes and download link", async () => {
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-total"]').text()).toBe("2");
		expect(wrapper.find('[data-testid="ledger-latest-sequence"]').text()).toBe("#2");
		expect(wrapper.find('[data-testid="ledger-head-hash"]').text()).toBe("dddddddddddd…");
		expect(wrapper.find('[data-testid="ledger-download"]').attributes("href")).toBe(
			"/api/publication-manifests/ledger",
		);
		const rows = wrapper.findAll('[data-testid="ledger-row"]');
		expect(rows).toHaveLength(2);
		expect(rows[0].text()).toContain("hello-world");
		expect(rows[0].text()).toContain("v1");
		expect(rows[0].text()).toContain("aaaaaaaaaaaa…");
		expect(rows[0].text()).toContain("—");
		expect(rows[1].text()).toContain("second-post");
		expect(rows[1].text()).toContain("b".repeat(12));
		expect(rows[1].text()).toContain("c".repeat(12));
		expect(rows[1].text()).toContain(keyId);
		expect(wrapper.text()).toContain("verify_publication_manifest.py --ledger");
	});

	it("renders the localized load error and retries", async () => {
		mockGetPublicationLedger
			.mockRejectedValueOnce({ statusCode: 500 })
			.mockResolvedValueOnce(populated);
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-error"]').text()).toContain(
			"发布账本加载失败，请重试。",
		);
		await wrapper.find('[data-testid="ledger-error"] button').trigger("click");
		await flushPromises();
		expect(mockGetPublicationLedger).toHaveBeenCalledTimes(2);
		expect(wrapper.findAll('[data-testid="ledger-row"]')).toHaveLength(2);
	});

	it("surfaces backfill failures inline", async () => {
		mockGetPublicationLedger.mockResolvedValue(empty);
		mockBackfillPublicationLedger.mockRejectedValueOnce({ statusCode: 409 });
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		await wrapper.find('[data-testid="ledger-backfill"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-action-error"]').exists()).toBe(true);
	});
});
