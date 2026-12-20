<!--
  Guest reply-email unsubscribe.

  Landed on via the `?token=` link inside a guest reply-email (the per-comment
  token only that email carries). Fires the backend unsubscribe once on the
  token, then shows a clear success/invalid state. No form: the token IS the
  action — clicking the emailed link is the consent revocation, so we do not
  ask for confirmation or credentials (there is no account to log into).

  Route lives at /comment-reply-unsubscribe (flat, NOT under /comments/): a
  child under the existing /comments page nests under it, and without a
  <NuxtPage> in that parent the child route never mounts (Nuxt page-nesting
  gotcha, per the same-dir [id] pattern).
-->
<script setup lang="ts">
import { useTokenAction } from "~~/composables/useTokenAction";

const { t } = useLang();

useSeo(() => ({
	title: t("reader.replyUnsubscribe.seoTitle"),
	description: t("reader.replyUnsubscribe.seoDesc"),
	path: "/comment-reply-unsubscribe",
	// Token action page: nothing here is meant to rank.
	noindex: true,
}));

const { state } = useTokenAction(async (token) => {
	const { unsubscribeGuestReplyNotify } = await import("~~/api/public/comments");
	await unsubscribeGuestReplyNotify(token);
});
// Neutral title until the token is spent successfully; an invalid link must
// not be headed by the success claim "已取消订阅".
const pageTitle = computed(() =>
	state.value === "done"
		? t("reader.replyUnsubscribe.title")
		: t("reader.replyUnsubscribe.seoTitle"),
);
</script>

<template>
	<div class="max-w-md mx-auto px-4 py-12">
		<div
			class="bg-white dark:bg-gray-800 rounded-2xl shadow-xl border border-gray-100 dark:border-gray-700 p-8"
		>
			<div class="text-center mb-6">
				<div
					class="w-16 h-16 rounded-full bg-gradient-to-r from-blue-500 to-indigo-500 flex items-center justify-center mx-auto mb-4"
				>
					<Icon icon="lucide:mail-x" class="w-8 h-8 text-white" />
				</div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ pageTitle }}
				</h1>
			</div>

			<div v-if="state === 'pending'" role="status" class="text-center">
				<Icon icon="lucide:loader-2" class="w-6 h-6 animate-spin text-blue-500 mx-auto" />
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-3">
					{{ t("reader.replyUnsubscribe.processing") }}
				</p>
			</div>

			<div
				v-else-if="state === 'done'"
				role="status"
				class="p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-lg"
			>
				<p class="text-sm text-green-700 dark:text-green-300">
					{{ t("reader.replyUnsubscribe.success") }}
				</p>
			</div>

			<div
				v-else-if="state === 'error'"
				role="status"
				class="p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
			>
				<p class="text-sm text-red-600 dark:text-red-400">
					{{ t("reader.replyUnsubscribe.errors.network") }}
				</p>
			</div>

			<div
				v-else
				role="status"
				class="p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
			>
				<p class="text-sm text-amber-700 dark:text-amber-300">
					{{ t("reader.replyUnsubscribe.invalid") }}
				</p>
			</div>
		</div>
	</div>
</template>
