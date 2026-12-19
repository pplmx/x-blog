<script setup lang="ts">
import type {
	PublicationKeyringResponse,
	PublicationLedgerEntryEnvelope,
	PublicationLedgerPageResponse,
	PublicationLedgerVerificationResponse,
	PublicationManifestCoverageResponse,
} from "~~/api/admin/publicationLedger";
import {
	backfillPublicationLedger,
	getPublicationKeyring,
	getPublicationLedger,
	getPublicationManifestCoverage,
	verifyPublicationLedger,
} from "~~/api/admin/publicationLedger";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";
import { experimentEnabled } from "~~/utils/experiments";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
useHead({ title: computed(() => t("admin.ledger.seoTitle")) });

const runtime = useRuntimeConfig();
const enabled = experimentEnabled(
	(runtime.public as Record<string, unknown>).publicationManifestEnabled,
);

interface LedgerRow {
	sequence: number;
	recordedAt: string;
	slug: string;
	manifestVersion: number;
	manifestSha256: string;
	entryHash: string;
	previousHash: string;
	keyId: string;
}

function toRow(item: PublicationLedgerEntryEnvelope): LedgerRow {
	const entry = item.entry as Record<string, unknown>;
	const post = (entry.post ?? {}) as Record<string, unknown>;
	return {
		sequence: typeof entry.sequence === "number" ? entry.sequence : 0,
		recordedAt: typeof entry.recorded_at === "string" ? entry.recorded_at : "",
		slug: typeof post.slug === "string" ? post.slug : "",
		manifestVersion: typeof post.manifest_version === "number" ? post.manifest_version : 0,
		manifestSha256: typeof post.manifest_sha256 === "string" ? post.manifest_sha256 : "",
		entryHash: item.entry_hash,
		previousHash: typeof entry.previous_entry_hash === "string" ? entry.previous_entry_hash : "",
		keyId: item.signature.key_id,
	};
}

const PAGE_SIZE = 20;
const currentPage = ref(1);
const data = ref<PublicationLedgerPageResponse | null>(null);
const loading = ref(true);
const error = ref<string | null>(null);
const actionError = ref<string | null>(null);
const actionNotice = ref<string | null>(null);
const backfillBusy = ref(false);
const verification = ref<PublicationLedgerVerificationResponse | null>(null);
const verifying = ref(false);
const verificationError = ref<string | null>(null);
const coverage = ref<PublicationManifestCoverageResponse | null>(null);
const coverageLoading = ref(false);
const coverageError = ref<string | null>(null);
const keyring = ref<PublicationKeyringResponse | null>(null);
const keyringLoading = ref(false);
const keyringError = ref<string | null>(null);
let loadSeq = 0;

const rows = computed<LedgerRow[]>(() => (data.value?.entries ?? []).map(toRow));
const total = computed(() => data.value?.total ?? 0);
const totalPages = computed(() => data.value?.total_pages ?? 0);
const latestRow = computed<LedgerRow | null>(() =>
	data.value?.latest ? toRow(data.value.latest) : null,
);
const coverageAttention = computed(() => coverage.value?.attention ?? []);
const activeSigningKeyId = computed(() => coverage.value?.signing_key_id ?? null);

function isNotFound(err: unknown): boolean {
	const status =
		(err as { statusCode?: unknown; status?: unknown } | undefined)?.statusCode ??
		(err as { status?: unknown } | undefined)?.status;
	return status === 404;
}

async function loadVerification() {
	if (!enabled) return;
	verifying.value = true;
	verificationError.value = null;
	try {
		verification.value = await verifyPublicationLedger();
	} catch (err) {
		verification.value = null;
		verificationError.value = apiErrorMessage(err, t("admin.ledger.verifyFailed"));
	} finally {
		verifying.value = false;
	}
}

async function loadCoverage() {
	if (!enabled) return;
	coverageLoading.value = true;
	coverageError.value = null;
	try {
		coverage.value = await getPublicationManifestCoverage();
	} catch (err) {
		coverage.value = null;
		coverageError.value = apiErrorMessage(err, t("admin.ledger.coverageFailed"));
	} finally {
		coverageLoading.value = false;
	}
}

async function loadKeyring() {
	if (!enabled) return;
	keyringLoading.value = true;
	keyringError.value = null;
	try {
		keyring.value = await getPublicationKeyring();
	} catch (err) {
		keyring.value = null;
		keyringError.value = apiErrorMessage(err, t("admin.ledger.keyringFailed"));
	} finally {
		keyringLoading.value = false;
	}
}

async function loadLedger(page = currentPage.value) {
	if (!enabled) {
		loading.value = false;
		return;
	}
	const seq = ++loadSeq;
	loading.value = true;
	try {
		const result = await getPublicationLedger({ page, limit: PAGE_SIZE });
		if (seq !== loadSeq) return;
		if (result.total_pages > 0 && page > result.total_pages) {
			currentPage.value = result.total_pages;
			await loadLedger(result.total_pages);
			return;
		}
		if (result.total_pages === 0) currentPage.value = 1;
		else currentPage.value = page;
		data.value = result;
		error.value = null;
		void loadVerification();
		void loadCoverage();
		void loadKeyring();
	} catch (err) {
		if (seq !== loadSeq) return;
		verification.value = null;
		verificationError.value = null;
		coverage.value = null;
		coverageError.value = null;
		keyring.value = null;
		keyringError.value = null;
		error.value = isNotFound(err)
			? t("admin.ledger.disabled")
			: apiErrorMessage(err, t("admin.ledger.loadFailed"));
	} finally {
		if (seq === loadSeq) loading.value = false;
	}
}

onMounted(() => {
	if (!enabled) {
		loading.value = false;
		return;
	}
	void loadLedger(1);
});

function goToPage(page: number) {
	if (loading.value || page < 1 || page > totalPages.value) return;
	currentPage.value = page;
	void loadLedger(page);
}

async function backfillLedger() {
	if (!enabled || backfillBusy.value) return;
	backfillBusy.value = true;
	actionError.value = null;
	actionNotice.value = null;
	try {
		const result = await backfillPublicationLedger();
		actionNotice.value =
			result.appended > 0
				? t("admin.ledger.backfilled", { count: result.appended })
				: t("admin.ledger.nothingToBackfill");
		currentPage.value = 1;
		await loadLedger(1);
	} catch (err) {
		actionError.value = apiErrorMessage(err, t("admin.ledger.backfillFailed"));
	} finally {
		backfillBusy.value = false;
	}
}

function formatTimestamp(value: string | null | undefined): string {
	const parsed = parseApiDate(value ?? null);
	if (!parsed) return "—";
	return parsed.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US", {
		year: "numeric",
		month: "short",
		day: "numeric",
		hour: "2-digit",
		minute: "2-digit",
		second: "2-digit",
	});
}

function shortHash(value: string | null | undefined): string {
	if (!value) return "—";
	return `${value.slice(0, 12)}…`;
}
</script>

<template>
	<div>
		<header class="mb-6 flex flex-wrap items-start justify-between gap-3">
			<div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-white">
					{{ t("admin.ledger.title") }}
				</h1>
				<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.ledger.subtitle") }}
				</p>
			</div>
			<div v-if="enabled && !loading && !error" class="flex flex-wrap gap-2">
				<a
					data-testid="ledger-download"
					href="/api/publication-manifests/ledger"
					target="_blank"
					rel="noopener noreferrer"
					class="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
				>
					<Icon icon="lucide:download" class="w-4 h-4" />
					{{ t("admin.ledger.download") }}
				</a>
				<a
					data-testid="ledger-keyring-download"
					href="/api/publication-manifests/keyring"
					target="_blank"
					rel="noopener noreferrer"
					class="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
				>
					<Icon icon="lucide:key-round" class="w-4 h-4" />
					{{ t("admin.ledger.downloadKeyring") }}
				</a>
				<a
					data-testid="ledger-bundle-download"
					href="/api/publication-manifests/bundle"
					target="_blank"
					rel="noopener noreferrer"
					class="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
				>
					<Icon icon="lucide:package" class="w-4 h-4" />
					{{ t("admin.ledger.downloadBundle") }}
				</a>
				<a
					v-if="rows.length > 0"
					data-testid="ledger-checkpoint-download"
					href="/api/publication-manifests/ledger/latest"
					target="_blank"
					rel="noopener noreferrer"
					class="inline-flex items-center gap-1.5 rounded-xl border border-gray-200 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
				>
					<Icon icon="lucide:shield-check" class="w-4 h-4" />
					{{ t("admin.ledger.downloadCheckpoint") }}
				</a>
			</div>
		</header>

		<div
			v-if="!enabled"
			data-testid="ledger-disabled"
			class="rounded-xl border border-gray-200 bg-white p-6 text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
		>
			{{ t("admin.ledger.disabled") }}
		</div>

		<div
			v-else-if="loading"
			data-testid="ledger-loading"
			class="rounded-xl border border-gray-200 bg-white p-6 text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
		>
			{{ t("admin.ledger.loading") }}
		</div>

		<div
			v-else-if="error"
			role="alert"
			data-testid="ledger-error"
			class="rounded-xl border border-red-200 bg-red-50 p-6 dark:border-red-900/40 dark:bg-red-900/20"
		>
			<p class="text-sm text-red-700 dark:text-red-300">{{ error }}</p>
			<button
				type="button"
				class="mt-3 rounded-xl border border-red-300 px-3 py-1.5 text-sm text-red-700 hover:bg-red-100 dark:border-red-900/40 dark:text-red-300 dark:hover:bg-red-900/30"
				@click="loadLedger(currentPage)"
			>
				{{ t("admin.ledger.retry") }}
			</button>
		</div>

		<template v-else>
			<p
				v-if="actionError"
				role="alert"
				data-testid="ledger-action-error"
				class="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900/40 dark:bg-red-900/20 dark:text-red-300"
			>
				{{ actionError }}
			</p>
			<p
				v-else-if="actionNotice"
				role="status"
				data-testid="ledger-action-notice"
				class="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:border-emerald-900/40 dark:bg-emerald-900/20 dark:text-emerald-300"
			>
				{{ actionNotice }}
			</p>

			<div
				data-testid="ledger-coverage"
				class="mb-4 rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800"
			>
				<div class="flex flex-wrap items-center justify-between gap-2">
					<h2 class="text-sm font-semibold text-gray-900 dark:text-white">
						{{ t("admin.ledger.coverageTitle") }}
					</h2>
					<p v-if="coverage" class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.ledger.coverageTotal", { count: coverage.total_published }) }}
					</p>
				</div>
				<p
					v-if="coverageLoading"
					data-testid="coverage-loading"
					class="mt-3 text-xs text-gray-500 dark:text-gray-400"
				>
					{{ t("admin.ledger.coverageLoading") }}
				</p>
				<div
					v-else-if="coverageError"
					role="alert"
					data-testid="coverage-error"
					class="mt-3 flex flex-wrap items-center gap-2 text-xs text-amber-700 dark:text-amber-300"
				>
					<span>{{ coverageError }}</span>
					<button
						type="button"
						data-testid="coverage-retry"
						class="underline decoration-dotted hover:no-underline"
						@click="loadCoverage"
					>
						{{ t("admin.ledger.retry") }}
					</button>
				</div>
				<template v-else-if="coverage">
					<div class="mt-3 flex flex-wrap gap-2 text-xs">
						<span
							data-testid="coverage-current"
							class="rounded-full bg-emerald-50 px-2.5 py-1 text-emerald-700 dark:bg-emerald-900/20 dark:text-emerald-300"
						>
							{{ t("admin.ledger.coverageCurrent", { count: coverage.counts.current }) }}
						</span>
						<span
							data-testid="coverage-unsigned"
							class="rounded-full bg-gray-100 px-2.5 py-1 text-gray-700 dark:bg-gray-700/60 dark:text-gray-200"
						>
							{{ t("admin.ledger.coverageUnsigned", { count: coverage.counts.unsigned }) }}
						</span>
						<span
							data-testid="coverage-changed"
							class="rounded-full bg-amber-50 px-2.5 py-1 text-amber-700 dark:bg-amber-900/20 dark:text-amber-300"
						>
							{{ t("admin.ledger.coverageChanged", { count: coverage.counts.changed }) }}
						</span>
						<span
							data-testid="coverage-key-changed"
							class="rounded-full bg-amber-50 px-2.5 py-1 text-amber-700 dark:bg-amber-900/20 dark:text-amber-300"
						>
							{{ t("admin.ledger.coverageKeyChanged", { count: coverage.counts.key_changed }) }}
						</span>
					</div>
					<div v-if="coverageAttention.length > 0" class="mt-3">
						<p class="text-xs font-medium text-gray-600 dark:text-gray-400">
							{{ t("admin.ledger.coverageAttention") }}
						</p>
						<ul class="mt-1 space-y-1 text-xs" data-testid="coverage-attention">
							<li
								v-for="item in coverageAttention"
								:key="item.post_id"
								data-testid="coverage-attention-item"
								class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-gray-600 dark:text-gray-300"
							>
								<a
									:data-testid="`coverage-post-${item.post_id}`"
									:href="`/admin/posts/${item.post_id}`"
									class="font-medium underline decoration-dotted hover:no-underline"
								>
									{{ item.title }}
								</a>
								<span class="font-mono">{{ item.slug }}</span>
								<span
									class="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-700 dark:bg-amber-900/20 dark:text-amber-300"
								>
									{{ t(`admin.ledger.coverageStatus.${item.status}`) }}
								</span>
								<span v-if="item.latest_version" class="font-mono text-[11px]">
									v{{ item.latest_version }}
								</span>
							</li>
						</ul>
					</div>
					<p
						v-else
						data-testid="coverage-all-current"
						class="mt-3 text-xs text-emerald-700 dark:text-emerald-300"
					>
						{{ t("admin.ledger.coverageAllCurrent") }}
					</p>
				</template>
			</div>

			<div
				data-testid="ledger-keyring"
				class="mb-4 rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800"
			>
				<div class="flex flex-wrap items-center justify-between gap-2">
					<h2 class="text-sm font-semibold text-gray-900 dark:text-white">
						{{ t("admin.ledger.keyringTitle") }}
					</h2>
					<p v-if="keyring" class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.ledger.keyringCount", { count: keyring.keys.length }) }}
					</p>
				</div>
				<p
					v-if="keyringLoading"
					data-testid="keyring-loading"
					class="mt-3 text-xs text-gray-500 dark:text-gray-400"
				>
					{{ t("admin.ledger.keyringLoading") }}
				</p>
				<div
					v-else-if="keyringError"
					role="alert"
					data-testid="keyring-error"
					class="mt-3 flex flex-wrap items-center gap-2 text-xs text-amber-700 dark:text-amber-300"
				>
					<span>{{ keyringError }}</span>
					<button
						type="button"
						data-testid="keyring-retry"
						class="underline decoration-dotted hover:no-underline"
						@click="loadKeyring"
					>
						{{ t("admin.ledger.retry") }}
					</button>
				</div>
				<template v-else-if="keyring">
					<p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
						{{
							t("admin.ledger.keyringActive", {
								key: activeSigningKeyId ?? t("admin.ledger.keyringUnconfigured"),
							})
						}}
					</p>
					<ul v-if="keyring.keys.length > 0" data-testid="keyring-keys" class="mt-3 space-y-2">
						<li
							v-for="key in keyring.keys"
							:key="key.key_id"
							data-testid="keyring-key"
							class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-gray-100 px-3 py-2 text-xs dark:border-gray-700/60"
						>
							<div class="min-w-0">
								<p class="font-mono text-gray-700 dark:text-gray-200">{{ key.key_id }}</p>
								<p class="mt-0.5 break-all font-mono text-[10px] text-gray-500 dark:text-gray-400">
									{{ key.public_key }}
								</p>
							</div>
							<span
								v-if="key.key_id === activeSigningKeyId"
								data-testid="keyring-active-badge"
								class="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:bg-emerald-900/20 dark:text-emerald-300"
							>
								{{ t("admin.ledger.keyringActiveBadge") }}
							</span>
						</li>
					</ul>
					<p
						v-else
						data-testid="keyring-empty"
						class="mt-3 text-xs text-gray-500 dark:text-gray-400"
					>
						{{ t("admin.ledger.keyringEmpty") }}
					</p>
				</template>
			</div>

			<p
				v-if="verifying"
				data-testid="ledger-verifying"
				class="mb-4 rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm text-gray-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-400"
			>
				{{ t("admin.ledger.verifying") }}
			</p>
			<p
				v-else-if="verificationError"
				role="alert"
				data-testid="ledger-verify-error"
				class="mb-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
			>
				{{ verificationError }}
			</p>
			<div
				v-else-if="verification && verification.valid"
				data-testid="ledger-verified"
				class="mb-4 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:border-emerald-900/40 dark:bg-emerald-900/20 dark:text-emerald-300"
			>
				<Icon icon="lucide:shield-check" class="h-4 w-4" />
				{{ t("admin.ledger.verified", { count: verification.entries }) }}
			</div>
			<div
				v-else-if="verification"
				role="alert"
				data-testid="ledger-invalid"
				class="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900/40 dark:bg-red-900/20 dark:text-red-300"
			>
				<p class="font-medium">
					{{ t("admin.ledger.invalid", { count: verification.errors.length }) }}
				</p>
				<ul class="mt-1 list-disc pl-5 text-xs">
					<li v-for="(item, idx) in verification.errors.slice(0, 5)" :key="idx">
						#{{ item.sequence ?? "?" }} {{ item.code }}: {{ item.message }}
					</li>
				</ul>
			</div>

			<div
				v-if="rows.length === 0"
				data-testid="ledger-empty"
				class="rounded-xl border border-gray-200 bg-white p-10 text-center dark:border-gray-700 dark:bg-gray-800"
			>
				<Icon
					icon="lucide:book-open-check"
					class="mx-auto h-10 w-10 text-gray-300 dark:text-gray-600"
				/>
				<p class="mt-3 font-medium text-gray-700 dark:text-gray-200">
					{{ t("admin.ledger.empty") }}
				</p>
				<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.ledger.emptyHint") }}
				</p>
				<button
					type="button"
					data-testid="ledger-backfill"
					class="mt-4 inline-flex items-center gap-1.5 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm font-medium text-amber-700 hover:bg-amber-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
					:disabled="backfillBusy"
					@click="backfillLedger"
				>
					<Icon
						:icon="backfillBusy ? 'lucide:loader-2' : 'lucide:list-plus'"
						class="w-4 h-4"
						:class="{ 'animate-spin': backfillBusy }"
					/>
					{{ backfillBusy ? t("admin.ledger.backfilling") : t("admin.ledger.backfill") }}
				</button>
			</div>

			<template v-else>
				<div class="mb-4 grid gap-3 sm:grid-cols-3">
					<div
						class="rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800"
					>
						<p class="text-xs font-medium text-gray-500 dark:text-gray-400">
							{{ t("admin.ledger.total") }}
						</p>
						<p
							data-testid="ledger-total"
							class="mt-1 text-2xl font-bold text-gray-900 dark:text-white"
						>
							{{ total }}
						</p>
					</div>
					<div
						class="rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800"
					>
						<p class="text-xs font-medium text-gray-500 dark:text-gray-400">
							{{ t("admin.ledger.latestSequence") }}
						</p>
						<p
							data-testid="ledger-latest-sequence"
							class="mt-1 text-2xl font-bold text-gray-900 dark:text-white"
						>
							#{{ latestRow?.sequence }}
						</p>
					</div>
					<div
						class="rounded-xl border border-gray-200 bg-white p-4 dark:border-gray-700 dark:bg-gray-800"
					>
						<p class="text-xs font-medium text-gray-500 dark:text-gray-400">
							{{ t("admin.ledger.headHash") }}
						</p>
						<p
							data-testid="ledger-head-hash"
							:title="latestRow?.entryHash"
							class="mt-2 break-all font-mono text-xs text-gray-700 dark:text-gray-200"
						>
							{{ shortHash(latestRow?.entryHash) }}
						</p>
					</div>
				</div>

				<div
					class="overflow-x-auto rounded-xl border border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-800"
				>
					<table class="min-w-full divide-y divide-gray-200 text-left text-sm dark:divide-gray-700">
						<thead
							class="bg-gray-50 text-xs uppercase text-gray-500 dark:bg-gray-800/60 dark:text-gray-400"
						>
							<tr>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.sequence") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.recordedAt") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.post") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.manifest") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.manifestHash") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.entryHash") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.previousHash") }}</th>
								<th class="px-3 py-2">{{ t("admin.ledger.columns.keyId") }}</th>
							</tr>
						</thead>
						<tbody class="divide-y divide-gray-100 dark:divide-gray-700/70">
							<tr
								v-for="row in rows"
								:key="row.sequence"
								data-testid="ledger-row"
								class="text-gray-700 dark:text-gray-200"
							>
								<td class="px-3 py-2 font-mono">{{ row.sequence }}</td>
								<td class="whitespace-nowrap px-3 py-2">
									{{ formatTimestamp(row.recordedAt) }}
								</td>
								<td class="px-3 py-2 font-mono text-xs">{{ row.slug }}</td>
								<td class="px-3 py-2">v{{ row.manifestVersion }}</td>
								<td class="px-3 py-2 font-mono text-xs" :title="row.manifestSha256">
									{{ shortHash(row.manifestSha256) }}
								</td>
								<td class="px-3 py-2 font-mono text-xs" :title="row.entryHash">
									{{ shortHash(row.entryHash) }}
								</td>
								<td class="px-3 py-2 font-mono text-xs" :title="row.previousHash">
									{{ shortHash(row.previousHash) }}
								</td>
								<td class="px-3 py-2 font-mono text-xs">{{ row.keyId }}</td>
							</tr>
						</tbody>
					</table>
				</div>
				<div
					v-if="totalPages > 1"
					data-testid="ledger-pagination"
					class="mt-4 flex flex-wrap items-center justify-between gap-3"
				>
					<button
						type="button"
						data-testid="ledger-prev"
						:disabled="loading || currentPage <= 1"
						class="rounded-lg border border-gray-200 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-40 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
						@click="goToPage(currentPage - 1)"
					>
						{{ t("admin.ledger.prevPage") }}
					</button>
					<span data-testid="ledger-page-of" class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("admin.ledger.pageOf", { page: currentPage, total: totalPages }) }}
					</span>
					<button
						type="button"
						data-testid="ledger-next"
						:disabled="loading || currentPage >= totalPages"
						class="rounded-lg border border-gray-200 px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50 disabled:opacity-40 dark:border-gray-700 dark:text-gray-200 dark:hover:bg-gray-800"
						@click="goToPage(currentPage + 1)"
					>
						{{ t("admin.ledger.nextPage") }}
					</button>
				</div>
				<p class="mt-3 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.ledger.verifyHint") }}
				</p>
			</template>
		</template>
	</div>
</template>
