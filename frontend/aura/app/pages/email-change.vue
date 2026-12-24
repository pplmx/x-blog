<!--
  Reader email-change redemption.

  Landed on via the `?token=` link inside the verification email that the
  account page mailed to the NEW address. Fires the backend confirm once on
  the token: on success the email is swapped, token_version is bumped (every
  prior session is revoked) and a fresh auto-login session is adopted, then we
  route to /account. No form: the emailed link IS the action — the token is the
  credential, and the fallback for a spent link is to re-request from the
  account page. Invalid/used/expired links (400) and a target address that got
  taken while the link sat pending (409) each get their own state; a network
  failure is clearly NOT a spent link (mirrors newsletter/confirm.vue).
-->
<script setup lang="ts">
import { ref } from "vue";

import AuthCard from "~~/components/AuthCard.vue";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useTokenAction } from "~~/composables/useTokenAction";

const readerAuth = useReaderAuth();
const { t } = useLang();
const twoFactorRequired = ref(false);

useSeo(() => ({
	title: t("reader.emailChange.seoTitle"),
	description: t("reader.emailChange.seoDesc"),
	path: "/email-change",
	// Reader auth flows are private surfaces — never index them.
	noindex: true,
}));

// A 400 = invalid/used/expired link, 409 = target taken while pending — both
// business-level answers. Anything else (unreachable backend) stays `error`
// so a live token is not called spent. Navigation runs after `done` is fixed,
// so a rejecting navigateTo cannot overwrite the success state.
const { state } = useTokenAction<"pending" | "done" | "taken" | "invalid" | "error">(
	async (token) => {
		const session = await readerAuth.confirmEmailChange(token);
		twoFactorRequired.value = !session.access_token;
	},
	{
		mapError: (status) => (status === 409 ? "taken" : status === 400 ? "invalid" : "error"),
		onSuccess: async () => {
			if (!twoFactorRequired.value) await navigateTo("/account", { replace: true });
		},
	},
);
</script>

<template>
	<AuthCard
		icon="lucide:mail-check"
		:title="t('reader.emailChange.title')"
		:subtitle="t('reader.emailChange.subtitle')"
		header-margin="mb-6"
	>
		<div v-if="state === 'pending'" role="status" class="text-center">
			<Icon icon="lucide:loader-2" class="w-6 h-6 animate-spin text-blue-500 mx-auto" />
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-3">
				{{ t("reader.emailChange.processing") }}
			</p>
		</div>

		<div
			v-else-if="state === 'done'"
			role="status"
			class="p-4 bg-green-50 dark:bg-green-900/20 border border-green-200 dark:border-green-800 rounded-lg text-center"
		>
			<p class="text-sm text-green-700 dark:text-green-300">
				{{
					t(twoFactorRequired ? "reader.emailChange.twoFactorNote" : "reader.emailChange.success")
				}}
			</p>
			<NuxtLink
				v-if="twoFactorRequired"
				to="/login"
				class="mt-3 inline-block text-sm font-medium text-green-700 dark:text-green-300 hover:underline"
			>
				{{ t("reader.emailChange.goLogin") }}
			</NuxtLink>
		</div>

		<div
			v-else-if="state === 'taken'"
			role="status"
			class="p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
		>
			<p class="text-sm text-amber-700 dark:text-amber-300">
				{{ t("reader.emailChange.taken") }}
			</p>
		</div>

		<div
			v-else-if="state === 'error'"
			role="status"
			class="p-4 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
		>
			<p class="text-sm text-red-600 dark:text-red-400">
				{{ t("reader.emailChange.errors.network") }}
			</p>
		</div>

		<div
			v-else
			role="status"
			class="p-4 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
		>
			<p class="text-sm text-amber-700 dark:text-amber-300">
				{{ t("reader.emailChange.invalid") }}
			</p>
		</div>

		<div
			v-if="state === 'taken' || state === 'invalid'"
			class="mt-6 pt-6 border-t border-gray-200 dark:border-gray-700 text-center"
		>
			<NuxtLink to="/account" class="text-sm text-gray-500 hover:text-blue-600 transition-colors">
				← {{ t("reader.emailChange.backToAccount") }}
			</NuxtLink>
		</div>
	</AuthCard>
</template>
