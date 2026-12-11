<script setup lang="ts">
import { ref } from "vue";
import {
	disableAdmin2FA,
	enableAdmin2FA,
	regenerateAdminRecoveryCodes,
	setupAdmin2FA,
} from "~~/api/admin/auth";
import { useCurrentAdmin } from "~~/api/admin/users";

definePageMeta({ layout: "admin" });

const { t } = useLang();
useHead({ title: computed(() => `${t("admin.security.title")} - X-Blog`) });

const { data: admin, refresh } = useCurrentAdmin();
const enabled = computed(() => admin.value?.two_factor_enabled ?? false);
const busy = ref(false);
const error = ref<string | null>(null);
const enrolling = ref(false);
const secret = ref("");
const qrDataUrl = ref("");
const password = ref("");
const code = ref("");
const recoveryCodes = ref<string[]>([]);
const regenOpen = ref(false);
const regenPassword = ref("");
const regenCode = ref("");
const disablePassword = ref("");
const disableCode = ref("");

async function startSetup() {
	if (busy.value || enabled.value) return;
	busy.value = true;
	error.value = null;
	try {
		const setup = await setupAdmin2FA();
		secret.value = setup.secret;
		const { default: QRCode } = await import("qrcode");
		qrDataUrl.value = await QRCode.toDataURL(setup.otpauth_uri, { margin: 1, width: 192 });
		password.value = "";
		code.value = "";
		enrolling.value = true;
	} catch {
		error.value = t("account.twoFactor.setupFailed");
	} finally {
		busy.value = false;
	}
}

function cancelSetup() {
	enrolling.value = false;
	secret.value = "";
	qrDataUrl.value = "";
	password.value = "";
	code.value = "";
	error.value = null;
}

async function submitEnable() {
	if (busy.value || !password.value || !code.value) return;
	busy.value = true;
	error.value = null;
	try {
		const result = await enableAdmin2FA(password.value, code.value.trim());
		recoveryCodes.value = result.recovery_codes;
		await refresh();
		cancelSetup();
	} catch {
		error.value = t("account.twoFactor.invalidCode");
	} finally {
		busy.value = false;
	}
}

function startRegenerate() {
	regenOpen.value = true;
	regenPassword.value = "";
	regenCode.value = "";
	error.value = null;
}

async function submitRegenerate() {
	if (busy.value || !regenPassword.value || !regenCode.value) return;
	busy.value = true;
	error.value = null;
	try {
		const result = await regenerateAdminRecoveryCodes(regenPassword.value, regenCode.value.trim());
		recoveryCodes.value = result.recovery_codes;
		regenOpen.value = false;
		regenPassword.value = "";
		regenCode.value = "";
	} catch {
		error.value = t("account.twoFactor.regenerateFailed");
	} finally {
		busy.value = false;
	}
}

async function submitDisable() {
	if (busy.value || !disablePassword.value || !disableCode.value) return;
	busy.value = true;
	error.value = null;
	try {
		await disableAdmin2FA(disablePassword.value, disableCode.value.trim());
		recoveryCodes.value = [];
		await refresh();
		disablePassword.value = "";
		disableCode.value = "";
	} catch {
		error.value = t("account.twoFactor.disableFailed");
	} finally {
		busy.value = false;
	}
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

		<section class="mt-6 rounded-xl border border-gray-100 p-5 dark:border-gray-700">
			<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">
				{{ t("account.twoFactor.title") }}
			</h2>
			<p class="mb-4 mt-1 text-xs text-gray-400">{{ t("account.twoFactor.note") }}</p>

			<p v-if="error" role="alert" class="mb-4 text-sm text-red-600 dark:text-red-400">
				{{ error }}
			</p>

			<div v-if="enabled">
				<p
					class="mb-3 inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-3 py-1 text-sm text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300"
				>
					<Icon icon="lucide:shield-check" class="h-4 w-4" aria-hidden="true" />
					{{ t("account.twoFactor.enabledBadge") }}
				</p>
				<div
					v-if="recoveryCodes.length"
					class="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 dark:border-amber-800 dark:bg-amber-900/20"
				>
					<p class="mb-2 text-sm font-medium text-amber-800 dark:text-amber-200">
						{{ t("account.twoFactor.recoveryTitle") }}
					</p>
					<p class="mb-2 text-xs text-amber-700 dark:text-amber-300">
						{{ t("account.twoFactor.recoveryHint") }}
					</p>
					<code
						class="grid grid-cols-1 gap-1 font-mono text-xs text-amber-900 sm:grid-cols-2 dark:text-amber-100"
					>
						<span v-for="recoveryCode in recoveryCodes" :key="recoveryCode">{{
							recoveryCode
						}}</span>
					</code>
				</div>
				<div
					v-if="regenOpen"
					class="mb-4 max-w-sm rounded-lg border border-gray-200 p-3 dark:border-gray-700"
				>
					<p class="mb-2 text-xs text-gray-500 dark:text-gray-400">
						{{ t("account.twoFactor.regenerateHint") }}
					</p>
					<form class="flex flex-col gap-2" @submit.prevent="submitRegenerate">
						<input
							v-model="regenPassword"
							type="password"
							autocomplete="current-password"
							:placeholder="t('account.twoFactor.disablePasswordLabel')"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
						<input
							v-model="regenCode"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							maxlength="64"
							:placeholder="t('account.twoFactor.disableCodeLabel')"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-center font-mono text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
						<div class="flex gap-2">
							<button
								type="submit"
								:disabled="busy || !regenPassword || !regenCode"
								class="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
							>
								{{ t("account.twoFactor.regenerate") }}
							</button>
							<button
								type="button"
								class="text-xs text-gray-500 hover:text-blue-600"
								@click="regenOpen = false"
							>
								{{ t("account.twoFactor.cancel") }}
							</button>
						</div>
					</form>
				</div>
				<button
					v-else
					type="button"
					class="mb-4 text-sm text-blue-600 hover:underline dark:text-blue-400"
					@click="startRegenerate"
				>
					{{ t("account.twoFactor.regenerateStart") }}
				</button>
				<form class="flex max-w-sm flex-col gap-4" @submit.prevent="submitDisable">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.twoFactor.disablePasswordLabel")
						}}</span>
						<input
							v-model="disablePassword"
							type="password"
							autocomplete="current-password"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.twoFactor.disableCodeLabel")
						}}</span>
						<input
							v-model="disableCode"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							maxlength="64"
							:placeholder="t('account.twoFactor.codePlaceholder')"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-center font-mono tracking-[0.5em] text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<button
						type="submit"
						:disabled="busy || !disablePassword || !disableCode"
						class="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-red-700 disabled:opacity-50"
					>
						{{ t("account.twoFactor.disable") }}
					</button>
				</form>
			</div>

			<div v-else-if="enrolling">
				<div class="flex max-w-sm flex-col gap-4">
					<p class="text-sm text-gray-600 dark:text-gray-400">
						{{ t("account.twoFactor.scanHint") }}
					</p>
					<div class="mx-auto">
						<img
							v-if="qrDataUrl"
							:src="qrDataUrl"
							alt=""
							class="rounded-lg border border-gray-200 dark:border-gray-700"
						/>
					</div>
					<div
						class="rounded-lg border border-gray-200 bg-gray-50 p-3 dark:border-gray-700 dark:bg-gray-900"
					>
						<p class="mb-1 text-xs text-gray-500 dark:text-gray-400">
							{{ t("account.twoFactor.secretLabel") }}
						</p>
						<code class="block break-all font-mono text-sm text-gray-800 dark:text-gray-100">
							{{ secret }}
						</code>
					</div>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.twoFactor.enablePasswordLabel")
						}}</span>
						<input
							v-model="password"
							type="password"
							autocomplete="current-password"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.twoFactor.enableCodeLabel")
						}}</span>
						<input
							v-model="code"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							maxlength="64"
							:placeholder="t('account.twoFactor.codePlaceholder')"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-center font-mono tracking-[0.5em] text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<div class="flex items-center gap-3">
						<button
							type="button"
							:disabled="busy || !password || !code"
							class="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-emerald-700 disabled:opacity-50"
							@click="submitEnable"
						>
							{{ t("account.twoFactor.enable") }}
						</button>
						<button
							type="button"
							:disabled="busy"
							class="text-sm text-gray-500 transition-colors hover:text-blue-600"
							@click="cancelSetup"
						>
							{{ t("account.twoFactor.cancel") }}
						</button>
					</div>
				</div>
			</div>

			<div v-else>
				<p class="mb-4 text-sm text-gray-600 dark:text-gray-400">
					{{ t("account.twoFactor.offHint") }}
				</p>
				<button
					type="button"
					:disabled="busy"
					class="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
					@click="startSetup"
				>
					{{ t("account.twoFactor.enableStart") }}
				</button>
			</div>
		</section>
	</div>
</template>
