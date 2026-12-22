<!--
  Guest newsletter confirmation.

  Landed on via the `?token=` link inside the double opt-in confirmation email
  (the per-subscriber token only that email carries). Fires the backend confirm
  once on the token, then shows a clear success/invalid state. No form: the
  token IS the action — clicking the emailed link is the consent grant, so we
  do not ask for confirmation or credentials (there is no account to log into).

  Route lives at /newsletter/confirm (flat, NOT under a newsletter.vue parent):
  the only page files in this directory are confirm.vue and unsubscribe.vue,
  so neither nests under anything — no <NuxtPage> needed.
-->
<script setup lang="ts">
import AuthCard from "~~/components/AuthCard.vue";
import { useConfirmTokenAction } from "~~/composables/useConfirmTokenAction";

const { t } = useLang();

useSeo(() => ({
	title: t("newsletter.confirm.seoTitle"),
	description: t("newsletter.confirm.seoDesc"),
	path: "/newsletter/confirm",
	// Token action page: nothing here is meant to rank.
	noindex: true,
}));

const {
	state,
	digestOn,
	digestToggling,
	digestToggleError,
	digestRenderKey,
	setDigest,
	digestLanguage,
	digestLanguageSaving,
	digestLanguageError,
	digestLanguageRenderKey,
	setDigestLanguage,
} = useConfirmTokenAction({
	confirm: async (token) => {
		const { confirmNewsletter } = await import("~~/api/public/newsletter");
		return confirmNewsletter(token);
	},
	setDigest: async (token, enabled) => {
		const { setNewsletterDigest } = await import("~~/api/public/newsletter");
		await setNewsletterDigest(token, enabled);
	},
	setDigestLanguage: async (token, language) => {
		const { setNewsletterDigestLanguage } = await import("~~/api/public/newsletter");
		await setNewsletterDigestLanguage(token, language);
	},
});
</script>

<template>
	<AuthCard icon="lucide:mail-check" :title="t('newsletter.confirm.title')" header-margin="mb-6">
		<div v-if="state === 'pending'" role="status" class="text-center">
			<Icon icon="lucide:loader-2" class="w-6 h-6 animate-spin text-blue-500 mx-auto" />
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-3">
				{{ t("newsletter.confirm.processing") }}
			</p>
		</div>

		<div
			v-else-if="state === 'done'"
			class="p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-lg"
		>
			<!-- The success line alone is the live region; the operable cadence
             checkbox sits OUTSIDE it, so AT never re-announces the control. -->
			<p role="status" class="text-sm text-green-700 dark:text-green-300">
				{{ t("newsletter.confirm.success") }}
			</p>
			<label
				class="mt-4 flex items-center gap-2 text-sm text-gray-600 dark:text-gray-300 cursor-pointer"
			>
				<input
					type="checkbox"
					class="accent-blue-600"
					:key="digestRenderKey"
					:checked="digestOn"
					:disabled="digestToggling"
					@change="(e: Event) => setDigest((e.target as HTMLInputElement).checked)"
				/>
				{{ t("newsletter.confirm.digestWeekly") }}
			</label>
			<p v-if="digestToggling" role="status" class="text-xs text-gray-500 dark:text-gray-400 mt-1">
				{{ t("newsletter.confirm.digestSaving") }}
			</p>
			<p v-if="digestToggleError" role="alert" class="text-xs text-red-600 dark:text-red-400 mt-1">
				{{ t("newsletter.confirm.digestError") }}
			</p>
			<label
				v-if="digestOn"
				class="mt-3 flex flex-wrap items-center gap-2 text-sm text-gray-600 dark:text-gray-300"
			>
				<span>{{ t("newsletter.confirm.digestLanguage") }}</span>
				<select
					data-testid="newsletter-confirm-language"
					:key="digestLanguageRenderKey"
					:value="digestLanguage ?? 'all'"
					:disabled="digestLanguageSaving"
					class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-xs text-gray-700 dark:text-gray-200"
					@change="
						(e: Event) => {
							const value = (e.target as HTMLSelectElement).value;
							void setDigestLanguage(value === 'all' ? null : (value as 'zh' | 'en'));
						}
					"
				>
					<option value="all">{{ t("newsletter.confirm.digestLanguageAll") }}</option>
					<option value="zh">{{ t("newsletter.confirm.digestLanguageZh") }}</option>
					<option value="en">{{ t("newsletter.confirm.digestLanguageEn") }}</option>
				</select>
			</label>
			<p
				v-if="digestLanguageSaving"
				role="status"
				class="text-xs text-gray-500 dark:text-gray-400 mt-1"
			>
				{{ t("newsletter.confirm.digestSaving") }}
			</p>
			<p
				v-if="digestLanguageError"
				role="alert"
				class="text-xs text-red-600 dark:text-red-400 mt-1"
			>
				{{ t("newsletter.confirm.digestError") }}
			</p>
		</div>

		<div
			v-else-if="state === 'unsubscribed'"
			role="status"
			class="p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
		>
			<!-- A replayed confirm link on a deliberately-unsubscribed address is
             a business-level 400 — the holder must re-subscribe,
             not retry this (now dead) link. -->
			<p class="text-sm text-amber-700 dark:text-amber-300">
				{{ t("newsletter.confirm.unsubscribed") }}
			</p>
		</div>

		<div
			v-else-if="state === 'error'"
			role="status"
			class="p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
		>
			<p class="text-sm text-red-600 dark:text-red-400">
				{{ t("newsletter.confirm.errors.network") }}
			</p>
		</div>

		<div
			v-else
			role="status"
			class="p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
		>
			<p class="text-sm text-amber-700 dark:text-amber-300">
				{{ t("newsletter.confirm.invalid") }}
			</p>
		</div>
	</AuthCard>
</template>
