<script setup lang="ts">
import { onMounted, ref } from "vue";
import {
	disableAdmin2FA,
	enableAdmin2FA,
	regenerateAdminRecoveryCodes,
	setupAdmin2FA,
} from "~~/api/admin/auth";
import { type AdminPasskey, deleteAdminPasskey, getAdminPasskeys } from "~~/api/admin/passkeys";
import { useCurrentAdmin } from "~~/api/admin/users";
import { formatDateTime } from "~~/composables/apiDate";
import { useAdminTitle } from "~~/composables/useSeo";
import {
	isPasskeyCancellation,
	passkeysSupported,
	registerAdminPasskey,
} from "~~/composables/usePasskeys";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();
useAdminTitle("admin.security.title");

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
const passkeys = ref<AdminPasskey[]>([]);
const passkeysLoading = ref(true);
const passkeySupported = ref(false);
const passkeyBusy = ref(false);
const passkeyName = ref("");
const passkeyPassword = ref("");
const passkeyCode = ref("");
const passkeyError = ref<string | null>(null);
const passkeyNotice = ref<string | null>(null);

onMounted(async () => {
	passkeySupported.value = passkeysSupported();
	if (!passkeySupported.value) {
		passkeysLoading.value = false;
		return;
	}
	await loadPasskeys();
});

async function loadPasskeys() {
	passkeysLoading.value = true;
	try {
		passkeys.value = await getAdminPasskeys();
	} catch {
		passkeyError.value = t("admin.security.passkeys.loadFailed");
	} finally {
		passkeysLoading.value = false;
	}
}

async function handleRegisterPasskey() {
	const name = passkeyName.value.trim();
	const currentPassword = passkeyPassword.value;
	const code = enabled.value ? passkeyCode.value.trim() : undefined;
	if (passkeyBusy.value || !name || !currentPassword || (enabled.value && !code)) return;
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		await registerAdminPasskey(name, currentPassword, code);
		passkeyName.value = "";
		passkeyPassword.value = "";
		passkeyCode.value = "";
		passkeyNotice.value = t("admin.security.passkeys.added");
		await loadPasskeys();
	} catch (err) {
		passkeyError.value = isPasskeyCancellation(err)
			? t("admin.security.passkeys.cancelled")
			: t("admin.security.passkeys.addFailed");
	} finally {
		passkeyBusy.value = false;
	}
}

async function handleDeletePasskey(passkey: AdminPasskey) {
	if (passkeyBusy.value) return;
	const currentPassword = passkeyPassword.value;
	const code = enabled.value ? passkeyCode.value.trim() : undefined;
	if (!currentPassword || (enabled.value && !code)) {
		passkeyError.value = t("admin.security.passkeys.stepUpRequired");
		return;
	}
	if (
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(t("admin.security.passkeys.deleteConfirm", { name: passkey.name }))
	) {
		return;
	}
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		await deleteAdminPasskey(passkey.id, currentPassword, code);
		passkeyPassword.value = "";
		passkeyCode.value = "";
		passkeyNotice.value = t("admin.security.passkeys.deleted");
		await loadPasskeys();
	} catch {
		passkeyError.value = t("admin.security.passkeys.deleteFailed");
	} finally {
		passkeyBusy.value = false;
	}
}

function formatPasskeyDate(value: string | null | undefined): string {
	if (!value) return t("admin.security.passkeys.neverUsed");
	return formatDateTime(value, locale.value, { fallback: value });
}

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

		<section class="mt-6 rounded-xl border border-gray-100 p-5 dark:border-gray-700">
			<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">
				{{ t("admin.security.passkeys.title") }}
			</h2>
			<p class="mb-4 mt-1 text-xs text-gray-400">
				{{ t("admin.security.passkeys.description") }}
			</p>
			<p v-if="passkeyError" role="alert" class="mb-3 text-sm text-red-600 dark:text-red-400">
				{{ passkeyError }}
			</p>
			<p
				v-if="passkeyNotice"
				role="status"
				class="mb-3 text-sm text-emerald-600 dark:text-emerald-400"
			>
				{{ passkeyNotice }}
			</p>
			<p v-if="!passkeySupported" class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.security.passkeys.unsupported") }}
			</p>
			<template v-else>
				<div class="mb-4 grid max-w-md gap-3 sm:grid-cols-2">
					<label class="flex flex-col gap-1 text-sm">
						<span>{{ t("admin.security.passkeys.passwordLabel") }}</span>
						<input
							v-model="passkeyPassword"
							data-testid="passkey-password"
							type="password"
							autocomplete="current-password"
							required
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<label v-if="enabled" class="flex flex-col gap-1 text-sm">
						<span>{{ t("admin.security.passkeys.codeLabel") }}</span>
						<input
							v-model="passkeyCode"
							data-testid="passkey-code"
							type="text"
							inputmode="text"
							autocomplete="one-time-code"
							required
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
				</div>
				<p v-if="passkeysLoading" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.security.passkeys.loading") }}
				</p>
				<p v-else-if="!passkeys.length" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("admin.security.passkeys.empty") }}
				</p>
				<ul v-else class="mb-4 space-y-2">
					<li
						v-for="passkey in passkeys"
						:key="passkey.id"
						class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-gray-200 px-3 py-2 text-sm dark:border-gray-700"
					>
						<div>
							<p class="font-medium text-gray-800 dark:text-gray-100">
								{{ passkey.name }}
							</p>
							<p class="text-xs text-gray-500 dark:text-gray-400">
								{{ t("admin.security.passkeys.created") }}:
								{{ formatPasskeyDate(passkey.created_at) }} ·
								{{ t("admin.security.passkeys.lastUsed") }}:
								{{ formatPasskeyDate(passkey.last_used_at) }}
							</p>
						</div>
						<button
							type="button"
							:disabled="passkeyBusy || !passkeyPassword || (enabled && !passkeyCode.trim())"
							class="text-xs text-red-600 hover:underline disabled:opacity-50 dark:text-red-400"
							@click="handleDeletePasskey(passkey)"
						>
							{{ t("admin.security.passkeys.delete") }}
						</button>
					</li>
				</ul>
				<form
					class="flex max-w-md flex-col gap-3 sm:flex-row"
					@submit.prevent="handleRegisterPasskey"
				>
					<label class="flex flex-1 flex-col gap-1 text-sm">
						<span class="sr-only">{{ t("admin.security.passkeys.nameLabel") }}</span>
						<input
							v-model="passkeyName"
							type="text"
							maxlength="100"
							required
							:placeholder="t('admin.security.passkeys.namePlaceholder')"
							class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
						/>
					</label>
					<button
						type="submit"
						:disabled="
							passkeyBusy ||
							!passkeyName.trim() ||
							!passkeyPassword ||
							(enabled && !passkeyCode.trim())
						"
						class="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
					>
						<span v-if="passkeyBusy" class="flex items-center gap-1.5">
							<Icon icon="lucide:loader-2" class="h-4 w-4 animate-spin" aria-hidden="true" />
							{{ t("admin.security.passkeys.adding") }}
						</span>
						<span v-else>{{ t("admin.security.passkeys.add") }}</span>
					</button>
				</form>
			</template>
		</section>
	</div>
</template>
