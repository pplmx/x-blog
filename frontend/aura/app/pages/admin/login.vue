<!--
  Admin Login Page
  Migrated from Next.js /app/admin/login/page.tsx to Nuxt 4 / Vue 3.
  Uses useAdminAuth composable for token storage + navigation.
-->
<script setup lang="ts">
import { ref } from "vue";
import { adminLogin2FA } from "~~/api/admin/auth";
import { getCurrentAdmin } from "~~/api/admin/users";
import { adminLoginRequest, useAdminAuth } from "~~/composables/useAdminAuth";
import { useConditionalPasskey } from "~~/composables/useConditionalPasskey";
import {
	isPasskeyCancellation,
	loginWithPasskey,
	loginWithPasskey2FA,
} from "~~/composables/usePasskeys";
import { useAdminTitle } from "~~/composables/useSeo";
import { getSafeStorage, writeStoredValue } from "~~/utils/safeStorage";

definePageMeta({ layout: "admin" });

const { t } = useLang();

useAdminTitle("admin.login.seoTitle");

const { login } = useAdminAuth();
const username = ref("");
const password = ref("");
const error = ref<string | null>(null);
const isPending = ref(false);
const twoFactorStep = ref(false);
const mfaToken = ref("");
const twoFactorCode = ref("");
const totpAvailable = ref(true);
const twoFactorPasskeyAvailable = ref(false);
const passkeyPending = ref(false);
let conditionalAccessToken: string | null = null;
const {
	supported: passkeyAvailable,
	available: conditionalPasskeyAvailable,
	stop: stopConditionalPasskey,
} = useConditionalPasskey({
	enabled: () => !twoFactorStep.value && !isPending.value && !passkeyPending.value,
	login: async (signal) => {
		const result = await loginWithPasskey({ mediation: "conditional", signal });
		if (!result.access_token) return false;
		conditionalAccessToken = result.access_token;
		return true;
	},
	onSuccess: async () => {
		error.value = null;
		await completeLogin(conditionalAccessToken ?? "");
	},
	onRejected: () => {
		error.value = t("admin.login.errors.passkeyFailed");
	},
	onError: () => {
		error.value = t("admin.login.errors.passkeyFailed");
	},
	setPending: (pending) => {
		passkeyPending.value = pending;
	},
});

// Session-expired return landing: the transport's admin-401 handler
// carries the path the operator was editing via ?next= when their session died
// mid-work. Honor it after login so they land back on the draft instead of the
// bare posts list — but only same-origin internal admin paths (no open
// redirect through an absolute/external value).
const route = useRoute();
const postLoginTarget = computed(() => {
	const n = route.query.next;
	if (typeof n !== "string" || !n) return "/admin/posts";
	if (!n.startsWith("/admin/") || n.startsWith("//") || n.includes("://")) return "/admin/posts";
	return n;
});
// A ?next= internal-admin-path means the admin-401 handler bounced an operator
// whose session died mid-work — surface the "session expired" notice.
const hasSessionExpiredNotice = computed(
	() => postLoginTarget.value !== "/admin/posts" && !!route.query.next,
);

async function handleLogin() {
	// The submit button is disabled while pending, but a redundant submit event
	// (Enter then click, or a double fire before the disabled state paints)
	// would otherwise issue two login requests — same re-entry guard the reader
	// login carries (app/pages/login.vue, deep-dive finding).
	if (isPending.value || passkeyPending.value) return;
	if (!(username.value && password.value)) return;
	stopConditionalPasskey();

	error.value = null;
	isPending.value = true;

	try {
		const { data, error: fetchError } = await adminLoginRequest(username.value, password.value);

		if (fetchError.value) {
			error.value = t("admin.login.errors.invalidCredentials");
			return;
		}

		if (data.value?.two_factor_required && data.value.mfa_token) {
			mfaToken.value = data.value.mfa_token;
			twoFactorStep.value = true;
			twoFactorCode.value = "";
			totpAvailable.value = data.value.totp_available !== false;
			twoFactorPasskeyAvailable.value =
				data.value.passkey_available === true && passkeyAvailable.value;
			return;
		}

		if (data.value?.access_token) {
			await completeLogin(data.value.access_token);
		} else {
			error.value = t("admin.login.errors.noToken");
		}
	} catch {
		error.value = t("admin.login.errors.network");
	} finally {
		isPending.value = false;
	}
}

async function handlePasskeyLogin() {
	if (isPending.value || passkeyPending.value) return;
	stopConditionalPasskey();
	error.value = null;
	passkeyPending.value = true;
	try {
		const result = await loginWithPasskey();
		if (result.access_token) {
			await completeLogin(result.access_token);
		} else {
			error.value = t("admin.login.errors.passkeyFailed");
		}
	} catch (err) {
		error.value = isPasskeyCancellation(err)
			? t("admin.login.errors.passkeyCancelled")
			: t("admin.login.errors.passkeyFailed");
	} finally {
		passkeyPending.value = false;
	}
}

async function completeLogin(accessToken: string) {
	login(accessToken);
	// Persist the admin role so the role-aware UI (admin layout) can hide
	// superuser-only sections for editors. Read from /me (authoritative);
	// on failure keep a superuser default (the backend enforces anyway).
	try {
		if (getSafeStorage()) {
			writeStoredValue("admin_role", "superuser");
			const me = await getCurrentAdmin().catch(() => null);
			if (me?.role) writeStoredValue("admin_role", me.role);
		}
	} catch {
		/* keep superuser default */
	}
	await navigateTo(postLoginTarget.value, { replace: true });
}

async function handleTwoFactorPasskey() {
	if (isPending.value || passkeyPending.value || !mfaToken.value) return;
	error.value = null;
	passkeyPending.value = true;
	try {
		const result = await loginWithPasskey2FA(mfaToken.value);
		if (result.access_token) {
			await completeLogin(result.access_token);
		} else {
			error.value = t("admin.login.errors.passkeyFailed");
		}
	} catch (err) {
		error.value = isPasskeyCancellation(err)
			? t("admin.login.errors.passkeyCancelled")
			: t("admin.login.errors.passkeyFailed");
	} finally {
		passkeyPending.value = false;
	}
}

async function handleTwoFactorLogin() {
	if (isPending.value || !mfaToken.value || !twoFactorCode.value) return;
	error.value = null;
	isPending.value = true;
	try {
		const result = await adminLogin2FA(mfaToken.value, twoFactorCode.value.trim());
		if (!result.access_token) {
			error.value = t("admin.login.errors.invalidCode");
			return;
		}
		await completeLogin(result.access_token);
	} catch {
		error.value = t("admin.login.errors.invalidCode");
	} finally {
		isPending.value = false;
	}
}

function cancelTwoFactor() {
	twoFactorStep.value = false;
	mfaToken.value = "";
	twoFactorCode.value = "";
	totpAvailable.value = true;
	twoFactorPasskeyAvailable.value = false;
	error.value = null;
}
</script>

<template>
	<div class="w-full max-w-md">
		<div
			class="bg-white dark:bg-gray-800 rounded-2xl shadow-xl border border-gray-100 dark:border-gray-700 p-8"
		>
			<div class="text-center mb-8">
				<div
					class="w-16 h-16 rounded-full bg-gradient-to-r from-blue-500 to-indigo-500 flex items-center justify-center mx-auto mb-4"
				>
					<Icon icon="lucide:lock" class="w-8 h-8 text-white" />
				</div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{ t("admin.login.title") }}
				</h1>
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
					{{ t("admin.login.subtitle") }}
				</p>
			</div>

			<!-- Session-expired notice: the transport's admin-401 handler
           redirected here with ?next= when the session died mid-edit. Surface
           why the operator was bounced instead of an unexplained login. -->
			<div
				v-if="hasSessionExpiredNotice"
				role="status"
				class="mb-4 p-3 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg"
			>
				<p class="text-sm text-amber-700 dark:text-amber-300">
					<Icon icon="lucide:clock" class="w-4 h-4 inline mr-1" />
					{{ t("admin.login.sessionExpired") }}
				</p>
			</div>

			<form v-if="!twoFactorStep" @submit.prevent="handleLogin" class="space-y-5">
				<div>
					<label
						for="admin-username"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
						>{{ t("admin.login.username") }}
					</label>
					<input
						id="admin-username"
						v-model="username"
						type="text"
						:autocomplete="conditionalPasskeyAvailable ? 'username webauthn' : 'username'"
						:placeholder="t('admin.login.usernamePlaceholder')"
						required
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
					/>
				</div>

				<div>
					<label
						for="admin-password"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
						>{{ t("admin.login.password") }}
					</label>
					<input
						id="admin-password"
						v-model="password"
						type="password"
						autocomplete="current-password"
						:placeholder="t('admin.login.passwordPlaceholder')"
						required
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
					/>
				</div>

				<div
					v-if="error"
					class="p-3 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
				>
					<p class="text-sm text-red-600 dark:text-red-400">
						{{ error }}
					</p>
				</div>

				<button
					type="submit"
					:disabled="isPending || passkeyPending || !username || !password"
					class="w-full py-3 px-4 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 disabled:opacity-50 disabled:cursor-not-allowed transition-all shadow-md shadow-blue-500/20"
				>
					<span v-if="isPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.login.loggingIn") }}
					</span>
					<span v-else>{{ t("admin.login.login") }}</span>
				</button>
			</form>

			<template v-if="!twoFactorStep && passkeyAvailable">
				<div class="my-5 flex items-center gap-3 text-xs text-gray-400">
					<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
					{{ t("admin.login.or") }}
					<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
				</div>
				<button
					type="button"
					data-testid="passkey-login"
					:disabled="isPending || passkeyPending"
					class="w-full py-3 px-4 rounded-xl border border-gray-200 dark:border-gray-600 text-gray-700 dark:text-gray-200 font-medium hover:border-blue-500 hover:text-blue-600 dark:hover:text-blue-300 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
					@click="handlePasskeyLogin"
				>
					<span v-if="passkeyPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.login.passkeyLoggingIn") }}
					</span>
					<span v-else class="flex items-center justify-center gap-2">
						<Icon icon="lucide:fingerprint" class="w-4 h-4" />
						{{ t("admin.login.passkeyLogin") }}
					</span>
				</button>
			</template>

			<form v-if="twoFactorStep" @submit.prevent="handleTwoFactorLogin" class="space-y-5">
				<p class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.login.twoFactorSubtitle") }}
				</p>
				<div v-if="totpAvailable">
					<label
						for="admin-two-factor-code"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
						>{{ t("admin.login.twoFactorCode") }}
					</label>
					<input
						id="admin-two-factor-code"
						v-model="twoFactorCode"
						type="text"
						inputmode="numeric"
						autocomplete="one-time-code"
						maxlength="64"
						required
						:placeholder="t('admin.login.twoFactorCodePlaceholder')"
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors text-center tracking-[0.5em] font-mono"
					/>
				</div>
				<div
					v-if="error"
					class="p-3 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
				>
					<p class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
				</div>
				<button
					v-if="totpAvailable"
					type="submit"
					:disabled="isPending || !twoFactorCode"
					class="w-full py-3 px-4 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 disabled:opacity-50 disabled:cursor-not-allowed transition-all shadow-md shadow-blue-500/20"
				>
					<span v-if="isPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.login.verifying") }}
					</span>
					<span v-else>{{ t("admin.login.verify") }}</span>
				</button>
				<button
					v-if="twoFactorPasskeyAvailable"
					type="button"
					data-testid="admin-passkey-2fa"
					:disabled="isPending || passkeyPending"
					class="w-full py-3 px-4 rounded-xl border border-gray-200 dark:border-gray-600 text-gray-700 dark:text-gray-200 font-medium hover:border-blue-500 hover:text-blue-600 dark:hover:text-blue-300 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
					@click="handleTwoFactorPasskey"
				>
					<span v-if="passkeyPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("admin.login.passkeyLoggingIn") }}
					</span>
					<span v-else class="flex items-center justify-center gap-2">
						<Icon icon="lucide:fingerprint" class="w-4 h-4" />
						{{ t("admin.login.passkeyVerify") }}
					</span>
				</button>
				<button
					type="button"
					class="w-full text-sm text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-300"
					@click="cancelTwoFactor"
				>
					{{ t("admin.login.twoFactorBack") }}
				</button>
			</form>

			<div class="mt-6 pt-6 border-t border-gray-200 dark:border-gray-700 text-center">
				<NuxtLink
					to="/"
					class="text-sm text-gray-600 dark:text-gray-300 hover:text-blue-600 dark:hover:text-blue-300 transition-colors"
				>
					← {{ t("admin.login.backToBlog") }}
				</NuxtLink>
			</div>
		</div>
	</div>
</template>

<!--
  Page layout is set via definePageMeta({ layout: "admin" }) in <script setup>
  (Nuxt 4 removed the Options-API `layout` property). The admin layout renders
  the login card without the sidebar and handles the unauth redirect.
-->
