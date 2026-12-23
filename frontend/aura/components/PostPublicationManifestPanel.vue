<script setup lang="ts">
import { computed, ref, watch } from "vue";

import { getPublicationManifestStatus, issuePublicationManifest } from "~~/api/admin/posts";
import { apiErrorMessage } from "~~/api/errors";
import { useLang } from "~~/composables/useLang";

const props = defineProps<{
	postId: number;
	slug: string;
	published?: boolean | null;
	ensureSaved: () => Promise<boolean>;
}>();

const { t, locale } = useLang();

const manifestBusy = ref(false);
const manifestResult = ref<Awaited<ReturnType<typeof issuePublicationManifest>> | null>(null);
const manifestError = ref<string | null>(null);
const manifestStatus = ref<Awaited<ReturnType<typeof getPublicationManifestStatus>> | null>(null);
const manifestStatusLoading = ref(false);
const manifestStatusError = ref<string | null>(null);
let manifestStatusSeq = 0;

const manifestStatusLatest = computed(() => {
	const latest = manifestStatus.value?.latest;
	if (!latest) return null;
	const manifest = latest.manifest as Record<string, unknown>;
	return {
		version: typeof manifest.version === "number" ? manifest.version : null,
		keyId: typeof manifest.key_id === "string" ? manifest.key_id : "",
		canonicalSha256: latest.canonical_sha256,
	};
});

const manifestStatusMessage = computed(() => {
	const status = manifestStatus.value?.status;
	const version = manifestStatusLatest.value?.version ?? "?";
	switch (status) {
		case "current":
			return t("admin.postEdit.manifestStatusCurrent", { version });
		case "changed":
			return t("admin.postEdit.manifestStatusChanged", { version });
		case "key_changed":
			return t("admin.postEdit.manifestStatusKeyChanged", { version });
		case "unsigned":
			return t("admin.postEdit.manifestStatusUnsigned");
		case "ineligible":
			return t("admin.postEdit.manifestStatusIneligible");
		default:
			return "";
	}
});

const manifestStatusTone = computed(() => {
	const status = manifestStatus.value?.status;
	if (status === "current") {
		return "border-emerald-100 bg-emerald-50/60 text-emerald-700 dark:border-emerald-900/30 dark:bg-emerald-900/20 dark:text-emerald-300";
	}
	if (status === "changed" || status === "key_changed") {
		return "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300";
	}
	return "border-gray-200 bg-gray-50 text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300";
});

const manifestChangedFields = computed(() => {
	const fields = manifestStatus.value?.changed_fields ?? [];
	const labels: Record<string, string> = {
		title: t("admin.postEdit.manifestFieldTitle"),
		excerpt: t("admin.postEdit.manifestFieldExcerpt"),
		cover_image: t("admin.postEdit.manifestFieldCoverImage"),
		language: t("admin.postEdit.manifestFieldLanguage"),
		author: t("admin.postEdit.manifestFieldAuthor"),
		category: t("admin.postEdit.manifestFieldCategory"),
		series: t("admin.postEdit.manifestFieldSeries"),
		series_order: t("admin.postEdit.manifestFieldSeriesOrder"),
		tags: t("admin.postEdit.manifestFieldTags"),
		published_at: t("admin.postEdit.manifestFieldPublishedAt"),
		slug: t("admin.postEdit.manifestFieldSlug"),
		content: t("admin.postEdit.manifestFieldContent"),
	};
	return fields.map((field) => labels[field] ?? field);
});

const manifestView = computed(() => {
	const result = manifestResult.value;
	if (!result) return null;
	const manifest = result.manifest.manifest;
	const version = typeof manifest.version === "number" ? manifest.version : null;
	const keyId = typeof manifest.key_id === "string" ? manifest.key_id : "";
	return {
		version,
		keyId,
		canonicalSha256: result.manifest.canonical_sha256,
		reused: result.reused,
	};
});

async function loadPublicationManifestStatus() {
	const id = props.postId;
	if (id == null) {
		manifestStatus.value = null;
		manifestStatusError.value = null;
		manifestStatusLoading.value = false;
		return;
	}
	const seq = ++manifestStatusSeq;
	manifestStatusLoading.value = true;
	manifestStatusError.value = null;
	try {
		const result = await getPublicationManifestStatus(id);
		if (seq !== manifestStatusSeq) return;
		manifestStatus.value = result;
	} catch (err) {
		if (seq !== manifestStatusSeq) return;
		manifestStatus.value = null;
		manifestStatusError.value = apiErrorMessage(err, t("admin.postEdit.manifestStatusFailed"));
	} finally {
		if (seq === manifestStatusSeq) manifestStatusLoading.value = false;
	}
}

watch(
	() => props.postId,
	() => void loadPublicationManifestStatus(),
	{ immediate: true },
);

defineExpose({ refresh: loadPublicationManifestStatus });

async function issuePublicationManifestAction() {
	const id = props.postId;
	if (!id || manifestBusy.value) return;
	manifestBusy.value = true;
	manifestError.value = null;
	try {
		if (!(await props.ensureSaved())) {
			manifestError.value = t("admin.postEdit.manifestSaveFirst");
			return;
		}
		const result = await issuePublicationManifest(id);
		manifestResult.value = result;
		const manifest = result.manifest.manifest as Record<string, unknown>;
		manifestStatusSeq += 1;
		manifestStatusLoading.value = false;
		manifestStatusError.value = null;
		const manifestVersion = typeof manifest.version === "number" ? manifest.version : null;
		const manifestSignedAt = typeof manifest.signed_at === "string" ? manifest.signed_at : "";
		const manifestKeyId = typeof manifest.key_id === "string" ? manifest.key_id : "";
		const previousVersions = manifestStatus.value?.versions ?? [];
		const nextVersions =
			manifestVersion != null
				? [
						{
							version: manifestVersion,
							signed_at: manifestSignedAt,
							key_id: manifestKeyId,
							canonical_sha256: result.manifest.canonical_sha256,
							publication_sha256:
								typeof manifest.publication_sha256 === "string" ? manifest.publication_sha256 : "",
						},
						...previousVersions.filter((item) => item.version !== manifestVersion),
					]
				: previousVersions;
		manifestStatus.value = {
			schema_version: "xblog.publication-manifest-status.v1",
			eligible: true,
			status: "current",
			current_publication_sha256:
				typeof manifest.publication_sha256 === "string" ? manifest.publication_sha256 : null,
			signing_key_id: typeof manifest.key_id === "string" ? manifest.key_id : null,
			changed_fields: [],
			latest: result.manifest,
			versions: nextVersions,
		};
	} catch (err) {
		manifestError.value = apiErrorMessage(err, t("admin.postEdit.manifestFailed"));
	} finally {
		manifestBusy.value = false;
	}
}
</script>

<template>
	<div
		data-testid="publication-manifest"
		class="border border-gray-100 dark:border-gray-800 rounded-2xl p-4 space-y-3"
	>
		<div class="flex flex-wrap items-start justify-between gap-3">
			<div class="min-w-0">
				<p class="flex items-center gap-2 text-sm font-semibold text-gray-700 dark:text-gray-300">
					<Icon icon="lucide:badge-check" class="w-4 h-4 text-emerald-500" />
					{{ t("admin.postEdit.manifestTitle") }}
				</p>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
					{{ t("admin.postEdit.manifestHint") }}
				</p>
			</div>
			<button
				type="button"
				data-testid="issue-publication-manifest"
				class="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-emerald-900/40 dark:bg-emerald-900/20 dark:text-emerald-300 dark:hover:bg-emerald-900/40 transition-colors"
				:disabled="manifestBusy || !published"
				@click="issuePublicationManifestAction"
			>
				<Icon
					:icon="manifestBusy ? 'lucide:loader-2' : 'lucide:file-signature'"
					class="w-3.5 h-3.5"
					:class="{ 'animate-spin': manifestBusy }"
				/>
				{{ manifestBusy ? t("admin.postEdit.manifestIssuing") : t("admin.postEdit.manifestIssue") }}
			</button>
		</div>
		<p
			v-if="manifestError"
			data-testid="manifest-error"
			role="alert"
			class="text-xs text-red-600 dark:text-red-400"
		>
			{{ manifestError }}
		</p>
		<p
			v-if="manifestStatusLoading"
			data-testid="manifest-status-loading"
			class="text-xs text-gray-500 dark:text-gray-400"
		>
			{{ t("admin.postEdit.manifestStatusLoading") }}
		</p>
		<div
			v-else-if="manifestStatusError"
			data-testid="manifest-status-error"
			role="alert"
			class="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
		>
			<span>{{ manifestStatusError }}</span>
			<button
				type="button"
				data-testid="manifest-status-retry"
				class="underline decoration-dotted hover:no-underline"
				@click="loadPublicationManifestStatus"
			>
				{{ t("admin.postEdit.manifestStatusRetry") }}
			</button>
		</div>
		<div
			v-else-if="manifestStatus"
			data-testid="manifest-status"
			:data-status="manifestStatus.status"
			class="rounded-xl border px-3 py-2 text-xs"
			:class="manifestStatusTone"
		>
			<p>{{ manifestStatusMessage }}</p>
			<p
				v-if="manifestChangedFields.length"
				data-testid="manifest-changed-fields"
				class="mt-1 opacity-90"
			>
				{{
					t("admin.postEdit.manifestChangedFields", {
						fields: manifestChangedFields.join(locale === "zh" ? "、" : ", "),
					})
				}}
			</p>
			<template v-if="manifestStatusLatest">
				<p class="mt-1 break-all font-mono text-[11px] opacity-80">
					v{{ manifestStatusLatest.version }} · {{ manifestStatusLatest.keyId }} ·
					{{ manifestStatusLatest.canonicalSha256 }}
				</p>
				<p class="mt-1">
					<a
						data-testid="manifest-status-link"
						:href="`/api/posts/${encodeURIComponent(slug)}/manifests/latest`"
						target="_blank"
						rel="noopener noreferrer"
						class="inline-flex items-center gap-1 underline decoration-dotted hover:no-underline"
					>
						<Icon icon="lucide:external-link" class="w-3 h-3" />
						{{ t("admin.postEdit.manifestOpen") }}
					</a>
				</p>
			</template>
		</div>
		<div v-if="manifestStatus?.versions?.length" data-testid="manifest-history" class="space-y-1">
			<p class="text-xs font-medium text-gray-600 dark:text-gray-400">
				{{ t("admin.postEdit.manifestHistory") }}
			</p>
			<ul class="space-y-1">
				<li
					v-for="item in manifestStatus.versions"
					:key="item.version"
					data-testid="manifest-history-item"
					class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-gray-600 dark:text-gray-400"
				>
					<span class="font-mono text-gray-700 dark:text-gray-300">v{{ item.version }}</span>
					<span>{{ item.signed_at }}</span>
					<span class="font-mono text-[11px]">{{ item.key_id }}</span>
					<a
						v-if="manifestStatus.eligible"
						data-testid="manifest-history-link"
						:href="`/api/posts/${encodeURIComponent(slug)}/manifests/${item.version}`"
						target="_blank"
						rel="noopener noreferrer"
						class="underline decoration-dotted hover:no-underline"
					>
						{{ t("admin.postEdit.manifestHistoryOpen") }}
					</a>
				</li>
			</ul>
		</div>
		<div
			v-if="manifestView"
			data-testid="manifest-result"
			class="rounded-xl border border-emerald-100 bg-emerald-50/60 p-3 text-xs text-gray-600 dark:border-emerald-900/30 dark:bg-emerald-900/20 dark:text-gray-300"
		>
			<p class="font-medium text-emerald-700 dark:text-emerald-300">
				v{{ manifestView.version }} ·
				{{
					manifestView.reused
						? t("admin.postEdit.manifestReused")
						: t("admin.postEdit.manifestIssued")
				}}
			</p>
			<p class="mt-1 break-all font-mono text-[11px] text-gray-500 dark:text-gray-400">
				{{ manifestView.canonicalSha256 }}
			</p>
			<p class="mt-2">
				<a
					data-testid="manifest-link"
					:href="`/api/posts/${encodeURIComponent(slug)}/manifests/latest`"
					target="_blank"
					rel="noopener noreferrer"
					class="inline-flex items-center gap-1 text-emerald-600 hover:underline dark:text-emerald-400"
				>
					<Icon icon="lucide:external-link" class="w-3 h-3" />
					{{ t("admin.postEdit.manifestOpen") }}
				</a>
			</p>
		</div>
	</div>
</template>
