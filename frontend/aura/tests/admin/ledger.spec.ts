import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const {
	mockGetPublicationLedger,
	mockBackfillPublicationLedger,
	mockVerifyPublicationLedger,
	mockGetPublicationManifestCoverage,
	mockGetPublicationKeyring,
	state,
} = vi.hoisted(() => ({
	mockGetPublicationLedger: vi.fn(),
	mockBackfillPublicationLedger: vi.fn(),
	mockVerifyPublicationLedger: vi.fn(),
	mockGetPublicationManifestCoverage: vi.fn(),
	mockGetPublicationKeyring: vi.fn(),
	state: { enabled: true },
}));

vi.mock("~~/api/admin/publicationLedger", () => ({
	getPublicationLedger: (...args: unknown[]) => mockGetPublicationLedger(...args),
	backfillPublicationLedger: (...args: unknown[]) => mockBackfillPublicationLedger(...args),
	verifyPublicationLedger: (...args: unknown[]) => mockVerifyPublicationLedger(...args),
	getPublicationManifestCoverage: (...args: unknown[]) =>
		mockGetPublicationManifestCoverage(...args),
	getPublicationKeyring: (...args: unknown[]) => mockGetPublicationKeyring(...args),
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

function pageResponse(
	entries: Array<Record<string, unknown>>,
	overrides: Record<string, unknown> = {},
) {
	return {
		schema_version: "xblog.publication-ledger.v1",
		entries,
		total: entries.length,
		page: 1,
		limit: 20,
		total_pages: entries.length > 0 ? 1 : 0,
		latest: entries.at(-1) ?? null,
		...overrides,
	};
}

const empty = pageResponse([]);
const populated = pageResponse([entry(1, "hello-world", 1), entry(2, "second-post", 2)]);
const coverage = {
	schema_version: "xblog.publication-manifest-coverage.v1",
	total_published: 2,
	counts: { unsigned: 1, current: 1, changed: 0, key_changed: 0 },
	signing_key_id: keyId,
	attention: [
		{
			post_id: 42,
			slug: "unsigned-post",
			title: "Unsigned Post",
			status: "unsigned",
			latest_version: null,
		},
	],
};
const keyring = {
	schema_version: "xblog.publication-keyring.v1",
	keys: [
		{ key_id: keyId, algorithm: "Ed25519", public_key: "public-key-active" },
		{
			key_id: "ed25519:ffffffffffffffff",
			algorithm: "Ed25519",
			public_key: "public-key-historical",
		},
	],
};

describe("admin publication ledger page", () => {
	beforeEach(() => {
		state.enabled = true;
		mockGetPublicationLedger.mockResolvedValue(populated);
		mockBackfillPublicationLedger.mockResolvedValue({ appended: 2, ledger_size: 2 });
		mockVerifyPublicationLedger.mockResolvedValue({
			schema_version: "xblog.publication-ledger-verification.v1",
			valid: true,
			entries: 2,
			head_entry_hash: "d".repeat(64),
			errors: [],
		});
		mockGetPublicationManifestCoverage.mockResolvedValue(coverage);
		mockGetPublicationKeyring.mockResolvedValue(keyring);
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
		expect(mockGetPublicationManifestCoverage).not.toHaveBeenCalled();
	});

	it("renders the empty state and backfills existing manifests", async () => {
		mockGetPublicationLedger.mockResolvedValueOnce(empty).mockResolvedValueOnce(populated);
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-empty"]').exists()).toBe(true);
		expect(wrapper.text()).toContain("发布账本为空");
		expect(wrapper.find('[data-testid="ledger-checkpoint-download"]').exists()).toBe(false);

		await wrapper.find('[data-testid="ledger-backfill"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-checkpoint-download"]').attributes("href")).toBe(
			"/api/publication-manifests/ledger/latest",
		);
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
		expect(wrapper.find('[data-testid="ledger-bundle-download"]').attributes("href")).toBe(
			"/api/publication-manifests/bundle",
		);
		expect(wrapper.find('[data-testid="ledger-bundle-download"]').text()).toContain(
			"下载离线验签包",
		);
		expect(wrapper.find('[data-testid="ledger-checkpoint-download"]').attributes("href")).toBe(
			"/api/publication-manifests/ledger/latest",
		);
		expect(wrapper.find('[data-testid="ledger-checkpoint-download"]').text()).toContain(
			"下载最新检查点",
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
		expect(wrapper.find('[data-testid="ledger-verified"]').text()).toContain(
			"账本链校验通过（共 2 条）",
		);
		const coveragePanel = wrapper.find('[data-testid="ledger-coverage"]');
		expect(coveragePanel.text()).toContain("签名覆盖情况");
		expect(coveragePanel.text()).toContain("已发布文章：2 篇");
		expect(wrapper.find('[data-testid="coverage-current"]').text()).toContain("已同步：1");
		expect(wrapper.find('[data-testid="coverage-unsigned"]').text()).toContain("未签发：1");
		expect(wrapper.find('[data-testid="coverage-changed"]').text()).toContain("内容变化：0");
		expect(wrapper.find('[data-testid="coverage-key-changed"]').text()).toContain("密钥轮换：0");
		expect(wrapper.find('[data-testid="coverage-attention-item"]').text()).toContain(
			"Unsigned Post",
		);
		expect(wrapper.find('[data-testid="coverage-attention-item"]').text()).toContain("未签发");
		expect(wrapper.find('[data-testid="coverage-post-42"]').attributes("href")).toBe(
			"/admin/posts/42",
		);
	});

	it("shows the public keyring and marks the active signing key", async () => {
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		const card = wrapper.find('[data-testid="ledger-keyring"]');
		expect(card.exists()).toBe(true);
		expect(card.text()).toContain("共 2 个公钥");
		expect(card.text()).toContain(`当前签名密钥：${keyId}`);
		expect(card.text()).toContain("public-key-active");
		expect(card.text()).toContain("public-key-historical");
		expect(wrapper.findAll('[data-testid="keyring-key"]')).toHaveLength(2);
		expect(wrapper.findAll('[data-testid="keyring-active-badge"]')).toHaveLength(1);
		const download = wrapper.find('[data-testid="ledger-keyring-download"]');
		expect(download.attributes("href")).toBe("/api/publication-manifests/keyring");
	});

	it("retries loading the keyring after an error", async () => {
		mockGetPublicationKeyring.mockRejectedValueOnce({ status: 500 });
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="keyring-error"]').text()).toContain("无法加载公钥 Keyring");
		await wrapper.find('[data-testid="keyring-retry"]').trigger("click");
		await flushPromises();
		expect(wrapper.find('[data-testid="keyring-error"]').exists()).toBe(false);
		expect(wrapper.findAll('[data-testid="keyring-key"]')).toHaveLength(2);
	});

	it("paginates ledger entries while keeping the total and latest summary", async () => {
		mockGetPublicationLedger
			.mockResolvedValueOnce(
				pageResponse([entry(1, "hello-world", 1)], {
					total: 21,
					page: 1,
					total_pages: 2,
					latest: entry(21, "latest-post", 3),
				}),
			)
			.mockResolvedValueOnce(
				pageResponse([entry(21, "latest-post", 3)], {
					total: 21,
					page: 2,
					total_pages: 2,
				}),
			);
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(mockGetPublicationLedger).toHaveBeenLastCalledWith({ page: 1, limit: 20 });
		expect(wrapper.find('[data-testid="ledger-total"]').text()).toBe("21");
		expect(wrapper.find('[data-testid="ledger-latest-sequence"]').text()).toBe("#21");
		expect(wrapper.find('[data-testid="ledger-page-of"]').text()).toContain("第 1 / 2 页");
		expect(wrapper.findAll('[data-testid="ledger-row"]')).toHaveLength(1);

		await wrapper.find('[data-testid="ledger-next"]').trigger("click");
		await flushPromises();
		expect(mockGetPublicationLedger).toHaveBeenLastCalledWith({ page: 2, limit: 20 });
		expect(wrapper.find('[data-testid="ledger-page-of"]').text()).toContain("第 2 / 2 页");
		expect(wrapper.find('[data-testid="ledger-latest-sequence"]').text()).toBe("#21");
		expect(wrapper.find('[data-testid="ledger-prev"]').attributes("disabled")).toBeUndefined();
		expect(wrapper.find('[data-testid="ledger-next"]').attributes("disabled")).toBeDefined();
	});

	it("shows chain verification errors when the ledger is tampered", async () => {
		mockVerifyPublicationLedger.mockResolvedValueOnce({
			schema_version: "xblog.publication-ledger-verification.v1",
			valid: false,
			entries: 2,
			head_entry_hash: "d".repeat(64),
			errors: [
				{ sequence: 2, code: "signature", message: "Ed25519 signature verification failed" },
			],
		});
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		const invalid = wrapper.find('[data-testid="ledger-invalid"]');
		expect(invalid.exists()).toBe(true);
		expect(invalid.text()).toContain("账本链校验失败（1 个错误）");
		expect(invalid.text()).toContain("#2 signature: Ed25519 signature verification failed");
	});

	it("surfaces verification request failures without hiding the ledger", async () => {
		mockVerifyPublicationLedger.mockRejectedValueOnce({ statusCode: 500 });
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="ledger-verify-error"]').text()).toContain(
			"无法校验发布账本链",
		);
		expect(wrapper.findAll('[data-testid="ledger-row"]')).toHaveLength(2);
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

	it("retries coverage failures and shows the all-current notice", async () => {
		mockGetPublicationManifestCoverage
			.mockRejectedValueOnce({ statusCode: 500 })
			.mockResolvedValueOnce({
				...coverage,
				counts: { unsigned: 0, current: 2, changed: 0, key_changed: 0 },
				attention: [],
			});
		const wrapper = mount(LedgerPage, { global: { stubs } });
		await flushPromises();
		expect(wrapper.find('[data-testid="coverage-error"]').text()).toContain(
			"无法检查 Manifest 覆盖情况",
		);
		await wrapper.find('[data-testid="coverage-retry"]').trigger("click");
		await flushPromises();
		expect(mockGetPublicationManifestCoverage).toHaveBeenCalledTimes(2);
		expect(wrapper.find('[data-testid="coverage-all-current"]').text()).toContain(
			"全部已发布文章均与最新签名 Manifest 一致",
		);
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
