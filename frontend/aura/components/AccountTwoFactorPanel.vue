<script setup lang="ts">
import { computed, ref, watch } from "vue";

import {
	disableReader2FA,
	enableReader2FA,
	regenerateReaderRecoveryCodes,
	setupReader2FA,
} from "~~/api/reader/account";
import { useLang } from "~~/composables/useLang";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderStaleSession } from "~~/composables/useReaderStaleSession";

const props = withDefaults(
	defineProps<{
		/** Override the reader profile flag (e.g. the admin security page). */
		enabled?: boolean | null;
		setup?: () => Promise<{ secret: string; otpauth_uri: string }>;
		enable?: (password: string, code: string) => Promise<{ recovery_codes: string[] }>;
		disable?: (password: string, code: string) => Promise<unknown>;
		regenerate?: (password: string, code: string) => Promise<{ recovery_codes: string[] }>;
		handleError?: (err: unknown) => boolean;
	}>(),
	{ enabled: null },
);

const { t } = useLang();
const { reader, setProfile } = useReaderAuth();
const { handleStaleSession } = useReaderStaleSession();

const localEnabled = ref<boolean | null>(null);
watch(
	() => props.enabled,
	(value) => {
		if (value !== null && value !== undefined) localEnabled.value = value;
	},
);
const twoFactorEnabled = computed(
	() => localEnabled.value ?? props.enabled ?? reader.value?.two_factor_enabled ?? false,
);

function handlePanelError(err: unknown): boolean {
	return props.handleError ? props.handleError(err) : handleStaleSession(err);
}
const twoFactorBusy = ref(false);
const twoFactorError = ref<string | null>(null);
const twoFactorEnrolling = ref(false);
const twoFactorSetupSecret = ref("");
const twoFactorSetupUri = ref("");
const twoFactorQrDataUrl = ref("");
const twoFactorSetupPw = ref("");
const twoFactorSetupCode = ref("");
const twoFactorRecoveryCodes = ref<string[]>([]);
const twoFactorRegenOpen = ref(false);
const twoFactorRegenPw = ref("");
const twoFactorRegenCode = ref("");
const twoFactorDisablePw = ref("");
const twoFactorDisableCode = ref("");

async function startTwoFactorSetup() {
	if (twoFactorBusy.value || twoFactorEnabled.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const setup = await (props.setup ? props.setup() : setupReader2FA());
		twoFactorSetupSecret.value = setup.secret;
		twoFactorSetupUri.value = setup.otpauth_uri;
		const { default: QRCode } = await import("qrcode");
		twoFactorQrDataUrl.value = await QRCode.toDataURL(setup.otpauth_uri, { margin: 1, width: 192 });
		twoFactorSetupPw.value = "";
		twoFactorSetupCode.value = "";
		twoFactorEnrolling.value = true;
	} catch (err) {
		handlePanelError(err);
		twoFactorError.value = t("account.twoFactor.setupFailed");
	} finally {
		twoFactorBusy.value = false;
	}
}

function cancelTwoFactorEnroll() {
	twoFactorEnrolling.value = false;
	twoFactorSetupSecret.value = "";
	twoFactorSetupUri.value = "";
	twoFactorQrDataUrl.value = "";
	twoFactorSetupCode.value = "";
	twoFactorError.value = null;
}

async function submitTwoFactorEnable() {
	if (twoFactorBusy.value || !twoFactorSetupPw.value || !twoFactorSetupCode.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const password = twoFactorSetupPw.value;
		const code = twoFactorSetupCode.value.trim();
		let result: { recovery_codes: string[] };
		if (props.enable) {
			result = await props.enable(password, code);
		} else {
			const enabledResult = await enableReader2FA(password, code);
			setProfile(enabledResult.reader);
			result = enabledResult;
		}
		twoFactorRecoveryCodes.value = result.recovery_codes;
		localEnabled.value = true;
		twoFactorEnrolling.value = false;
		twoFactorSetupSecret.value = "";
		twoFactorSetupUri.value = "";
		twoFactorQrDataUrl.value = "";
		twoFactorSetupPw.value = "";
		twoFactorSetupCode.value = "";
	} catch (err) {
		if (handlePanelError(err)) return;
		twoFactorError.value = t("account.twoFactor.invalidCode");
	} finally {
		twoFactorBusy.value = false;
	}
}

function startTwoFactorRegenerate() {
	twoFactorRegenOpen.value = true;
	twoFactorRegenPw.value = "";
	twoFactorRegenCode.value = "";
	twoFactorError.value = null;
}

async function submitTwoFactorRegenerate() {
	if (twoFactorBusy.value || !twoFactorRegenPw.value || !twoFactorRegenCode.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const password = twoFactorRegenPw.value;
		const code = twoFactorRegenCode.value.trim();
		const result = props.regenerate
			? await props.regenerate(password, code)
			: await regenerateReaderRecoveryCodes(password, code);
		twoFactorRecoveryCodes.value = result.recovery_codes;
		twoFactorRegenOpen.value = false;
		twoFactorRegenPw.value = "";
		twoFactorRegenCode.value = "";
	} catch (err) {
		if (handlePanelError(err)) return;
		twoFactorError.value = t("account.twoFactor.regenerateFailed");
	} finally {
		twoFactorBusy.value = false;
	}
}

async function submitTwoFactorDisable() {
	if (twoFactorBusy.value || !twoFactorDisablePw.value || !twoFactorDisableCode.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const password = twoFactorDisablePw.value;
		const code = twoFactorDisableCode.value.trim();
		if (props.disable) {
			await props.disable(password, code);
		} else {
			setProfile(await disableReader2FA(password, code));
		}
		twoFactorRecoveryCodes.value = [];
		localEnabled.value = false;
		twoFactorDisablePw.value = "";
		twoFactorDisableCode.value = "";
	} catch (err) {
		if (handlePanelError(err)) return;
		twoFactorError.value = t("account.twoFactor.disableFailed");
	} finally {
		twoFactorBusy.value = false;
	}
}
</script>

<template>
	<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
		<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
			{{ t("account.twoFactor.title") }}
		</h2>
		<p class="text-xs text-gray-400 mb-4">{{ t("account.twoFactor.note") }}</p>

		<p v-if="twoFactorError" role="alert" class="mb-4 text-sm text-red-600 dark:text-red-400">
			{{ twoFactorError }}
		</p>

		<!-- Enabled: status + the disable form (password AND code) -->
		<div v-if="twoFactorEnabled">
			<p
				class="mb-3 inline-flex items-center gap-1.5 rounded-full bg-emerald-100 dark:bg-emerald-900/40 px-3 py-1 text-sm text-emerald-700 dark:text-emerald-300"
			>
				<Icon icon="lucide:shield-check" class="w-4 h-4" aria-hidden="true" role="presentation" />
				{{ t("account.twoFactor.enabledBadge") }}
			</p>
			<div
				v-if="twoFactorRecoveryCodes.length"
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
					<span v-for="recoveryCode in twoFactorRecoveryCodes" :key="recoveryCode">{{
						recoveryCode
					}}</span>
				</code>
			</div>
			<div
				v-if="twoFactorRegenOpen"
				class="mb-4 flex max-w-sm flex-col gap-2 rounded-lg border border-gray-200 p-3 dark:border-gray-700"
			>
				<p class="text-xs text-gray-500 dark:text-gray-400">
					{{ t("account.twoFactor.regenerateHint") }}
				</p>
				<form class="flex flex-col gap-2" @submit.prevent="submitTwoFactorRegenerate">
					<input
						v-model="twoFactorRegenPw"
						type="password"
						autocomplete="current-password"
						:placeholder="t('account.twoFactor.disablePasswordLabel')"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
					<input
						v-model="twoFactorRegenCode"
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
							:disabled="twoFactorBusy || !twoFactorRegenPw || !twoFactorRegenCode"
							class="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
						>
							{{ t("account.twoFactor.regenerate") }}
						</button>
						<button
							type="button"
							class="text-xs text-gray-500 hover:text-blue-600"
							@click="twoFactorRegenOpen = false"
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
				@click="startTwoFactorRegenerate"
			>
				{{ t("account.twoFactor.regenerateStart") }}
			</button>
			<form class="flex flex-col gap-4 max-w-sm" @submit.prevent="submitTwoFactorDisable">
				<label class="flex flex-col gap-1.5 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.twoFactor.disablePasswordLabel")
					}}</span>
					<input
						v-model="twoFactorDisablePw"
						type="password"
						autocomplete="current-password"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
					/>
				</label>
				<label class="flex flex-col gap-1.5 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.twoFactor.disableCodeLabel")
					}}</span>
					<input
						v-model="twoFactorDisableCode"
						type="text"
						inputmode="numeric"
						autocomplete="one-time-code"
						maxlength="64"
						:placeholder="t('account.twoFactor.codePlaceholder')"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 text-center tracking-[0.5em] font-mono"
					/>
				</label>
				<div>
					<button
						type="submit"
						:disabled="twoFactorBusy || !twoFactorDisablePw || !twoFactorDisableCode"
						class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-red-600 hover:bg-red-700 transition-colors disabled:opacity-50"
					>
						{{ t("account.twoFactor.disable") }}
					</button>
				</div>
			</form>
		</div>

		<!-- Enrolling: QR + secret + verify code -->
		<div v-else-if="twoFactorEnrolling">
			<div class="flex flex-col gap-4 max-w-sm">
				<p class="text-sm text-gray-600 dark:text-gray-400">
					{{ t("account.twoFactor.scanHint") }}
				</p>
				<div class="mx-auto">
					<img
						v-if="twoFactorQrDataUrl"
						:src="twoFactorQrDataUrl"
						alt=""
						class="rounded-lg border border-gray-200 dark:border-gray-700"
					/>
				</div>
				<div
					class="rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900 p-3"
				>
					<p class="text-xs text-gray-500 dark:text-gray-400 mb-1">
						{{ t("account.twoFactor.secretLabel") }}
					</p>
					<code class="block break-all font-mono text-sm text-gray-800 dark:text-gray-100">
						{{ twoFactorSetupSecret }}
					</code>
				</div>
				<label class="flex flex-col gap-1.5 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.twoFactor.enablePasswordLabel")
					}}</span>
					<input
						v-model="twoFactorSetupPw"
						type="password"
						autocomplete="current-password"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
					/>
					<span class="text-xs text-gray-400">{{ t("account.twoFactor.enablePasswordHint") }}</span>
				</label>
				<label class="flex flex-col gap-1.5 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.twoFactor.enableCodeLabel")
					}}</span>
					<input
						v-model="twoFactorSetupCode"
						type="text"
						inputmode="numeric"
						autocomplete="one-time-code"
						maxlength="64"
						:placeholder="t('account.twoFactor.codePlaceholder')"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 text-center tracking-[0.5em] font-mono"
					/>
				</label>
				<div class="flex items-center gap-3">
					<button
						type="button"
						:disabled="twoFactorBusy || !twoFactorSetupPw || !twoFactorSetupCode"
						class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-emerald-600 hover:bg-emerald-700 transition-colors disabled:opacity-50"
						@click="submitTwoFactorEnable"
					>
						{{ t("account.twoFactor.enable") }}
					</button>
					<button
						type="button"
						:disabled="twoFactorBusy"
						class="text-sm text-gray-500 hover:text-blue-600 transition-colors"
						@click="cancelTwoFactorEnroll"
					>
						{{ t("account.twoFactor.cancel") }}
					</button>
				</div>
			</div>
		</div>

		<!-- Off: the enable trigger -->
		<div v-else>
			<p class="mb-4 text-sm text-gray-600 dark:text-gray-400">
				{{ t("account.twoFactor.offHint") }}
			</p>
			<button
				type="button"
				:disabled="twoFactorBusy"
				class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
				@click="startTwoFactorSetup"
			>
				{{ t("account.twoFactor.enableStart") }}
			</button>
		</div>
	</section>
</template>
