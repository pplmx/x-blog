<!--
  Guest thread-follow confirmation.

  Landed on via the `?token=` link inside the double opt-in confirmation email
  for a guest thread-follow (the per-subscription token only that email
  carries). Fires the backend confirm once on the token, then shows a clear
  success/invalid state. No form: the token IS the action — clicking the
  emailed link is the consent grant, so we do not ask for confirmation or
  credentials (there is no account to log into). Mirrors newsletter/confirm.vue.

  Route lives at /comment-subscribe/confirm (flat directory, no parent page) —
  the comment-subscribe/ dir holds only confirm.vue and unsubscribe.vue, so
  neither nests under anything (no <NuxtPage> needed).
-->
<script setup lang="ts">
import { computed } from "vue";

import { useConfirmTokenAction } from "~~/composables/useConfirmTokenAction";

const { t } = useLang();

useSeo(() => ({
	title: t("reader.commentSubscribe.confirmSeoTitle"),
	description: t("reader.commentSubscribe.confirmSeoDesc"),
	path: "/comment-subscribe/confirm",
	// Token action page: nothing here is meant to rank.
	noindex: true,
}));

const { state, digestOn, digestToggling, digestToggleError, digestRenderKey, setDigest } =
	useConfirmTokenAction({
		confirm: async (token) => {
			const { confirmGuestThreadSubscription } = await import("~~/api/public/comments");
			return confirmGuestThreadSubscription(token);
		},
		setDigest: async (token, enabled) => {
			const { setGuestThreadDigest } = await import("~~/api/public/comments");
			await setGuestThreadDigest(token, enabled);
		},
	});

// The success heading must not appear before the token actually confirmed:
// an invalid or spent link would otherwise read "已订阅该讨论" directly above
// the "link is not valid" message.
const pageTitle = computed(() =>
	state.value === "done"
		? t("reader.commentSubscribe.confirmTitle")
		: t("reader.commentSubscribe.confirmSeoTitle"),
);
</script>

<template>
	<div class="max-w-md mx-auto px-4 py-12">
		<div
			class="rounded-2xl shadow-xl border border-gray-100 dark:border-gray-700 bg-white dark:bg-gray-800 p-8 text-center"
		>
			<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
				{{ pageTitle }}
			</h1>

			<div v-if="state === 'pending'" role="status" class="mt-3">
				<Icon icon="lucide:loader-2" class="w-6 h-6 animate-spin text-blue-500 mx-auto" />
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-3">
					{{ t("reader.commentSubscribe.confirmProcessing") }}
				</p>
			</div>
			<div v-else-if="state === 'done'" class="mt-3">
				<!-- The success line alone is the live region; the operable
					 cadence checkbox sits OUTSIDE it, so AT never re-announces
					 the control (newsletter confirm parity). -->
				<p role="status" class="text-sm text-emerald-700 dark:text-emerald-400">
					{{ t("reader.commentSubscribe.confirmSuccess") }}
				</p>
				<label
					class="mt-4 inline-flex items-center gap-2 text-sm text-gray-600 dark:text-gray-300 cursor-pointer"
				>
					<input
						type="checkbox"
						class="accent-blue-600"
						:key="digestRenderKey"
						:checked="digestOn"
						:disabled="digestToggling"
						@change="(e: Event) => setDigest((e.target as HTMLInputElement).checked)"
					/>
					{{ t("reader.commentSubscribe.confirmDigestWeekly") }}
				</label>
				<p
					v-if="digestToggling"
					role="status"
					class="text-xs text-gray-500 dark:text-gray-400 mt-1"
				>
					{{ t("reader.commentSubscribe.confirmDigestSaving") }}
				</p>
				<p
					v-if="digestToggleError"
					role="alert"
					class="text-xs text-red-600 dark:text-red-400 mt-1"
				>
					{{ t("reader.commentSubscribe.confirmDigestError") }}
				</p>
			</div>
			<p
				v-else-if="state === 'invalid'"
				role="status"
				class="mt-3 text-sm text-amber-700 dark:text-amber-400"
			>
				{{ t("reader.commentSubscribe.confirmInvalid") }}
			</p>
			<p
				v-else-if="state === 'unsubscribed'"
				role="status"
				class="mt-3 text-sm text-amber-700 dark:text-amber-400"
			>
				{{ t("reader.commentSubscribe.confirmUnsubscribed") }}
			</p>
			<p v-else role="status" class="mt-3 text-sm text-red-600 dark:text-red-400">
				{{ t("reader.commentSubscribe.networkError") }}
			</p>
		</div>
	</div>
</template>
