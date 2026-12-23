<script setup lang="ts">
import { onMounted, ref } from "vue";

import { deleteReaderPasskey, getReaderPasskeys, type ReaderPasskey } from "~~/api/reader/passkeys";
import { formatDateTime } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";
import { isPasskeyCancellation, passkeysSupported } from "~~/composables/usePasskeys";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { registerReaderPasskey } from "~~/composables/useReaderPasskeys";
import { useReaderStaleSession } from "~~/composables/useReaderStaleSession";

const { t, locale } = useLang();
const { isAuthenticated } = useReaderAuth();
const { handleStaleSession } = useReaderStaleSession();

const passkeys = ref<ReaderPasskey[]>([]);
const passkeysLoading = ref(true);
const passkeySupported = ref(false);
const passkeyBusy = ref(false);
const passkeyName = ref("");
const passkeyPassword = ref("");
const passkeyError = ref<string | null>(null);
const passkeyNotice = ref<string | null>(null);

onMounted(async () => {
	passkeySupported.value = passkeysSupported();
	if (!isAuthenticated.value || !passkeySupported.value) {
		passkeysLoading.value = false;
		return;
	}
	await loadPasskeys();
});

async function loadPasskeys() {
	passkeysLoading.value = true;
	try {
		passkeys.value = await getReaderPasskeys();
	} catch (err) {
		if (handleStaleSession(err)) return;
		passkeyError.value = t("account.passkeys.loadFailed");
	} finally {
		passkeysLoading.value = false;
	}
}

async function handleRegisterPasskey() {
	const name = passkeyName.value.trim();
	if (passkeyBusy.value || !name) return;
	if (!passkeyPassword.value) {
		passkeyError.value = t("account.passkeys.passwordRequired");
		return;
	}
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		await registerReaderPasskey(name, passkeyPassword.value);
		passkeyName.value = "";
		passkeyPassword.value = "";
		passkeyNotice.value = t("account.passkeys.added");
		await loadPasskeys();
	} catch (err) {
		if (isPasskeyCancellation(err)) {
			passkeyError.value = t("account.passkeys.cancelled");
		} else if (handleStaleSession(err)) {
			// stale session already routed to sign-in
		} else {
			const status =
				(err as { statusCode?: number } | undefined)?.statusCode ??
				(err as { status?: number } | undefined)?.status;
			passkeyError.value =
				status === 401 ? t("account.passkeys.wrongPassword") : t("account.passkeys.addFailed");
		}
	} finally {
		passkeyBusy.value = false;
	}
}

async function handleDeletePasskey(passkey: ReaderPasskey) {
	if (passkeyBusy.value) return;
	if (!passkeyPassword.value) {
		passkeyError.value = t("account.passkeys.passwordRequired");
		return;
	}
	if (
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(t("account.passkeys.deleteConfirm", { name: passkey.name }))
	) {
		return;
	}
	passkeyBusy.value = true;
	passkeyError.value = null;
	passkeyNotice.value = null;
	try {
		await deleteReaderPasskey(passkey.id, passkeyPassword.value);
		passkeyPassword.value = "";
		passkeyNotice.value = t("account.passkeys.deleted");
		await loadPasskeys();
	} catch (err) {
		if (handleStaleSession(err)) return;
		const status =
			(err as { statusCode?: number } | undefined)?.statusCode ??
			(err as { status?: number } | undefined)?.status;
		passkeyError.value =
			status === 401 ? t("account.passkeys.wrongPassword") : t("account.passkeys.deleteFailed");
	} finally {
		passkeyBusy.value = false;
	}
}

function formatPasskeyDate(value: string | null | undefined): string {
	if (!value) return t("account.passkeys.neverUsed");
	return formatDateTime(value, locale.value, { fallback: value });
}
</script>

<template>
	<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
		<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
			{{ t("account.passkeys.title") }}
		</h2>
		<p class="text-xs text-gray-400 mb-4">{{ t("account.passkeys.note") }}</p>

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
			{{ t("account.passkeys.unsupported") }}
		</p>
		<template v-else>
			<p v-if="passkeysLoading" class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("account.passkeys.loading") }}
			</p>
			<p v-else-if="!passkeys.length" class="mb-4 text-sm text-gray-500 dark:text-gray-400">
				{{ t("account.passkeys.empty") }}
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
							{{ t("account.passkeys.created") }}: {{ formatPasskeyDate(passkey.created_at) }} ·
							{{ t("account.passkeys.lastUsed") }}:
							{{ formatPasskeyDate(passkey.last_used_at) }}
						</p>
					</div>
					<button
						type="button"
						:disabled="passkeyBusy || !passkeyPassword"
						class="text-xs text-red-600 hover:underline disabled:opacity-50 dark:text-red-400"
						@click="handleDeletePasskey(passkey)"
					>
						{{ t("account.passkeys.delete") }}
					</button>
				</li>
			</ul>
			<form class="flex max-w-md flex-col gap-3" @submit.prevent="handleRegisterPasskey">
				<label class="flex flex-col gap-1 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.passkeys.passwordLabel")
					}}</span>
					<input
						v-model="passkeyPassword"
						type="password"
						autocomplete="current-password"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
					<span class="text-xs text-gray-400">{{ t("account.passkeys.passwordHint") }}</span>
				</label>
				<label class="flex flex-col gap-1 text-sm">
					<span class="text-gray-600 dark:text-gray-400">{{
						t("account.passkeys.nameLabel")
					}}</span>
					<input
						v-model="passkeyName"
						type="text"
						maxlength="100"
						:placeholder="t('account.passkeys.namePlaceholder')"
						class="rounded-lg border border-gray-200 bg-white px-3 py-2 text-gray-900 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-100"
					/>
				</label>
				<div>
					<button
						type="submit"
						:disabled="passkeyBusy || !passkeyPassword || !passkeyName.trim()"
						class="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
					>
						<span v-if="passkeyBusy" class="flex items-center gap-1.5">
							<Icon icon="lucide:loader-2" class="h-4 w-4 animate-spin" aria-hidden="true" />
							{{ t("account.passkeys.adding") }}
						</span>
						<span v-else>{{ t("account.passkeys.add") }}</span>
					</button>
				</div>
			</form>
		</template>
	</section>
</template>
