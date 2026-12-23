<script setup lang="ts">
/**
 * Public weekly newsletter archive.
 *
 * Builds weekly issues from publicly-visible posts grouped by Monday-Sunday in
 * the same site timezone as the weekly digest job; no subscriber or delivery
 * data is exposed. Paginated by issue with the shared pagination contract.
 */
import { computed } from "vue";

import { type NewsletterArchiveIssue, useNewsletterArchive } from "~~/api/public/newsletter";
import { formatPostDate } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { usePageClamp, usePaginationMeta, useRoutePage } from "~~/composables/useRoutePagination";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const page = useRoutePage();
const { language } = useContentLanguageFilter();

const { data: archive, pending, error, refresh } = await useNewsletterArchive(page, language);

const issues = computed(() => archive.value?.issues ?? []);
const pagination = computed(() => archive.value?.pagination);

function archivePagePath(pg: number): string {
	const params: string[] = [];
	if (language.value) params.push(`lang=${language.value}`);
	if (pg > 1) params.push(`page=${pg}`);
	return params.length > 0 ? `/newsletter/archive?${params.join("&")}` : "/newsletter/archive";
}

useSeo(() => ({
	title: t("newsletter.archive.seoTitle"),
	description: t("newsletter.archive.seoSubtitle"),
	path: archivePagePath(page.value || 1),
	locale: locale.value,
	pagination: {
		page: page.value || 1,
		totalPages: pagination.value?.total_pages ?? 1,
		pagePath: archivePagePath,
	},
}));

usePageClamp(
	() => pagination.value,
	page,
	(last): Record<string, string> => {
		const query: Record<string, string> = {};
		if (last >= 1) query.page = String(last);
		if (language.value) query.lang = language.value;
		return query;
	},
	{ clampEmpty: true },
);
const { paginationTokens, pageAnnouncement } = usePaginationMeta(() => pagination.value, page);

function retry(): void {
	void refresh();
}

function goToPage(pg: number | string): void {
	if (typeof pg !== "number") return;
	const query: Record<string, string> = pg === 1 ? {} : { page: String(pg) };
	if (language.value) query.lang = language.value;
	void navigateTo({ query });
	scrollToPageTop();
}

function formatWeekRange(issue: NewsletterArchiveIssue): string {
	const start = new Date(`${issue.week_start}T00:00:00Z`);
	const end = new Date(`${issue.week_end}T00:00:00Z`);
	const dayFormat = new Intl.DateTimeFormat(localeTag(locale.value), {
		month: "short",
		day: "numeric",
		timeZone: "UTC",
	});
	const yearFormat = new Intl.DateTimeFormat(localeTag(locale.value), {
		year: "numeric",
		timeZone: "UTC",
	});
	return `${dayFormat.format(start)} – ${dayFormat.format(end)}, ${yearFormat.format(end)}`;
}

function formatPostDateValue(value: string): string {
	return formatPostDate(value, locale.value);
}

function languageLabel(languageCode: string): string {
	return languageCode === "zh" ? t("post.languageZh") : t("post.languageEn");
}
</script>

<template>
	<div class="max-w-4xl mx-auto px-4 py-8 sm:py-12">
		<div class="flex flex-wrap items-start justify-between gap-4 mb-8">
			<div>
				<h1
					class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("newsletter.archive.title") }}
				</h1>
				<p class="text-gray-500 dark:text-gray-400 mt-2">
					{{ t("newsletter.archive.subtitle") }}
				</p>
			</div>
			<LanguageFilter />
		</div>

		<div v-if="pending" role="status" aria-busy="true" class="space-y-4">
			<div
				v-for="i in 3"
				:key="i"
				class="h-36 rounded-2xl bg-gray-100 dark:bg-gray-800 animate-pulse"
			/>
			<span class="sr-only">{{ t("newsletter.archive.loading") }}</span>
		</div>

		<div v-else-if="error" class="text-center py-16">
			<p role="alert" class="text-gray-500 dark:text-gray-400 mb-4">
				{{ t("newsletter.archive.loadFailed") }}
			</p>
			<button
				type="button"
				data-testid="newsletter-archive-retry"
				class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="retry"
			>
				<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="!issues.length"
			data-testid="newsletter-archive-empty"
			class="flex flex-col items-center justify-center py-16 rounded-2xl border border-gray-100 dark:border-gray-800"
		>
			<Icon icon="lucide:archive" class="w-10 h-10 text-gray-300 dark:text-gray-600 mb-4" />
			<p class="text-gray-700 dark:text-gray-300 font-medium">
				{{ language ? t(`languageFilter.empty.${language}`) : t("newsletter.archive.empty") }}
			</p>
		</div>

		<div v-else class="space-y-6">
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<section
				v-for="issue in issues"
				:key="issue.week_start"
				data-testid="newsletter-issue"
				class="rounded-2xl border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-900 p-6 shadow-sm"
			>
				<header class="flex flex-wrap items-baseline justify-between gap-2 mb-4">
					<div>
						<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">
							{{ t("newsletter.archive.issueTitle", { week: issue.week_number }) }}
						</h2>
						<p class="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
							{{ formatWeekRange(issue) }}
						</p>
					</div>
					<span class="text-xs text-gray-500 dark:text-gray-400">
						{{ t("newsletter.archive.postCount", { count: issue.posts.length }) }}
					</span>
				</header>
				<ol class="space-y-4">
					<li
						v-for="post in issue.posts"
						:key="post.id"
						data-testid="newsletter-archive-post"
						class="pb-4 border-b border-gray-100 dark:border-gray-800 last:border-b-0 last:pb-0"
					>
						<NuxtLink
							:to="`/posts/${post.slug}`"
							class="text-base font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						>
							{{ post.title }}
						</NuxtLink>
						<p
							v-if="post.excerpt"
							class="mt-1.5 text-sm text-gray-600 dark:text-gray-300 line-clamp-2"
						>
							{{ post.excerpt }}
						</p>
						<p class="mt-2 text-xs text-gray-500 dark:text-gray-400">
							{{ formatPostDateValue(post.published_at) }} ·
							{{ languageLabel(post.language) }}
						</p>
					</li>
				</ol>
			</section>

			<nav
				v-if="(pagination?.total_pages ?? 0) > 1"
				:aria-label="t('newsletter.archive.title')"
				class="flex flex-wrap items-center justify-center gap-2 mt-8"
			>
				<button
					type="button"
					data-testid="newsletter-archive-prev"
					:disabled="page <= 1"
					class="px-3 py-1.5 rounded-lg border border-gray-200 dark:border-gray-700 text-sm disabled:opacity-40 disabled:cursor-not-allowed hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="goToPage(page - 1)"
				>
					{{ t("newsletter.archive.prevPage") }}
				</button>
				<button
					v-for="(pg, i) in paginationTokens"
					:key="pg === '…' ? `ellipsis-${i}` : pg"
					type="button"
					:disabled="pg === '…' || pg === page"
					:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
					class="px-3 py-1.5 rounded-lg text-sm transition-colors disabled:cursor-default"
					:class="
						pg === '…'
							? 'text-gray-400'
							: pg === page
								? 'bg-blue-600 text-white'
								: 'border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800'
					"
					@click="goToPage(pg)"
				>
					{{ pg }}
				</button>
				<button
					type="button"
					data-testid="newsletter-archive-next"
					:disabled="page >= (pagination?.total_pages ?? 1)"
					class="px-3 py-1.5 rounded-lg border border-gray-200 dark:border-gray-700 text-sm disabled:opacity-40 disabled:cursor-not-allowed hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="goToPage(page + 1)"
				>
					{{ t("newsletter.archive.nextPage") }}
				</button>
			</nav>
			<span class="sr-only" data-testid="newsletter-archive-page-info">
				{{ t("newsletter.archive.pageInfo", { page: page, total: pagination?.total_pages ?? 1 }) }}
			</span>
		</div>
	</div>
</template>
