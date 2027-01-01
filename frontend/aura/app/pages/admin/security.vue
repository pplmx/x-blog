<script setup lang="ts">
import {
	disableAdmin2FA,
	enableAdmin2FA,
	regenerateAdminRecoveryCodes,
	setupAdmin2FA,
} from "~~/api/admin/auth";
import { deleteAdminPasskey, getAdminPasskeys } from "~~/api/admin/passkeys";
import { useCurrentAdmin } from "~~/api/admin/users";
import AccountPasskeysPanel from "~~/components/AccountPasskeysPanel.vue";
import AccountTwoFactorPanel from "~~/components/AccountTwoFactorPanel.vue";
import { registerAdminPasskey, stepUpAdminPasskey } from "~~/composables/usePasskeys";
import { useAdminTitle } from "~~/composables/useSeo";

definePageMeta({ layout: "admin" });

const { t } = useLang();
useAdminTitle("admin.security.title");

const { data: admin, refresh } = useCurrentAdmin();
const enabled = computed(() => admin.value?.two_factor_enabled ?? false);

async function enableTwoFactor(password: string, code: string) {
	const result = await enableAdmin2FA(password, code);
	// Recovery codes must still be shown even if the profile refresh fails.
	void refresh().catch(() => undefined);
	return result;
}

async function disableTwoFactor(password: string, code: string) {
	await disableAdmin2FA(password, code);
	void refresh().catch(() => undefined);
}

function registerPasskey(name: string, password: string, code?: string, stepUpToken?: string) {
	return stepUpToken
		? registerAdminPasskey(name, password, code, stepUpToken)
		: registerAdminPasskey(name, password, code);
}

function removePasskey(id: number, password: string, code?: string, stepUpToken?: string) {
	return stepUpToken
		? deleteAdminPasskey(id, password, code, stepUpToken)
		: deleteAdminPasskey(id, password, code);
}
</script>

<template>
	<div class="max-w-2xl">
		<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
			{{ t("admin.security.title") }}
		</h1>
		<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
			{{ t("admin.security.subtitle") }}
		</p>

		<AccountTwoFactorPanel
			class="mt-6"
			:enabled="enabled"
			:setup="setupAdmin2FA"
			:enable="enableTwoFactor"
			:disable="disableTwoFactor"
			:regenerate="regenerateAdminRecoveryCodes"
			:handle-error="() => false"
		/>

		<AccountPasskeysPanel
			class="mt-6"
			step-up-layout
			:require-code="enabled"
			title-key="admin.security.passkeys.title"
			note-key="admin.security.passkeys.description"
			key-prefix="admin.security.passkeys"
			:load="getAdminPasskeys"
			:register="registerPasskey"
			:remove="removePasskey"
			:step-up="stepUpAdminPasskey"
			:handle-error="() => false"
		/>
	</div>
</template>
