<script setup lang="ts">
import { onMounted, ref } from "vue";

import { deleteReaderPasskey, getReaderPasskeys } from "~~/api/reader/passkeys";
import { formatDateTime } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";
import { isPasskeyCancellation, passkeysSupported } from "~~/composables/usePasskeys";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { registerReaderPasskey, stepUpReaderPasskey } from "~~/composables/useReaderPasskeys";
import { useReaderStaleSession } from "~~/composables/useReaderStaleSession";

interface PasskeyItem {
	id: number;
	name: string;
	created_at?: string | null;
	last_used_at?: string | null;
}

const props = withDefaults(
	defineProps<{
		/** TOTP is enabled: step-up actions also require an authenticator code. */
		requireCode?: boolean;
		/** Admin layout: step-up inputs sit above the list, form only carries the name. */
		stepUpLayout?: boolean;
		titleKey?: string;
		noteKey?: string;
		keyPrefix?: string;
		load?: () => Promise<PasskeyItem[]>;
		register?: (
			name: string,
			password: string,
			code?: string,
			stepUpToken?: string,
		) => Promise<unknown>;
		remove?: (
			id: number,
			password: string,
			code?: string,
			stepUpToken?: string,
		) => Promise<unknown>;
		stepUp?: () => Promise<string>;
		supported?: () => boolean;
		handleError?: (err: unknown) => boolean;
	}>(),
	{
		requireCode: false,
		stepUpLayout: false,
		titleKey: "account.passkeys.title",
		noteKey: "account.passkeys.note",
		keyPrefix: "account.passkeys",
	},
);

const { t, locale } = useLang();
const { isAuthenticated } = useReaderAuth();
const { handleStaleSession } = useReaderStaleSession();

const passkeys = ref<PasskeyItem[]>([]);
const passkeysLoading = ref(true);
const passkeySupported = ref(false);
const passkeyBusy = ref(false);
const passkeyName = ref("");
const passkeyPassword = ref("");
const passkeyCode = ref("");
const passkeyError = ref<string | null>(null);
const passkeyNotice = ref<string | null>(null);

function text(key: string, params?: Record<string, string | number>): string {
	return params ? t(`${props.keyPrefix}.${key}`, params) : t(`${props.keyPrefix}.${key}`);
}

function handlePanelError(err: unknown): boolean {
	return props.handleError ? props.handleError(err) : handleStaleSession(err);
}

function errorStatus(err: unknown): number | undefined {
	const e = err as { statusCode?: number; status?: number } | undefined;
	return e?.statusCode ?? e?.status;
}

onMounted(async () => {
	passkeySupported.value = (props.supported ?? passkeysSupported)();
	const needsReaderAuth = !props.load && !isAuthenticated.value;
	if (!passkeySupported.value || needsReaderAuth) {
		passkeysLoading.value = false;
		return;
	}
	await loadPasskeys();
});

async function loadPasskeys() {
	passkeysLoading.value = true;
	try {
		passkeys.value = await (props.load ? props.load() : getReaderPasskeys());
	} catch (err) {
		if (handlePanelError(err)) return;
		passkeyError.value = text("loadFailed");
	} finally {
		passkeysLoading.value = false;
	}
}

function stepUpErrorKey(): string {
	return props.requireCode ? "stepUpRequired" : "passwordRequired";
}

function currentCode(): string | undefined {
	return props.requireCode ? passkeyCode.value.trim() : undefined;
}

function needsPasskeyStepUp(): boolean {
	return (
		!props.requireCode &&
		passkeys.value.length > 0 &&
		(props.stepUp !== undefined || (!props.register && !props.remove))
	);
}

async function acquireStepUpToken(): Promise<string | undefined> {
	if (!needsPasskeyStepUp()) return undefined;
	return props.stepUp ? await props.stepUp() : await stepUpReaderPasskey();
}

async function handleRegisterPasskey() {
	const name = passkeyName.value.trim();
	const password = passkeyPassword.value;
	const code = currentCode();
	if (passkeyBusy.value || !name) return;
	if (!password || (props.requireCode && !code)) {
		passkeyError.value = text(stepUpErrorKey());
		return;
	}
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		const stepUpToken = await acquireStepUpToken();
		if (props.register) {
			if (stepUpToken) await props.register(name, password, code, stepUpToken);
			else await props.register(name, password, code);
		} else if (stepUpToken) await registerReaderPasskey(name, password, undefined, stepUpToken);
		else if (code) await registerReaderPasskey(name, password, code);
		else await registerReaderPasskey(name, password);
		passkeyName.value = "";
		passkeyPassword.value = "";
		passkeyCode.value = "";
		passkeyNotice.value = text("added");
		await loadPasskeys();
	} catch (err) {
		if (isPasskeyCancellation(err)) {
			passkeyError.value = text("cancelled");
		} else if (handlePanelError(err)) {
			// stale session already routed to sign-in
		} else if (props.requireCode) {
			passkeyError.value = text("addFailed");
		} else {
			passkeyError.value = errorStatus(err) === 401 ? text("wrongPassword") : text("addFailed");
		}
	} finally {
		passkeyBusy.value = false;
	}
}

async function handleDeletePasskey(passkey: PasskeyItem) {
	if (passkeyBusy.value) return;
	const password = passkeyPassword.value;
	const code = currentCode();
	if (!password || (props.requireCode && !code)) {
		passkeyError.value = text(stepUpErrorKey());
		return;
	}
	if (
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(text("deleteConfirm", { name: passkey.name }))
	) {
		return;
	}
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		const stepUpToken = await acquireStepUpToken();
		if (props.remove) {
			if (stepUpToken) await props.remove(passkey.id, password, code, stepUpToken);
			else await props.remove(passkey.id, password, code);
		} else if (stepUpToken) await deleteReaderPasskey(passkey.id, password, undefined, stepUpToken);
		else if (code) await deleteReaderPasskey(passkey.id, password, code);
		else await deleteReaderPasskey(passkey.id, password);
		passkeyPassword.value = "";
		passkeyCode.value = "";
		passkeyNotice.value = text("deleted");
		await loadPasskeys();
	} catch (err) {
		if (handlePanelError(err)) return;
		if (props.requireCode) {
			passkeyError.value = text("deleteFailed");
		} else {
			passkeyError.value = errorStatus(err) === 401 ? text("wrongPassword") : text("deleteFailed");
		}
	} finally {
		passkeyBusy.value = false;
	}
}

function formatPasskeyDate(value: string | null | undefined): string {
	if (!value) return text("neverUsed");
	return formatDateTime(value, locale.value, { fallback: value });
}
</script>

<template>
	<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
		<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
			{{ t(titleKey) }}
		</h2>
		<p class="text-xs text-gray-400 mb-4">{{ t(noteKey) }}</p>

		<p v-if="passkeyError" role="alert" class="mb-4 text-sm text-red-600 dark:text-red-400">
			{{ passkeyError }}
		</p>
		<p
			v-if="passkeyNotice"
			role="status"
			class="mb-4 text-sm text-emerald-600 dark:text-emerald-400"
		>
			{{ passkeyNotice }}
		</p>

		<p v-if="!passkeySupported" class="text-sm text-gray-500 dark:text-gray-400">
			{{ text("unsupported") }}
		</p>
		<template v-else>
			<div v-if="stepUpLayout" class="mb-4 grid max-w-md gap-3 sm:grid-cols-2">
				<label class="flex flex-col gap-1 text-sm">
					<span>{{ text("passwordLabel") }}</span>
					<input
						v-model="passkeyPassword"
						data-testid="passkey-password"
						type="password"
						autocomplete="current-password"
						required
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
				</label>
				<label v-if="requireCode" class="flex flex-col gap-1 text-sm">
					<span>{{ text("codeLabel") }}</span>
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
				{{ text("loading") }}
			</p>
			<p v-else-if="!passkeys.length" class="mb-4 text-sm text-gray-500 dark:text-gray-400">
				{{ text("empty") }}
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
							{{ text("created") }}: {{ formatPasskeyDate(passkey.created_at) }} ·
							{{ text("lastUsed") }}:
							{{ formatPasskeyDate(passkey.last_used_at) }}
						</p>
					</div>
					<button
						type="button"
						:disabled="passkeyBusy || !passkeyPassword || (requireCode && !passkeyCode.trim())"
						class="text-xs text-red-600 hover:underline disabled:opacity-50 dark:text-red-400"
						@click="handleDeletePasskey(passkey)"
					>
						{{ text("delete") }}
					</button>
				</li>
			</ul>
			<form
				v-if="stepUpLayout"
				class="flex max-w-md flex-col gap-3 sm:flex-row"
				@submit.prevent="handleRegisterPasskey"
			>
				<label class="flex flex-1 flex-col gap-1 text-sm">
					<span class="sr-only">{{ text("nameLabel") }}</span>
					<input
						v-model="passkeyName"
						type="text"
						maxlength="100"
						required
						:placeholder="text('namePlaceholder')"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
				</label>
				<button
					type="submit"
					:disabled="
						passkeyBusy ||
						!passkeyName.trim() ||
						!passkeyPassword ||
						(requireCode && !passkeyCode.trim())
					"
					class="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
				>
					<span v-if="passkeyBusy" class="flex items-center gap-1.5">
						<Icon icon="lucide:loader-2" class="h-4 w-4 animate-spin" aria-hidden="true" />
						{{ text("adding") }}
					</span>
					<span v-else>{{ text("add") }}</span>
				</button>
			</form>
			<form v-else class="flex max-w-md flex-col gap-3" @submit.prevent="handleRegisterPasskey">
				<label class="flex flex-col gap-1 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{ text("passwordLabel") }}</span>
					<input
						v-model="passkeyPassword"
						data-testid="passkey-password"
						type="password"
						autocomplete="current-password"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
					<span class="text-xs text-gray-400">{{ text("passwordHint") }}</span>
				</label>
				<label v-if="requireCode" class="flex flex-col gap-1 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{ text("codeLabel") }}</span>
					<input
						v-model="passkeyCode"
						data-testid="passkey-code"
						type="text"
						inputmode="text"
						autocomplete="one-time-code"
						required
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
					<span class="text-xs text-gray-400">{{ text("codeHint") }}</span>
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{ text("nameLabel") }}</span>
					<input
						v-model="passkeyName"
						type="text"
						maxlength="100"
						:placeholder="text('namePlaceholder')"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
				</label>
				<div>
					<button
						type="submit"
						:disabled="
							passkeyBusy ||
							!passkeyPassword ||
							!passkeyName.trim() ||
							(requireCode && !passkeyCode.trim())
						"
						class="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
					>
						<span v-if="passkeyBusy" class="flex items-center gap-1.5">
							<Icon icon="lucide:loader-2" class="h-4 w-4 animate-spin" aria-hidden="true" />
							{{ text("adding") }}
						</span>
						<span v-else>{{ text("add") }}</span>
					</button>
				</div>
			</form>
		</template>
	</section>
</template>
