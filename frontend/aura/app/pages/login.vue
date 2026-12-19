<!-- Reader login/register; credentials go to /api/reader/{login,register}, JWT stored by useReaderAuth. -->
<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";

import { useBookmarkSync } from "~~/composables/useBookmarkSync";
import {
	isConditionalPasskeySupported,
	isPasskeyCancellation,
	passkeysSupported,
} from "~~/composables/usePasskeys";
import { useReaderAuth } from "~~/composables/useReaderAuth";

const readerAuth = useReaderAuth();

const { t } = useLang();

// Getter form: an in-app language switch re-evaluates the title/og tags
// (static object froze them in the initial language — deep-dive).
useSeo(() => ({
	title: t("reader.login.seoTitle"),
	description: t("reader.login.seoDesc"),
	path: "/login",
	// Reader auth flows are private surfaces — never index them.
	noindex: true,
}));

const { mergeLocalToCloud } = useBookmarkSync();

const mode = ref<"login" | "register">("login");
const email = ref("");
const password = ref("");
// Typing a long password on a phone keyboard is error-prone; the toggle lets
// the reader verify what they typed without changing the submitted value.
const showPassword = ref(false);
const displayName = ref("");
const error = ref<string | null>(null);
const isPending = ref(false);

// Second step of a 2FA login: after the password proves
// the account, a 2FA-enabled reader is handed a short-lived mfa_token and must
// present a 6-digit authenticator code before any session is stored.
const twoFactorStep = ref(false);
const mfaToken = ref("");
const totpCode = ref("");
const totpAvailable = ref(true);
const passkeyAvailable = ref(false);
const passkeyPending = ref(false);
const passkeySigninAvailable = ref(false);
const conditionalPasskeyAvailable = ref(false);
let conditionalSupported = false;
let conditionalAbort: AbortController | null = null;
let conditionalRun = 0;
let unmounted = false;

function stopConditionalPasskey() {
	conditionalRun += 1;
	conditionalAbort?.abort();
	conditionalAbort = null;
}

async function startConditionalPasskey() {
	if (
		!conditionalSupported ||
		unmounted ||
		mode.value !== "login" ||
		twoFactorStep.value ||
		isPending.value ||
		passkeyPending.value
	) {
		return;
	}
	conditionalAbort?.abort();
	const run = ++conditionalRun;
	const abort = new AbortController();
	conditionalAbort = abort;
	let signedIn = false;
	try {
		await readerAuth.loginWithPasskey({ mediation: "conditional", signal: abort.signal });
		signedIn = true;
	} catch {
		// Conditional autofill is opportunistic: no credential chosen, browser
		// cancellation, or a pre-selection error stays silent. The explicit
		// button surfaces localized errors instead.
		return;
	} finally {
		if (conditionalAbort === abort) conditionalAbort = null;
	}
	if (
		!signedIn ||
		unmounted ||
		run !== conditionalRun ||
		mode.value !== "login" ||
		twoFactorStep.value ||
		isPending.value ||
		passkeyPending.value
	) {
		return;
	}
	passkeyPending.value = true;
	error.value = null;
	try {
		await finishSignedIn();
	} catch {
		error.value = t("reader.login.errors.passkeyFailed");
	} finally {
		passkeyPending.value = false;
	}
}

onMounted(async () => {
	passkeySigninAvailable.value = passkeysSupported();
	if (!passkeySigninAvailable.value) return;
	if (!(await isConditionalPasskeySupported())) return;
	if (unmounted) return;
	conditionalSupported = true;
	conditionalPasskeyAvailable.value = true;
	await nextTick();
	startConditionalPasskey();
});

onBeforeUnmount(() => {
	unmounted = true;
	stopConditionalPasskey();
});

/** Map 401 to localized credentials/2FA text; other errors fall back to backend envelope or generic message. */
function readerAuthErrorMessage(e: unknown): string {
	const status = (e as { statusCode?: number })?.statusCode ?? (e as { status?: number })?.status;
	if (status === 401) {
		return twoFactorStep.value
			? t("reader.login.errors.twoFactorCode")
			: t("reader.login.errors.invalidCredentials");
	}
	if (mode.value === "register" && status === 400) {
		return t("reader.login.errors.emailRegistered");
	}
	const envelope = (e as { data?: { error?: { message?: string } } })?.data?.error?.message;
	if (typeof envelope === "string" && envelope.length > 0) return envelope;
	// The raw ofetch technical string always starts with "[" ([METHOD] "url": …);
	// a rendered message never does, so only surface it when it is not that.
	const message = (e as { message?: unknown } | undefined)?.message;
	if (typeof message === "string" && message.length > 0 && !message.startsWith("[")) return message;
	return t("reader.login.errors.network");
}

// Mode toggle announced to AT (aria-pressed) and, on switching to register,
// focus moves into the newly revealed display-name field so keyboard/AT users
// aren't left wondering where the extra input appeared.
const displayNameInput = ref<HTMLInputElement | null>(null);
function setMode(next: "login" | "register") {
	if (isPending.value || passkeyPending.value || mode.value === next) return;
	if (mode.value === "login") stopConditionalPasskey();
	mode.value = next;
	nextTick(() => {
		if (next === "register") {
			displayNameInput.value?.focus();
		} else if (conditionalSupported) {
			startConditionalPasskey();
		}
	});
}

const route = useRoute();
// Sign in once, land where the reader started: /login?redirect=/account keeps a
// guest on the page that prompted their login instead of always dumping them on
// /bookmarks (the old behavior), which was jarring when the login link came from
// /account, /comments, or a push sign-in prompt. Only same-origin relative paths
// are honored (no open-redirect via an absolute URL).
const redirectTarget = computed(() => {
	const r = route.query.redirect;
	if (typeof r !== "string" || !r) return "/bookmarks";
	// Only same-origin relative paths: reject protocol-relative "//x" AND the
	// WHATWG backslash trick ("/\evil.com" is normalized to "//evil.com" →
	// http://evil.com when navigateTo resolves it — reader-auth deep-dive).
	if (r.startsWith("/") && !r.startsWith("//") && !r.includes("\\")) return r;
	return "/bookmarks";
});

async function finishSignedIn() {
	// Once authenticated, push any local bookmarks up and adopt the merged
	// server list so /bookmarks is consistent post-login.
	await mergeLocalToCloud();
	// Same for liked-post markers: a reader who liked posts while signed-out
	// (or on an old device) keeps those likes — they're now durable cloud rows.
	const { useLikeSync } = await import("~~/composables/useLikeSync");
	await useLikeSync().mergeLocalToCloud();
	navigateTo(redirectTarget.value, { replace: true });
}

async function handleSubmit() {
	// The submit button is disabled while pending, but a redundant submit event
	// (Enter then click, or a double fire before the disabled state paints)
	// would otherwise issue two login/register requests — a duplicate register
	// then fails with a server error the reader can't attribute. Same guard the
	// mode toggle uses (deep-dive finding).
	if (isPending.value || passkeyPending.value) return;
	if (!(email.value && password.value)) return;
	stopConditionalPasskey();
	error.value = null;
	isPending.value = true;
	try {
		if (mode.value === "register") {
			await readerAuth.register(email.value, password.value, displayName.value || undefined);
		} else {
			const res = await readerAuth.login(email.value, password.value);
			// 2FA reader: password accepted, but hold at the code step — no
			// navigation, no session yet. The mfa_token powers the second step.
			if (res?.two_factor_required && res.mfa_token) {
				mfaToken.value = res.mfa_token;
				twoFactorStep.value = true;
				// Backward-compatible defaults: an older backend omits both flags
				// (TOTP-only); only show passkey when explicitly advertised and
				// supported by this browser.
				totpAvailable.value = res.totp_available !== false;
				passkeyAvailable.value = res.passkey_available === true && passkeysSupported();
				return;
			}
		}
		await finishSignedIn();
	} catch (e) {
		error.value = readerAuthErrorMessage(e);
	} finally {
		isPending.value = false;
	}
}

async function handle2faSubmit() {
	if (isPending.value || passkeyPending.value) return;
	if (!mfaToken.value || !totpCode.value) return;
	error.value = null;
	isPending.value = true;
	try {
		await readerAuth.login2FA(mfaToken.value, totpCode.value);
		await finishSignedIn();
	} catch (e) {
		error.value = readerAuthErrorMessage(e);
	} finally {
		isPending.value = false;
	}
}

async function handlePasskey2fa() {
	if (isPending.value || passkeyPending.value) return;
	error.value = null;
	passkeyPending.value = true;
	try {
		await readerAuth.login2FAPasskey(mfaToken.value);
		await finishSignedIn();
	} catch (e) {
		error.value = isPasskeyCancellation(e)
			? t("reader.login.errors.passkeyCancelled")
			: readerAuthErrorMessage(e);
	} finally {
		passkeyPending.value = false;
	}
}

async function handlePasskeySignin() {
	if (isPending.value || passkeyPending.value) return;
	stopConditionalPasskey();
	error.value = null;
	passkeyPending.value = true;
	try {
		await readerAuth.loginWithPasskey();
		await finishSignedIn();
	} catch (e) {
		error.value = isPasskeyCancellation(e)
			? t("reader.login.errors.passkeyCancelled")
			: t("reader.login.errors.passkeyFailed");
	} finally {
		passkeyPending.value = false;
	}
}

// Back out of the code step to re-enter the password (a wrong code leaves the
// challenge open server-side for a few minutes, but a fresh password submit
// always issues a fresh challenge token).
function cancel2fa() {
	twoFactorStep.value = false;
	mfaToken.value = "";
	totpCode.value = "";
	totpAvailable.value = true;
	passkeyAvailable.value = false;
	error.value = null;
}
</script>

<template>
	<div class="max-w-md mx-auto px-4 py-12">
		<div
			class="bg-white dark:bg-gray-800 rounded-2xl shadow-xl border border-gray-100 dark:border-gray-700 p-8"
		>
			<div class="text-center mb-8">
				<div
					class="w-16 h-16 rounded-full bg-gradient-to-r from-blue-500 to-indigo-500 flex items-center justify-center mx-auto mb-4"
				>
					<Icon icon="lucide:bookmark" class="w-8 h-8 text-white" />
				</div>
				<h1 class="text-2xl font-bold text-gray-900 dark:text-gray-100">
					{{
						twoFactorStep
							? t("reader.login.twoFactorTitle")
							: mode === "login"
								? t("reader.login.title")
								: t("reader.login.registerTitle")
					}}
				</h1>
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
					{{
						twoFactorStep
							? t("reader.login.twoFactorSubtitle", { email })
							: mode === "login"
								? t("reader.login.subtitle")
								: t("reader.login.registerSubtitle")
					}}
				</p>
			</div>

			<!-- Mode toggle (disabled mid-request so an in-flight register/login
           result can't land while the form has already switched modes) -->
			<div
				v-if="!twoFactorStep"
				class="grid grid-cols-2 gap-1 p-1 bg-gray-100 dark:bg-gray-900 rounded-xl mb-6"
			>
				<button
					type="button"
					:disabled="isPending"
					:aria-pressed="mode === 'login'"
					class="py-2 text-sm font-medium rounded-lg transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
					:class="
						mode === 'login'
							? 'bg-white dark:bg-gray-700 text-blue-600 dark:text-blue-400 shadow-sm'
							: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'
					"
					@click="setMode('login')"
				>
					{{ t("reader.login.hasAccount") }}
				</button>
				<button
					type="button"
					:disabled="isPending"
					:aria-pressed="mode === 'register'"
					class="py-2 text-sm font-medium rounded-lg transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
					:class="
						mode === 'register'
							? 'bg-white dark:bg-gray-700 text-blue-600 dark:text-blue-400 shadow-sm'
							: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200'
					"
					@click="setMode('register')"
				>
					{{ t("reader.login.noAccount") }}
				</button>
			</div>

			<form v-if="!twoFactorStep" @submit.prevent="handleSubmit" class="space-y-5">
				<div v-if="mode === 'register'">
					<label
						for="reader-display-name"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
					>
						{{ t("reader.login.displayName") }}
					</label>
					<input
						id="reader-display-name"
						ref="displayNameInput"
						v-model="displayName"
						type="text"
						autocomplete="name"
						maxlength="50"
						:placeholder="t('reader.login.displayNamePlaceholder')"
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
					/>
				</div>

				<div>
					<label
						for="reader-email"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
						>{{ t("reader.login.email") }}
					</label>
					<input
						id="reader-email"
						v-model="email"
						type="email"
						:autocomplete="
							mode === 'register' || !conditionalPasskeyAvailable ? 'email' : 'email webauthn'
						"
						:placeholder="t('reader.login.emailPlaceholder')"
						required
						class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
					/>
				</div>

				<div>
					<label
						for="reader-password"
						class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
						>{{ t("reader.login.password") }}
					</label>
					<div class="relative">
						<input
							id="reader-password"
							v-model="password"
							:type="showPassword ? 'text' : 'password'"
							:autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
							:placeholder="t('reader.login.passwordPlaceholder')"
							required
							:minlength="mode === 'register' ? 8 : undefined"
							class="w-full px-4 py-3 pr-11 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors"
						/>
						<button
							type="button"
							class="absolute inset-y-0 right-0 flex items-center px-3 rounded-r-xl text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
							:aria-label="t(showPassword ? 'common.passwordHide' : 'common.passwordShow')"
							:aria-pressed="showPassword"
							@click="showPassword = !showPassword"
						>
							<Icon :icon="showPassword ? 'lucide:eye-off' : 'lucide:eye'" class="w-4 h-4" />
						</button>
					</div>
					<NuxtLink
						v-if="mode === 'login'"
						to="/forgot-password"
						class="inline-block mt-2 text-xs text-gray-500 dark:text-gray-400 hover:text-blue-600 transition-colors"
					>
						{{ t("reader.forgotPassword.link") }}
					</NuxtLink>
				</div>

				<div
					v-if="error"
					role="alert"
					class="p-3 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
				>
					<p class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
				</div>

				<button
					type="submit"
					:disabled="isPending || passkeyPending || !email || !password"
					class="w-full py-3 px-4 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 disabled:opacity-50 disabled:cursor-not-allowed transition-all shadow-md shadow-blue-500/20"
				>
					<span v-if="isPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ mode === "login" ? t("reader.login.loggingIn") : t("reader.login.registering") }}
					</span>
					<span v-else>
						{{ mode === "login" ? t("reader.login.login") : t("reader.login.registerAction") }}
					</span>
				</button>

				<div v-if="mode === 'login' && passkeySigninAvailable" class="space-y-4">
					<div class="flex items-center gap-3 text-xs text-gray-400">
						<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
						{{ t("reader.login.or") }}
						<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
					</div>
					<button
						type="button"
						data-testid="reader-passkey-signin"
						:disabled="isPending || passkeyPending"
						class="w-full py-3 px-4 rounded-xl border border-gray-200 dark:border-gray-600 text-gray-700 dark:text-gray-200 font-medium hover:border-blue-500 hover:text-blue-600 dark:hover:text-blue-300 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
						@click="handlePasskeySignin"
					>
						<span v-if="passkeyPending" class="flex items-center justify-center gap-2">
							<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
							{{ t("reader.login.passkeyLoggingIn") }}
						</span>
						<span v-else class="flex items-center justify-center gap-2">
							<Icon icon="lucide:fingerprint" class="w-4 h-4" />
							{{ t("reader.login.passkeySignIn") }}
						</span>
					</button>
				</div>
			</form>

			<!-- Second step for a 2FA reader: password accepted; either prove the
           TOTP code or use a registered passkey. -->
			<div v-else class="space-y-5">
				<div
					v-if="error"
					role="alert"
					class="p-3 bg-red-50 dark:bg-red-900/20 border border-red-200 dark:border-red-800 rounded-lg"
				>
					<p class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
				</div>

				<form v-if="totpAvailable" @submit.prevent="handle2faSubmit" class="space-y-5">
					<div>
						<label
							for="reader-totp-code"
							class="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
							>{{ t("reader.login.twoFactorCodeLabel") }}
						</label>
						<input
							id="reader-totp-code"
							v-model="totpCode"
							type="text"
							inputmode="numeric"
							autocomplete="one-time-code"
							maxlength="64"
							:placeholder="t('reader.login.twoFactorCodePlaceholder')"
							required
							class="w-full px-4 py-3 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 transition-colors text-center tracking-[0.5em] font-mono text-lg"
						/>
						<p class="text-xs text-gray-500 dark:text-gray-400 mt-2">
							{{ t("reader.login.twoFactorHint") }}
						</p>
					</div>

					<button
						type="submit"
						:disabled="isPending || passkeyPending || !totpCode"
						class="w-full py-3 px-4 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 disabled:opacity-50 disabled:cursor-not-allowed transition-all shadow-md shadow-blue-500/20"
					>
						<span v-if="isPending" class="flex items-center justify-center gap-2">
							<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
							{{ t("reader.login.verifying") }}
						</span>
						<span v-else>{{ t("reader.login.verify") }}</span>
					</button>
				</form>

				<div
					v-if="totpAvailable && passkeyAvailable"
					class="flex items-center gap-3 text-xs text-gray-400"
				>
					<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
					{{ t("reader.login.or") }}
					<span class="h-px flex-1 bg-gray-200 dark:bg-gray-700" />
				</div>

				<button
					v-if="passkeyAvailable"
					type="button"
					data-testid="reader-passkey-login"
					:disabled="isPending || passkeyPending"
					class="w-full py-3 px-4 rounded-xl border border-gray-200 dark:border-gray-600 text-gray-700 dark:text-gray-200 font-medium hover:border-blue-500 hover:text-blue-600 dark:hover:text-blue-300 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
					@click="handlePasskey2fa"
				>
					<span v-if="passkeyPending" class="flex items-center justify-center gap-2">
						<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
						{{ t("reader.login.passkeyLoggingIn") }}
					</span>
					<span v-else class="flex items-center justify-center gap-2">
						<Icon icon="lucide:fingerprint" class="w-4 h-4" />
						{{ t("reader.login.passkeyLogin") }}
					</span>
				</button>

				<button
					type="button"
					:disabled="isPending || passkeyPending"
					class="w-full text-center text-sm text-gray-500 dark:text-gray-400 hover:text-blue-600 transition-colors"
					@click="cancel2fa"
				>
					{{ t("reader.login.twoFactorBack") }}
				</button>
			</div>

			<div class="mt-6 pt-6 border-t border-gray-200 dark:border-gray-700 text-center">
				<NuxtLink
					to="/bookmarks"
					class="text-sm text-gray-500 dark:text-gray-400 hover:text-blue-600 transition-colors"
				>
					← {{ t("reader.login.backToBookmarks") }}
				</NuxtLink>
			</div>
		</div>
	</div>
</template>
