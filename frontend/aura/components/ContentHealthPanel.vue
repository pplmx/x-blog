<!--
  Admin content-health report panel.
  Presentational: the page owns fetching/refreshing and passes the report plus
  loading/error flags. Findings link directly to the affected post editor,
  pages manager, media library, or redirect target management area.
-->
<script setup lang="ts">
import type {
	ContentHealthInvalidRedirect,
	ContentHealthReport,
} from "~~/api/admin/content-health";
import { apiErrorMessage } from "~~/api/errors";

const props = defineProps<{
	report?: ContentHealthReport | null;
	pending?: boolean;
	error?: unknown;
	refreshing?: boolean;
}>();

const emit = defineEmits<{ refresh: [] }>();

const { t } = useLang();

const loading = computed(() => Boolean(props.pending) && !props.report);
const busy = computed(() => Boolean(props.pending) || Boolean(props.refreshing));
const loadErrorMessage = computed(() =>
	props.error ? apiErrorMessage(props.error, t("admin.contentHealth.loadFailed")) : null,
);

function sourceLink(kind: "post" | "page", id: number): string {
	return kind === "post" ? `/admin/posts/${id}` : "/admin/pages";
}

function mediaLink(filename: string): string {
	return `/admin/media?q=${encodeURIComponent(filename)}`;
}

function redirectLink(item: ContentHealthInvalidRedirect): string {
	if (item.kind === "post") {
		return item.target_id != null ? `/admin/posts/${item.target_id}` : "/admin/posts";
	}
	if (item.kind === "page") return "/admin/pages";
	if (item.kind === "series") return "/admin/series";
	return "/admin";
}

function redirectKindLabel(kind: string): string {
	if (kind === "post" || kind === "page" || kind === "series") {
		return t(`admin.contentHealth.kinds.${kind}`);
	}
	return kind;
}
</script>

<template>
	<section
		class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-6"
	>
		<header class="flex flex-wrap items-start justify-between gap-4 mb-6">
			<p class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.contentHealth.subtitle") }}
			</p>
			<button
				type="button"
				:disabled="busy"
				class="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
				@click="emit('refresh')"
			>
				<Icon icon="lucide:refresh-cw" class="w-3.5 h-3.5" :class="{ 'animate-spin': busy }" />
				{{ busy ? t("admin.contentHealth.refreshing") : t("admin.contentHealth.refresh") }}
			</button>
		</header>

		<!-- Initial loading -->
		<div
			v-if="loading"
			class="rounded-xl border border-gray-100 dark:border-gray-800 bg-gray-50 dark:bg-gray-800/40 p-5 text-sm text-gray-500 dark:text-gray-400"
		>
			{{ t("admin.contentHealth.loading") }}
		</div>

		<!-- Load failure (with retry) -->
		<div
			v-else-if="!report && loadErrorMessage"
			role="alert"
			class="rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 p-5"
		>
			<p class="text-sm font-medium text-red-700 dark:text-red-300">
				{{ loadErrorMessage }}
			</p>
			<button
				type="button"
				class="mt-3 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium text-white bg-red-500 hover:bg-red-600 transition-colors"
				@click="emit('refresh')"
			>
				<Icon icon="lucide:refresh-cw" class="w-3.5 h-3.5" />
				{{ t("admin.contentHealth.refresh") }}
			</button>
		</div>

		<template v-else-if="report">
			<!-- A refresh failure keeps the last good report visible with a warning. -->
			<div
				v-if="loadErrorMessage"
				role="alert"
				class="mb-4 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 px-4 py-3 text-sm text-amber-700 dark:text-amber-300"
			>
				{{ loadErrorMessage }}
			</div>

			<!-- Empty state -->
			<div
				v-if="report.summary.total === 0"
				class="rounded-xl border border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-900/20 p-6 text-center"
			>
				<Icon
					icon="lucide:check-circle-2"
					class="w-8 h-8 mx-auto text-emerald-600 dark:text-emerald-400 mb-2"
				/>
				<p class="text-sm font-medium text-emerald-800 dark:text-emerald-200">
					{{ t("admin.contentHealth.empty.title") }}
				</p>
				<p class="text-xs text-emerald-700/80 dark:text-emerald-300/80 mt-1">
					{{ t("admin.contentHealth.empty.hint") }}
				</p>
			</div>

			<template v-else>
				<!-- Summary counts -->
				<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 mb-6">
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.total") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.total }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.brokenLinks") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.broken_links }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.missingMedia") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.missing_media }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.missingAltText") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.missing_alt_text }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.unreferencedUploads") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.unreferenced_uploads }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.staleDrafts") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.stale_drafts }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.stalePageDrafts") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.stale_page_drafts }}
						</div>
					</div>
					<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
						<div class="text-xs text-gray-500 dark:text-gray-400">
							{{ t("admin.contentHealth.summary.invalidRedirects") }}
						</div>
						<div class="text-2xl font-bold text-gray-900 dark:text-gray-100 mt-1">
							{{ report.summary.invalid_redirects }}
						</div>
					</div>
				</div>

				<div class="space-y-5">
					<!-- Broken internal links -->
					<div
						v-if="report.summary.broken_links > 0"
						id="broken-links"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{ t("admin.contentHealth.sections.brokenLinks") }}
						</h3>
						<p
							v-if="report.summary.broken_links > report.broken_links.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.broken_links.length,
									total: report.summary.broken_links,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="(item, index) in report.broken_links"
								:key="`broken-${item.source_kind}-${item.source_id}-${item.target}-${index}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									:to="sourceLink(item.source_kind, item.source_id)"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.source_title }}
								</NuxtLink>
								<code class="text-xs text-gray-600 dark:text-gray-300">{{ item.target }}</code>
								<span class="text-xs text-red-600 dark:text-red-400">
									{{ t(`admin.contentHealth.reasons.${item.reason}`) }}
								</span>
							</li>
						</ul>
					</div>

					<!-- Missing referenced media -->
					<div
						v-if="report.summary.missing_media > 0"
						id="missing-media"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{ t("admin.contentHealth.sections.missingMedia") }}
						</h3>
						<p
							v-if="report.summary.missing_media > report.missing_media.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.missing_media.length,
									total: report.summary.missing_media,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="(item, index) in report.missing_media"
								:key="`media-${item.source_kind}-${item.source_id}-${item.url}-${index}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									:to="sourceLink(item.source_kind, item.source_id)"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.source_title }}
								</NuxtLink>
								<code class="text-xs text-gray-600 dark:text-gray-300">{{ item.url }}</code>
								<NuxtLink
									to="/admin/media"
									class="text-xs text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ t("admin.contentHealth.fields.openMedia") }}
								</NuxtLink>
							</li>
						</ul>
					</div>

					<!-- Images missing alt text -->
					<div
						v-if="report.summary.missing_alt_text > 0"
						id="missing-alt-text"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{ t("admin.contentHealth.sections.missingAltText") }}
						</h3>
						<p
							v-if="report.summary.missing_alt_text > report.missing_alt_text.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.missing_alt_text.length,
									total: report.summary.missing_alt_text,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="(item, index) in report.missing_alt_text"
								:key="`alt-${item.source_kind}-${item.source_id}-${item.src}-${index}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									:to="sourceLink(item.source_kind, item.source_id)"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.source_title }}
								</NuxtLink>
								<code class="text-xs text-gray-600 dark:text-gray-300">{{ item.src }}</code>
							</li>
						</ul>
					</div>

					<!-- Unreferenced uploads -->
					<div
						v-if="report.summary.unreferenced_uploads > 0"
						id="unreferenced-uploads"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{ t("admin.contentHealth.sections.unreferencedUploads") }}
						</h3>
						<p
							v-if="report.summary.unreferenced_uploads > report.unreferenced_uploads.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.unreferenced_uploads.length,
									total: report.summary.unreferenced_uploads,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="item in report.unreferenced_uploads"
								:key="`upload-${item.url}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									:to="mediaLink(item.filename)"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.filename }}
								</NuxtLink>
								<code class="text-xs text-gray-600 dark:text-gray-300">{{ item.url }}</code>
							</li>
						</ul>
					</div>

					<!-- Stale drafts -->
					<div
						v-if="report.summary.stale_drafts > 0"
						id="stale-drafts"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{
								t("admin.contentHealth.sections.staleDrafts", {
									days: report.limits.stale_draft_days,
								})
							}}
						</h3>
						<p
							v-if="report.summary.stale_drafts > report.stale_drafts.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.stale_drafts.length,
									total: report.summary.stale_drafts,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="item in report.stale_drafts"
								:key="`draft-${item.post_id}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									:to="`/admin/posts/${item.post_id}`"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.title }}
								</NuxtLink>
								<span class="text-xs text-gray-500 dark:text-gray-400">
									{{ t("admin.contentHealth.fields.ageDays", { n: item.age_days }) }}
								</span>
							</li>
						</ul>
					</div>

					<!-- Stale page drafts -->
					<div
						v-if="report.summary.stale_page_drafts > 0"
						id="stale-page-drafts"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{
								t("admin.contentHealth.sections.stalePageDrafts", {
									days: report.limits.stale_draft_days,
								})
							}}
						</h3>
						<p
							v-if="report.summary.stale_page_drafts > report.stale_page_drafts.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.stale_page_drafts.length,
									total: report.summary.stale_page_drafts,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="item in report.stale_page_drafts"
								:key="`page-draft-${item.page_id}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<NuxtLink
									to="/admin/pages"
									class="font-medium text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ item.title }}
								</NuxtLink>
								<span class="text-xs text-gray-500 dark:text-gray-400">
									{{ t("admin.contentHealth.fields.ageDays", { n: item.age_days }) }}
								</span>
							</li>
						</ul>
					</div>

					<!-- Invalid slug redirects -->
					<div
						v-if="report.summary.invalid_redirects > 0"
						id="invalid-redirects"
						class="rounded-xl border border-gray-100 dark:border-gray-800 p-4"
					>
						<h3 class="text-sm font-semibold text-gray-900 dark:text-gray-100 mb-3">
							{{ t("admin.contentHealth.sections.invalidRedirects") }}
						</h3>
						<p
							v-if="report.summary.invalid_redirects > report.invalid_redirects.length"
							class="text-xs text-gray-500 dark:text-gray-400 mb-2"
						>
							{{
								t("admin.contentHealth.showingFirst", {
									shown: report.invalid_redirects.length,
									total: report.summary.invalid_redirects,
								})
							}}
						</p>
						<ul class="space-y-2">
							<li
								v-for="item in report.invalid_redirects"
								:key="`redirect-${item.id}`"
								class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
							>
								<span class="text-xs text-gray-500 dark:text-gray-400">
									{{ redirectKindLabel(item.kind) }}
								</span>
								<code class="text-xs text-gray-600 dark:text-gray-300">
									/{{ item.old_slug }} → /{{ item.new_slug }}
								</code>
								<span class="text-xs text-red-600 dark:text-red-400">
									{{ t(`admin.contentHealth.reasons.${item.reason}`) }}
								</span>
								<NuxtLink
									:to="redirectLink(item)"
									class="text-xs text-blue-600 dark:text-blue-400 hover:underline"
								>
									{{ t("admin.contentHealth.fields.openAffected") }}
								</NuxtLink>
							</li>
						</ul>
					</div>
				</div>
			</template>
		</template>
	</section>
</template>
