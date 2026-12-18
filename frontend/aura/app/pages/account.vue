<script setup lang="ts">
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

/**
 * Reader account settings: edit the display name, switch
 * the sign-in email (current password + new address; the emailed link swaps
 * it), rotate the password (verifying the current one; the
 * fresh token keeps this session alive while the version bump signs other
 * sessions out), and see/revoke the browser push devices bound to the account.
 */

import type { Category } from "~~/api/contracts/shared";
import { getCategories } from "~~/api/public/taxonomy";
import {
	changeReaderPassword,
	deleteReaderAccount,
	disableReader2FA,
	enableReader2FA,
	getReaderDataExport,
	regenerateReaderRecoveryCodes,
	removeReaderAvatar,
	setupReader2FA,
	updateReaderProfile,
	uploadReaderAvatar,
} from "~~/api/reader/account";
import { requestEmailChange } from "~~/api/reader/auth";
import { type BlockedReaderItem, getBlockedReaders, unblockReader } from "~~/api/reader/blocks";
import { deleteReaderPasskey, getReaderPasskeys, type ReaderPasskey } from "~~/api/reader/passkeys";
import type {
	FollowedAuthorItem,
	FollowedCategoryItem,
	FollowedReaderItem,
	FollowedSeriesItem,
	FollowedTagItem,
} from "~~/api/reader/follows";
import {
	getReaderAuthorFollows,
	getReaderCategoryFollows,
	getReaderFollows,
	getReaderSeriesFollows,
	getReaderTagFollows,
	setAuthorFollowNotify,
	setCategoryFollowNotify,
	setSeriesFollowNotify,
	setTagFollowNotify,
	unfollowReader,
	unfollowReaderAuthor,
	unfollowReaderCategory,
	unfollowReaderSeries,
	unfollowReaderTag,
} from "~~/api/reader/follows";
import {
	getMyPushSubscriptions,
	type ReaderPushSubscription,
	revokeMyPushSubscription,
	updateMyPushSubscriptionPrefs,
} from "~~/api/reader/notifications";
import {
	getMyPostSubscriptions,
	type SubscribedThreadItem,
	unsubscribeFromPostThread,
} from "~~/api/reader/subscriptions";
import { isPasskeyCancellation, passkeysSupported } from "~~/composables/usePasskeys";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { registerReaderPasskey } from "~~/composables/useReaderPasskeys";
import { useSeo } from "~~/composables/useSeo";
import { useTagFollowStore } from "~~/composables/useTagFollowStore";

const { t, locale } = useLang();
const { isAuthenticated, reader, setProfile, updateToken, logout, isStaleSession } =
	useReaderAuth();

// The reader token lives in localStorage (client-only): during SSR + the first
// client render auth is simply unknown, so without a hydration gate the
// server-rendered "sign in" prompt would flash at a signed-in reader. Render a
// neutral placeholder until mount, then decide guest vs. account (deep-dive;
// same pattern as CommentForm).
const hydrated = ref(false);
onMounted(() => {
	hydrated.value = true;
});

// Getter form: an in-app language switch re-evaluates the title/og tags
// (static object froze them in the initial language — deep-dive).
useSeo(() => ({
	title: t("account.seoTitle"),
	description: t("account.seoDesc"),
	path: "/account",
	// Account settings are private — never index them.
	noindex: true,
}));

/* Profile --------------------------------------------------------------- */
const displayName = ref(reader.value?.display_name ?? "");
// Short "about me": a one-paragraph bio saved with the profile
// and shown on the reader's public page. Empty text saves as a clear.
const bio = ref(reader.value?.bio ?? "");
// Opt-in public "Liked posts" tab: saved with the
// profile; off by default so a reader who never touches it stays private.
const publicLikes = ref(reader.value?.public_likes ?? false);
// Opt-in public "Saved posts" tab: saved with the
// profile; off by default (the curated bookmark list stays private too).
const publicBookmarks = ref(reader.value?.public_bookmarks ?? false);
const savingProfile = ref(false);
const profileSaved = ref(false);
const profileFailed = ref(false);
// The backend's specific reason (e.g. a rate-limit "try again in 60s") shown
// instead of the generic fallback — statusOf() alone discards it.
const profileFailedMessage = ref("");
// Monotonic profile-save sequence (see saveProfileName — the latest-wins guard).
let profileSaveSeq = 0;

// An empty-name submit: the Save button is disabled on an empty
// field, but Enter in a text input still submits the form regardless — so the
// form must never swallow that submit as a silent no-op. Flag it inline.
const nameError = ref(false);
// Clear the inline error as soon as the reader types something back, so it
// doesn't nag over a name that is now presentable.
watch(displayName, () => {
	if (displayName.value.trim()) nameError.value = false;
});

async function saveProfileName() {
	const name = displayName.value.trim();
	if (!name) {
		nameError.value = true;
		return; // guard before touching state so Save never sticks disabled
	}
	// Re-entry guard + monotonic sequence: a second Enter while the first
	// request is in flight must not double-submit, and a slow first response
	// must not overwrite the reader's newer edit with the server snapshot taken
	// before it (deep-dive finding).
	if (savingProfile.value) return;
	const seq = ++profileSaveSeq;
	nameError.value = false;
	savingProfile.value = true;
	profileSaved.value = false;
	profileFailed.value = false;
	profileFailedMessage.value = "";
	try {
		const trimmedBio = bio.value.trim();
		const updated = await updateReaderProfile({
			display_name: name,
			bio: trimmedBio,
			public_likes: publicLikes.value,
			public_bookmarks: publicBookmarks.value,
		});
		if (seq !== profileSaveSeq) return; // a newer save wins
		setProfile(updated);
		displayName.value = updated.display_name ?? "";
		bio.value = updated.bio ?? "";
		publicLikes.value = updated.public_likes ?? false;
		publicBookmarks.value = updated.public_bookmarks ?? false;
		profileSaved.value = true;
	} catch (err) {
		if (seq !== profileSaveSeq) return;
		// Surface the backend's reason (e.g. a rate-limit wait) over the generic
		// fallback — the reader can act on "try again in 60s", not just retry
		// blind and deepen the lockout.
		profileFailed.value = true;
		profileFailedMessage.value = apiErrorMessage(err, t("account.profile.saveFailed"));
	} finally {
		if (seq === profileSaveSeq) savingProfile.value = false;
	}
}

/* Avatar ---------------------------------------------------------------- */
// Profile picture: upload raw via a hidden <input type=file>
// (no client-side resizing — the backend re-encodes), preview the chosen file
// with a local object URL, and replace/remove against /api/reader/me/avatar.
const avatarPreview = ref<string | null>(null);
const avatarInput = ref<HTMLInputElement | null>(null);
const avatarState = ref<"idle" | "busy" | "success" | "error">("idle");
const avatarMessage = ref(false);

function pickAvatar() {
	avatarInput.value?.click();
}

function previewAvatar(event: Event) {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	if (!file) return;
	// Client-side type hint (server enforces authoritatively) so a wrong pick
	// is surfaced immediately rather than after a round-trip.
	if (!file.type.startsWith("image/")) {
		avatarMessage.value = true;
		avatarState.value = "error";
		input.value = "";
		return;
	}
	avatarMessage.value = false;
	if (avatarPreview.value) URL.revokeObjectURL(avatarPreview.value);
	avatarPreview.value = URL.createObjectURL(file);
	void uploadAvatar(file);
}

async function uploadAvatar(file: File) {
	// Handler-level re-entry guard: the buttons are
	// :disabled while busy, but a rapid second action queued in the same tick
	// beats Vue patching disabled next render — two overlapping upload
	// responses could then setProfile out of order (the older landing last
	// shows the old avatar). Mirror the sibling mutation guards on this page.
	if (avatarState.value === "busy") return;
	avatarState.value = "busy";
	try {
		const updated = await uploadReaderAvatar(file);
		setProfile(updated);
		avatarState.value = "success";
		avatarMessage.value = true;
	} catch {
		avatarState.value = "error";
		avatarMessage.value = true;
	} finally {
		// The input must reset so re-selecting the SAME file after a failed
		// upload re-fires change (a stale .files won't retrigger). The preview
		// stays on failure so the reader sees what came back wrong.
		if (avatarInput.value) avatarInput.value.value = "";
	}
}

async function removeAvatar() {
	// Re-entry guard + confirm: without the handler guard a
	// fast double-click fired two DELETE /me/avatar requests (two responses,
	// the last one wins, but the first could still error into "error" state on
	// a 404); and unlike the other destructive actions on this page
	// (revoke device / delete account / unfollow), removing the avatar is
	// irreversible with no confirm.
	if (avatarState.value === "busy") return;
	if (!window.confirm(t("account.profile.avatarRemoveConfirm"))) return;
	avatarState.value = "busy";
	avatarMessage.value = false;
	try {
		const updated = await removeReaderAvatar();
		setProfile(updated);
		avatarState.value = "success";
	} catch {
		avatarState.value = "error";
		avatarMessage.value = true;
	} finally {
		if (avatarPreview.value) {
			URL.revokeObjectURL(avatarPreview.value);
			avatarPreview.value = null;
		}
	}
}

onBeforeUnmount(() => {
	if (avatarPreview.value) URL.revokeObjectURL(avatarPreview.value);
});

/* Password -------------------------------------------------------------- */
const pw = ref({ current: "", next: "", confirm: "" });
const passwordState = ref<"idle" | "busy" | "success" | "wrong" | "mismatch" | "short" | "failed">(
	"idle",
);
// The backend's specific reason on the generic "failed" bucket.
const passwordFailedMessage = ref("");

async function submitPassword() {
	// Re-entry guard: `busy` only disables the button, but Enter in any of the
	// three password inputs fires the form submit regardless. Two rapid submits
	// both use the OLD token; #1 succeeds and bumps the version, #2 then 401s
	// with the auth-dependency detail and isStaleSession signs the reader out —
	// the user who just rotated their password is unexpectedly logged out
	// (deep-dive finding; login.vue guards the same scenario with isPending).
	if (passwordState.value === "busy") return;
	const next = pw.value.next;
	if (next.length < 8) {
		passwordState.value = "short";
		return;
	}
	if (next !== pw.value.confirm) {
		passwordState.value = "mismatch";
		return;
	}
	passwordState.value = "busy";
	try {
		const session = await changeReaderPassword({
			current_password: pw.value.current,
			new_password: next,
		});
		// The version bump invalidates the stored token — persist the fresh one
		// so this session stays signed in while other devices are signed out.
		updateToken(session);
		pw.value = { current: "", next: "", confirm: "" };
		passwordState.value = "success";
	} catch (err) {
		// /me/password 401s twice: an expired/revoked token (auth dependency —
		// a dead session must send the reader back to sign-in, NOT claim their
		// current password was wrong) and an incorrect current password (a
		// form-level error). isStaleSession distinguishes them by detail.
		if (isStaleSession(err)) {
			logout();
			void navigateTo("/login");
			return;
		}
		passwordState.value = statusOf(err) === 401 ? "wrong" : "failed";
		// Surface the backend's reason (e.g. a rate-limit wait) on the generic
		// failed bucket instead of the fallback alone.
		passwordFailedMessage.value = apiErrorMessage(err, t("account.password.failed"));
	}
}

/* Two-factor authentication ------------------------ */
// Enabling is a two-phase flow: /me/2fa/setup hands back a base32 secret + an
// otpauth provisioning URI (nothing enabled yet), the reader scans/adds it in
// their authenticator, then /me/2fa/enable proves possession with one code and
// flips the flag. Disabling — turning OFF protection — demands the current
// password AND a valid code, so neither a stolen session nor a stolen password
// alone can drop the second factor.
const twoFactorEnabled = computed(() => reader.value?.two_factor_enabled ?? false);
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

/** Run the same dual-401 routing as the password/email sections: an expired
 *  token is a dead session (sign the reader out), anything else is a form
 *  error rendered in the section. */
function routeTwoFactorSessionError(err: unknown): boolean {
	if (isStaleSession(err)) {
		logout();
		void navigateTo("/login");
		return true;
	}
	return false;
}

async function startTwoFactorSetup() {
	if (twoFactorBusy.value || twoFactorEnabled.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const setup = await setupReader2FA();
		twoFactorSetupSecret.value = setup.secret;
		twoFactorSetupUri.value = setup.otpauth_uri;
		// Rendered client-side from the provisioning URI (never persisted): a
		// tiny data-URL image the reader scans into their authenticator app.
		const { default: QRCode } = await import("qrcode");
		twoFactorQrDataUrl.value = await QRCode.toDataURL(setup.otpauth_uri, { margin: 1, width: 192 });
		twoFactorSetupPw.value = "";
		twoFactorSetupCode.value = "";
		twoFactorEnrolling.value = true;
	} catch (err) {
		routeTwoFactorSessionError(err);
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
	// Enrollment requires the current password too (security review MEDIUM,
	//): a stolen session must not be able to register a factor.
	if (twoFactorBusy.value || !twoFactorSetupPw.value || !twoFactorSetupCode.value) return;
	twoFactorBusy.value = true;
	twoFactorError.value = null;
	try {
		const result = await enableReader2FA(twoFactorSetupPw.value, twoFactorSetupCode.value.trim());
		setProfile(result.reader);
		twoFactorRecoveryCodes.value = result.recovery_codes;
		twoFactorEnrolling.value = false;
		twoFactorSetupSecret.value = "";
		twoFactorSetupUri.value = "";
		twoFactorQrDataUrl.value = "";
		twoFactorSetupPw.value = "";
		twoFactorSetupCode.value = "";
	} catch (err) {
		if (routeTwoFactorSessionError(err)) return;
		// The backend rejects a wrong code with 400; the QR/secret stay up so the
		// reader can re-read a fresh code without restarting enrollment.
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
		const result = await regenerateReaderRecoveryCodes(
			twoFactorRegenPw.value,
			twoFactorRegenCode.value.trim(),
		);
		twoFactorRecoveryCodes.value = result.recovery_codes;
		twoFactorRegenOpen.value = false;
		twoFactorRegenPw.value = "";
		twoFactorRegenCode.value = "";
	} catch (err) {
		if (routeTwoFactorSessionError(err)) return;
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
		const profile = await disableReader2FA(
			twoFactorDisablePw.value,
			twoFactorDisableCode.value.trim(),
		);
		setProfile(profile);
		twoFactorRecoveryCodes.value = [];
		twoFactorDisablePw.value = "";
		twoFactorDisableCode.value = "";
	} catch (err) {
		if (routeTwoFactorSessionError(err)) return;
		// A wrong password (400) and a wrong code (400) both land here — the
		// backend deliberately doesn't distinguish which half failed.
		twoFactorError.value = t("account.twoFactor.disableFailed");
	} finally {
		twoFactorBusy.value = false;
	}
}

/* Passkeys ------------------------------------------ */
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
		if (isStaleSession(err)) {
			logout();
			void navigateTo("/login");
			return;
		}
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
		} else if (isStaleSession(err)) {
			logout();
			void navigateTo("/login");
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
		if (isStaleSession(err)) {
			logout();
			void navigateTo("/login");
			return;
		}
		const status =
			(err as { statusCode?: number } | undefined)?.statusCode ??
			(err as { status?: number } | undefined)?.status;
		passkeyError.value =
			status === 401 ? t("account.passkeys.wrongPassword") : t("account.passkeys.deleteFailed");
	} finally {
		passkeyBusy.value = false;
	}
}

function formatPasskeyDate(value: string | null): string {
	if (!value) return t("account.passkeys.neverUsed");
	const normalized = /[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`;
	const parsed = new Date(normalized);
	if (Number.isNaN(parsed.getTime())) return value;
	return parsed.toLocaleString(locale.value === "zh" ? "zh-CN" : "en-US");
}

/* Email change -------------------------------------- */
const em = ref({ newEmail: "", current: "" });
const emailState = ref<"idle" | "busy" | "success" | "wrong" | "taken" | "same" | "failed">("idle");

async function submitEmailChange() {
	// Re-entry guard, mirroring submitPassword: `busy` disables the submit
	// button but Enter in either email-section input fires the form submit
	// regardless. A rapid second submit would repeat the request — harmless
	// (a repeat replaces the pending change) but it mails twice, so drop it.
	if (emailState.value === "busy") return;
	if (!em.value.newEmail.trim() || !em.value.current) return;
	emailState.value = "busy";
	try {
		await requestEmailChange({
			new_email: em.value.newEmail.trim(),
			current_password: em.value.current,
		});
		em.value = { newEmail: "", current: "" };
		emailState.value = "success";
	} catch (err) {
		// Same dual-401 as the password change: an expired/revoked token (auth
		// dependency — a dead session must send the reader back to sign-in, NOT
		// claim their current password was wrong) and an incorrect current
		// password (a form-level error). isStaleSession tells them apart.
		if (isStaleSession(err)) {
			logout();
			void navigateTo("/login");
			return;
		}
		const status = statusOf(err);
		if (status === 401) emailState.value = "wrong";
		else if (status === 409) emailState.value = "taken";
		else if (status === 400) emailState.value = "same";
		else emailState.value = "failed";
	}
}

// Clear a stale ERROR as soon as the reader edits either field, so a previous
// "wrong password / taken / same / failed" doesn't nag over a now-fixed input
// (mirrors the display-name section's nameError watch review). Only
// error states are cleared: a freshly-set success must not be wiped by the
// watcher firing on the field-clear that follows the success.
watch(
	() => [em.value.newEmail, em.value.current] as const,
	() => {
		if (
			emailState.value === "wrong" ||
			emailState.value === "taken" ||
			emailState.value === "same" ||
			emailState.value === "failed"
		) {
			emailState.value = "idle";
		}
	},
);

/* Push devices ---------------------------------------------------------- */
const devices = ref<ReaderPushSubscription[]>([]);
const devicesLoaded = ref(false);
const devicesLoadFailed = ref(false);
// Per-row in-flight marker (deep-dive): a single `revokingId` slot
// let a second row's revoke-overlap clear the first row's marker when IT
// finished — re-enabling the first row's (destructive revoke) button mid-flight,
// the same race closed on bookmarks/comments/readers.
const revokingIds = ref(new Set<number>());
const deviceError = ref(false);

/** Shared catch for the account page's reader-scoped loads: an expired/revoked
 * reader JWT 401s every reader endpoint at once (they share the auth
 * dependency), so without this the whole page sits in per-section "Failed to
 * load" states whose Retry can never succeed while still looking signed-in.
 * Route to sign-in on a stale session (notifications.vue + the password/delete
 * flows already do this); any other failure just marks that section failed. */
function handleLoadFailure(err: unknown, markFailed: () => void): void {
	if (isStaleSession(err)) {
		logout();
		void navigateTo("/login");
		return;
	}
	markFailed();
}

async function loadDevices() {
	if (!isAuthenticated.value) return;
	devicesLoadFailed.value = false;
	try {
		const data = await getMyPushSubscriptions();
		devices.value = data.items;
	} catch (err) {
		devices.value = [];
		handleLoadFailure(err, () => {
			devicesLoadFailed.value = true;
		});
	}
	devicesLoaded.value = true;
}

async function revokeDevice(device: ReaderPushSubscription) {
	if (revokingIds.value.has(device.id)) return; // single-flight per row
	if (!confirm(t("account.devices.revokeConfirm"))) return;
	revokingIds.value.add(device.id);
	deviceError.value = false;
	try {
		await revokeMyPushSubscription(device.id);
		await loadDevices();
	} catch (err) {
		// A dead session must send the reader to sign-in, not just red-flag
		// the section (the same invariant as the mount loaders).
		handleLoadFailure(err, () => {
			deviceError.value = true;
		});
	} finally {
		revokingIds.value.delete(device.id);
	}
}

/* New-post notification prefs ------------------------- */
const categories = ref<Category[]>([]);
const savingPrefsId = ref<number | null>(null);
const prefsError = ref(false);

// The public /api/categories list drives the "followed category" options for
// every device. Loaded on mount via $fetch (not useFetch) so setup stays
// synchronous and tests can mock getCategories like any taxonomy helper.
// A failed load must not look like "there are no categories": the device
// follow-category select would silently shrink to just "All new posts" with
// no explanation (survey finding) — flag it and offer a retry.
const categoriesFailed = ref(false);
async function loadCategories() {
	categoriesFailed.value = false;
	try {
		categories.value = await getCategories();
	} catch {
		categories.value = [];
		categoriesFailed.value = true;
	}
}

/** Toggle the device's new-post opt-in (null scope = all new posts). */
async function setDeviceNewPosts(device: ReaderPushSubscription, want: boolean) {
	// The checkbox disables while `savingPrefsId !== null`, but a change already
	// queued in the same tick passes the disabled attribute — the handler guard
	// is what actually single-flights both prefs writes (deep-dive).
	if (savingPrefsId.value !== null) return;
	prefsError.value = false;
	savingPrefsId.value = device.id;
	// Optimistic mirror: the control is `:checked`-bound, so without
	// flipping the model before the round-trip the checkbox visually unsnaps to
	// its old state for the whole flight — a toggle on a slow connection read as
	// "my toggle was rejected" while the row's "…" spinner pulsed beside the old
	// value. Same pattern the /notifications prefs toggle uses; the single-flight
	// guard keeps the rollback race-free (only this write can move the value).
	const prevWant = device.want_new_posts;
	device.want_new_posts = want;
	try {
		await updateMyPushSubscriptionPrefs(device.id, {
			want_new_posts: want,
			new_post_category_id: want ? (device.new_post_category_id ?? null) : null,
		});
	} catch (err) {
		device.want_new_posts = prevWant;
		handleLoadFailure(err, () => {
			prefsError.value = true;
		});
	} finally {
		savingPrefsId.value = null;
	}
}

/** Pin a device's follow to one category (or null for all new posts). */
async function setDeviceFollowCategory(device: ReaderPushSubscription, categoryId: number | null) {
	if (savingPrefsId.value !== null) return; // single-flight, see setDeviceNewPosts
	prefsError.value = false;
	savingPrefsId.value = device.id;
	// Optimistic mirror: same rationale as setDeviceNewPosts — the
	// select is `:value`-bound, so the model must move before the round-trip to
	// keep the visibly-selected option and the follow-pin in sync while saving.
	const prevWant = device.want_new_posts;
	const prevCategory = device.new_post_category_id;
	device.want_new_posts = true;
	device.new_post_category_id = categoryId;
	try {
		await updateMyPushSubscriptionPrefs(device.id, {
			want_new_posts: true,
			new_post_category_id: categoryId,
		});
	} catch (err) {
		device.want_new_posts = prevWant;
		device.new_post_category_id = prevCategory;
		handleLoadFailure(err, () => {
			prefsError.value = true;
		});
	} finally {
		savingPrefsId.value = null;
	}
}

/** Template binding: checkbox change -> new-post opt-in toggle. */
function onDeviceNewPostsChange(device: ReaderPushSubscription, event: Event) {
	const want = (event.target as HTMLInputElement | null)?.checked ?? false;
	return setDeviceNewPosts(device, want);
}

/** Template binding: category select change -> pin/clear the follow scope. */
function onDeviceCategoryChange(device: ReaderPushSubscription, event: Event) {
	const value = (event.target as HTMLSelectElement | null)?.value ?? "";
	return setDeviceFollowCategory(device, value ? Number(value) : null);
}

/* Followed discussions -------------------------------- */
const threads = ref<SubscribedThreadItem[]>([]);
const threadsLoaded = ref(false);
const threadsLoadFailed = ref(false);
// Per-row in-flight marker (deep-dive): see revokingIds — a single
// slot let a second row's unfollow clear the first row's marker on completion.
const unsubscribingIds = ref(new Set<number>());
const threadsError = ref(false);

async function loadThreads() {
	if (!isAuthenticated.value) return;
	threadsLoadFailed.value = false;
	try {
		const data = await getMyPostSubscriptions();
		threads.value = data.items;
	} catch (err) {
		threads.value = [];
		handleLoadFailure(err, () => {
			threadsLoadFailed.value = true;
		});
	}
	threadsLoaded.value = true;
}

/** Unfollow a discussion (unsubscribes on the post-scoped toggle endpoint). */
async function unfollowThread(thread: SubscribedThreadItem) {
	if (unsubscribingIds.value.has(thread.id)) return; // single-flight per row
	if (!confirm(t("account.threads.unfollowConfirm"))) return;
	unsubscribingIds.value.add(thread.id);
	threadsError.value = false;
	try {
		await unsubscribeFromPostThread(thread.id);
		await loadThreads();
	} catch (err) {
		handleLoadFailure(err, () => {
			threadsError.value = true;
		});
	} finally {
		unsubscribingIds.value.delete(thread.id);
	}
}

/* Followed series for new-part push -------------------- */
const seriesFollows = ref<FollowedSeriesItem[]>([]);
const seriesFollowsLoaded = ref(false);
const seriesFollowsLoadFailed = ref(false);
// Per-row in-flight markers (deep-dive): single slots clobbered
// across rows — convert to Sets like the devices/threads sections above.
const seriesUnfollowIds = ref(new Set<number>());
const seriesNotifyId = ref<number | null>(null);
const seriesFollowsError = ref(false);

async function loadSeriesFollows() {
	if (!isAuthenticated.value) return;
	seriesFollowsLoadFailed.value = false;
	try {
		seriesFollows.value = (await getReaderSeriesFollows()).items ?? [];
	} catch (err) {
		seriesFollows.value = [];
		handleLoadFailure(err, () => {
			seriesFollowsLoadFailed.value = true;
		});
	}
	seriesFollowsLoaded.value = true;
}

async function unfollowFollowedSeries(item: FollowedSeriesItem) {
	if (seriesUnfollowIds.value.has(item.id)) return; // single-flight per row
	if (!confirm(t("account.series.unfollowConfirm"))) return;
	seriesUnfollowIds.value.add(item.id);
	seriesFollowsError.value = false;
	try {
		await unfollowReaderSeries(item.id);
		await loadSeriesFollows();
	} catch (err) {
		handleLoadFailure(err, () => {
			seriesFollowsError.value = true;
		});
	} finally {
		seriesUnfollowIds.value.delete(item.id);
	}
}

/** Toggle new-part push on/off for a followed series. */
async function toggleSeriesNotify(item: FollowedSeriesItem) {
	if (seriesNotifyId.value != null) return;
	seriesNotifyId.value = item.id;
	seriesFollowsError.value = false;
	const next = !item.notify;
	try {
		const res = await setSeriesFollowNotify(item.id, next);
		item.notify = res?.notify ?? next;
	} catch (err) {
		handleLoadFailure(err, () => {
			seriesFollowsError.value = true;
		});
	} finally {
		seriesNotifyId.value = null;
	}
}

/* Followed categories for new-post push --------------- */
const categoryFollows = ref<FollowedCategoryItem[]>([]);
const categoryFollowsLoaded = ref(false);
const categoryFollowsLoadFailed = ref(false);
// Per-row in-flight marker (deep-dive); see seriesUnfollowIds.
const categoryUnfollowIds = ref(new Set<number>());
const categoryNotifyId = ref<number | null>(null);
const categoryFollowsError = ref(false);

async function loadCategoryFollows() {
	if (!isAuthenticated.value) return;
	categoryFollowsLoadFailed.value = false;
	try {
		categoryFollows.value = (await getReaderCategoryFollows()).items ?? [];
	} catch (err) {
		categoryFollows.value = [];
		handleLoadFailure(err, () => {
			categoryFollowsLoadFailed.value = true;
		});
	}
	categoryFollowsLoaded.value = true;
}

async function unfollowFollowedCategory(item: FollowedCategoryItem) {
	if (categoryUnfollowIds.value.has(item.id)) return; // single-flight per row
	if (!confirm(t("account.categories.unfollowConfirm"))) return;
	categoryUnfollowIds.value.add(item.id);
	categoryFollowsError.value = false;
	try {
		await unfollowReaderCategory(item.id);
		await loadCategoryFollows();
	} catch (err) {
		handleLoadFailure(err, () => {
			categoryFollowsError.value = true;
		});
	} finally {
		categoryUnfollowIds.value.delete(item.id);
	}
}

async function toggleCategoryNotify(item: FollowedCategoryItem) {
	if (categoryNotifyId.value != null) return;
	categoryNotifyId.value = item.id;
	categoryFollowsError.value = false;
	const next = !item.notify;
	try {
		const res = await setCategoryFollowNotify(item.id, next);
		item.notify = res?.notify ?? next;
	} catch (err) {
		handleLoadFailure(err, () => {
			categoryFollowsError.value = true;
		});
	} finally {
		categoryNotifyId.value = null;
	}
}

/* Followed tags for new-post push ---------------------- */
const tagFollows = ref<FollowedTagItem[]>([]);
const tagFollowsLoaded = ref(false);
const tagFollowsLoadFailed = ref(false);
// Per-row in-flight marker (deep-dive); see seriesUnfollowIds.
const tagUnfollowIds = ref(new Set<number>());
const tagNotifyId = ref<number | null>(null);
const tagFollowsError = ref(false);

async function loadTagFollows() {
	if (!isAuthenticated.value) return;
	tagFollowsLoadFailed.value = false;
	try {
		tagFollows.value = (await getReaderTagFollows()).items ?? [];
	} catch (err) {
		tagFollows.value = [];
		handleLoadFailure(err, () => {
			tagFollowsLoadFailed.value = true;
		});
	}
	tagFollowsLoaded.value = true;
}

async function unfollowFollowedTag(item: FollowedTagItem) {
	if (tagUnfollowIds.value.has(item.id)) return; // single-flight per row
	if (!confirm(t("account.tags.unfollowConfirm"))) return;
	tagUnfollowIds.value.add(item.id);
	tagFollowsError.value = false;
	try {
		await unfollowReaderTag(item.id);
		await loadTagFollows();
		// The shared TagFollowButton store caches follow state per token; without
		// an explicit invalidate the tag chips on /tags and post pages keep
		// rendering this tag as followed for the whole session (deep-dive).
		useTagFollowStore().invalidate();
	} catch (err) {
		handleLoadFailure(err, () => {
			tagFollowsError.value = true;
		});
	} finally {
		tagUnfollowIds.value.delete(item.id);
	}
}

async function toggleTagNotify(item: FollowedTagItem) {
	if (tagNotifyId.value != null) return;
	tagNotifyId.value = item.id;
	tagFollowsError.value = false;
	const next = !item.notify;
	try {
		const res = await setTagFollowNotify(item.id, next);
		item.notify = res?.notify ?? next;
		// Invalidate the shared tag-follow cache so chips elsewhere follow the
		// new notify state (see unfollowFollowedTag).
		useTagFollowStore().invalidate();
	} catch (err) {
		handleLoadFailure(err, () => {
			tagFollowsError.value = true;
		});
	} finally {
		tagNotifyId.value = null;
	}
}

/* Followed authors for new-post notification ---------------- */
const authorFollows = ref<FollowedAuthorItem[]>([]);
const authorFollowsLoaded = ref(false);
const authorFollowsLoadFailed = ref(false);
const authorUnfollowIds = ref(new Set<number>());
const authorNotifyId = ref<number | null>(null);
const authorFollowsError = ref(false);

async function loadAuthorFollows() {
	if (!isAuthenticated.value) return;
	authorFollowsLoadFailed.value = false;
	try {
		authorFollows.value = (await getReaderAuthorFollows()).items ?? [];
	} catch (err) {
		authorFollows.value = [];
		handleLoadFailure(err, () => {
			authorFollowsLoadFailed.value = true;
		});
	}
	authorFollowsLoaded.value = true;
}

async function unfollowFollowedAuthor(item: FollowedAuthorItem) {
	if (authorUnfollowIds.value.has(item.author_id)) return; // single-flight per row
	if (!confirm(t("account.authors.unfollowConfirm"))) return;
	authorUnfollowIds.value.add(item.author_id);
	authorFollowsError.value = false;
	try {
		await unfollowReaderAuthor(item.author_id);
		await loadAuthorFollows();
	} catch (err) {
		handleLoadFailure(err, () => {
			authorFollowsError.value = true;
		});
	} finally {
		authorUnfollowIds.value.delete(item.author_id);
	}
}

async function toggleAuthorNotify(item: FollowedAuthorItem) {
	if (authorNotifyId.value != null) return;
	authorNotifyId.value = item.author_id;
	authorFollowsError.value = false;
	const next = !item.notify;
	try {
		const res = await setAuthorFollowNotify(item.author_id, next);
		item.notify = res?.notify ?? next;
	} catch (err) {
		handleLoadFailure(err, () => {
			authorFollowsError.value = true;
		});
	} finally {
		authorNotifyId.value = null;
	}
}

/* Delete account ---------------------------------- */
// Data export: download the reader's portable JSON bundle.
const exportingData = ref(false);
const exportState = ref<"idle" | "done" | "failed">("idle");

async function downloadMyData() {
	if (exportingData.value) return;
	if (!confirm(t("account.export.confirm"))) return;
	exportingData.value = true;
	exportState.value = "idle";
	try {
		const data = await getReaderDataExport();
		if (!data) throw new Error("empty export");
		const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
		const url = URL.createObjectURL(blob);
		const a = document.createElement("a");
		a.href = url;
		a.download = "xblog-my-data.json";
		document.body.appendChild(a);
		a.click();
		document.body.removeChild(a);
		URL.revokeObjectURL(url);
		exportState.value = "done";
	} catch (err) {
		handleLoadFailure(err, () => {
			exportState.value = "failed";
		});
	} finally {
		exportingData.value = false;
	}
}

const deletePassword = ref("");
const deletingAccount = ref(false);
const deleteError = ref<{ code: "wrong" | "failed"; message?: string } | null>(null);

async function deleteAccount() {
	if (deletingAccount.value) return;
	if (!confirm(t("account.deleteAccount.confirm"))) return;
	if (!deletePassword.value) return;
	deletingAccount.value = true;
	deleteError.value = null;
	try {
		await deleteReaderAccount(deletePassword.value);
		logout();
		navigateTo("/");
	} catch (e) {
		// Same dual-401 as the password change: an expired/revoked token is a
		// dead session, not a wrong password.
		if (isStaleSession(e)) {
			logout();
			void navigateTo("/login");
			return;
		}
		const code = statusOf(e) === 401 ? "wrong" : "failed";
		deleteError.value = {
			code,
			// Surface the backend's reason (rate-limit wait, etc.) over the
			// generic fallback.
			message: apiErrorMessage(e, t("account.deleteAccount.failed")),
		};
	} finally {
		deletingAccount.value = false;
	}
}

/**
 * Extract an HTTP status from a rejected API call whether the error carries
 * ofetch's `.status`/`.statusCode` or the plain response shape. Used to tell a
 * wrong-password 401 (form error) from other failures once isStaleSession has
 * ruled out a dead session.
 */
function statusOf(err: unknown): number | undefined {
	const e = err as { status?: number; statusCode?: number } | undefined;
	return e?.status ?? e?.statusCode;
}

/* Followed readers: subscribe to another commenter's
   approved comments — the person-to-person cousin of the followed-writers
   section below. No per-follow notify toggle yet: the fan-out is on as long
   as the follow exists, so each row is just identity + unfollow. */
const readerFollows = ref<FollowedReaderItem[]>([]);
const readerFollowsLoaded = ref(false);
const readerFollowsLoadFailed = ref(false);
const readerUnfollowIds = ref(new Set<number>());
const readerFollowsError = ref(false);

async function loadReaderFollows() {
	if (!isAuthenticated.value) return;
	readerFollowsLoadFailed.value = false;
	try {
		readerFollows.value = (await getReaderFollows()).items ?? [];
	} catch (err) {
		readerFollows.value = [];
		handleLoadFailure(err, () => {
			readerFollowsLoadFailed.value = true;
		});
	}
	readerFollowsLoaded.value = true;
}

async function unfollowFollowedReader(item: FollowedReaderItem) {
	if (readerUnfollowIds.value.has(item.reader_id)) return; // single-flight per row
	if (!confirm(t("account.readers.unfollowConfirm"))) return;
	readerUnfollowIds.value.add(item.reader_id);
	readerFollowsError.value = false;
	try {
		await unfollowReader(item.reader_id);
		await loadReaderFollows();
	} catch (err) {
		handleLoadFailure(err, () => {
			readerFollowsError.value = true;
		});
	} finally {
		readerUnfollowIds.value.delete(item.reader_id);
	}
}

/* Blocked readers: the harassment-control list opposite
   the follows above. Each row is public identity + when the block was placed,
   and the only action is unblock — unblocking is one click, so a reader can
   take a block back the moment they change their mind. */
const readerBlocks = ref<BlockedReaderItem[]>([]);
const readerBlocksLoaded = ref(false);
const readerBlocksLoadFailed = ref(false);
const readerUnblockIds = ref(new Set<number>());
const readerBlocksError = ref(false);

async function loadReaderBlocks() {
	if (!isAuthenticated.value) return;
	readerBlocksLoadFailed.value = false;
	try {
		readerBlocks.value = (await getBlockedReaders()).items ?? [];
	} catch (err) {
		readerBlocks.value = [];
		handleLoadFailure(err, () => {
			readerBlocksLoadFailed.value = true;
		});
	}
	readerBlocksLoaded.value = true;
}

async function unblockBlockedReader(item: BlockedReaderItem) {
	if (readerUnblockIds.value.has(item.reader_id)) return; // single-flight per row
	readerUnblockIds.value.add(item.reader_id);
	readerBlocksError.value = false;
	try {
		await unblockReader(item.reader_id);
		await loadReaderBlocks();
	} catch (err) {
		handleLoadFailure(err, () => {
			readerBlocksError.value = true;
		});
	} finally {
		readerUnblockIds.value.delete(item.reader_id);
	}
}

onMounted(() => {
	loadDevices();
	loadCategories();
	loadThreads();
	loadSeriesFollows();
	loadCategoryFollows();
	loadTagFollows();
	loadAuthorFollows();
	loadReaderFollows();
	loadReaderBlocks();
	// Keep the name/bio inputs in sync if the header "reader" profile loads
	// after us.
	displayName.value = reader.value?.display_name ?? displayName.value;
	bio.value = reader.value?.bio ?? bio.value;
});

function formatDate(dateStr: string | null | undefined): string {
	if (!dateStr) return "—";
	return (
		parseApiDate(dateStr)?.toLocaleDateString(locale.value === "zh" ? "zh-CN" : "en-US", {
			year: "numeric",
			month: "short",
			day: "numeric",
		}) ?? "—"
	);
}

function shortEndpoint(endpoint: string): string {
	return endpoint.replace(/^https?:\/\//, "").replace(/\/wpush\/v2\/.*$/, "…");
}
</script>

<template>
	<div class="max-w-3xl mx-auto px-4 py-12">
		<h1
			class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent mb-8"
		>
			{{ t("account.title") }}
		</h1>

		<!-- Auth unknown (SSR + pre-hydration): a neutral placeholder so the "sign
         in" prompt never flashes at an already-authenticated reader. -->
		<div
			v-if="!hydrated"
			class="flex items-center justify-center py-12 text-gray-300 dark:text-gray-600"
			aria-hidden="true"
		>
			<Icon icon="lucide:user" class="w-8 h-8" />
		</div>

		<!-- Logged out: reader-scoped page, prompt to sign in -->
		<div
			v-else-if="!isAuthenticated"
			class="text-center py-12 text-gray-500 dark:text-gray-400 border border-dashed border-gray-200 dark:border-gray-700 rounded-xl"
		>
			<p class="mb-3">{{ t("account.signInPrompt") }}</p>
			<NuxtLink
				:to="{ path: '/login', query: { redirect: '/account' } }"
				class="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors"
			>
				<Icon icon="lucide:log-in" class="w-4 h-4" />
				{{ t("account.signInLink") }}
			</NuxtLink>
		</div>

		<div v-else class="space-y-6">
			<!-- Profile -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4">
					{{ t("account.profile.title") }}
				</h2>
				<!-- Profile picture: the reader's public face,
             shown on their profile page and beside their comments. A hidden
             file input uploads straight to /api/reader/me/avatar; the preview
             shows the chosen file before the server re-encode round-trip. -->
				<div class="flex items-center gap-4">
					<img
						v-if="avatarPreview ?? reader?.avatar_url"
						:src="avatarPreview ?? reader?.avatar_url ?? ''"
						alt=""
						class="w-14 h-14 rounded-full object-cover border border-gray-200 dark:border-gray-700"
					/>
					<div
						v-else
						class="flex items-center justify-center w-14 h-14 rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 text-white text-xl font-bold"
					>
						{{ (reader?.display_name || "R").charAt(0).toUpperCase() }}
					</div>
					<div class="flex flex-col gap-1.5">
						<div class="flex items-center gap-2">
							<button
								type="button"
								:disabled="avatarState === 'busy'"
								class="px-3 py-1.5 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors disabled:opacity-50"
								@click="pickAvatar"
							>
								{{ t("account.profile.avatarUpload") }}
							</button>
							<button
								v-if="reader?.avatar_url || avatarPreview"
								type="button"
								:disabled="avatarState === 'busy'"
								class="px-3 py-1.5 rounded-lg text-sm font-medium text-red-500 dark:text-red-400 border border-gray-200 dark:border-gray-700 hover:bg-red-50 dark:hover:bg-red-900/20 transition-colors disabled:opacity-50"
								@click="removeAvatar"
							>
								{{ t("account.profile.avatarRemove") }}
							</button>
							<span v-if="avatarState === 'busy'" class="text-sm text-gray-500" role="status">
								{{ t("account.profile.avatarUploading") }}
							</span>
						</div>
						<span
							v-if="avatarMessage && avatarState === 'success'"
							class="text-sm text-emerald-600 dark:text-emerald-400"
							role="status"
						>
							{{ t("account.profile.avatarSaved") }}
						</span>
						<span
							v-if="avatarState === 'error'"
							class="text-sm text-red-500 dark:text-red-400"
							role="alert"
						>
							{{ t("account.profile.avatarFailed") }}
						</span>
						<span class="text-xs text-gray-400">{{ t("account.profile.avatarHint") }}</span>
						<input
							ref="avatarInput"
							type="file"
							accept="image/jpeg,image/png,image/gif,image/webp"
							class="hidden"
							@change="previewAvatar"
						/>
					</div>
				</div>

				<!-- A real <form> so Enter in the display-name field saves (was a bare
             div — Enter did nothing and the form relied on mouse-only buttons). -->
				<form class="flex flex-col gap-4" @submit.prevent="saveProfileName">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.profile.displayNameLabel")
						}}</span>
						<input
							v-model="displayName"
							type="text"
							maxlength="50"
							class="max-w-sm rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
						<!-- Save stays enabled on an empty name (never a stuck-
                 disabled control), so submitting nothing must be explained, not
                 silently swallowed. Click or Enter on the empty field shows the
                 reason inline. -->
						<span v-if="nameError" role="alert" class="text-sm text-red-500 dark:text-red-400">
							{{ t("account.profile.nameRequired") }}
						</span>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.profile.bioLabel")
						}}</span>
						<textarea
							v-model="bio"
							rows="3"
							maxlength="500"
							:placeholder="t('account.profile.bioPlaceholder')"
							class="max-w-md rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none"
						/>
						<span class="text-xs text-gray-400">{{ t("account.profile.bioHint") }}</span>
					</label>
					<!-- Public liked-posts opt-in: the first
               reader-to-reader discovery surface — but only when the reader
               chooses it. A checkbox saved with the profile, off by default. -->
					<label class="flex items-start gap-3 text-sm cursor-pointer">
						<input v-model="publicLikes" type="checkbox" class="mt-0.5 w-4 h-4 accent-pink-600" />
						<span class="flex flex-col gap-1">
							<span class="text-gray-700 dark:text-gray-300 font-medium">
								{{ t("account.profile.publicLikesLabel") }}
							</span>
							<span class="text-xs text-gray-400">{{ t("account.profile.publicLikesHint") }}</span>
						</span>
					</label>
					<label class="flex items-start gap-3 text-sm cursor-pointer">
						<input
							v-model="publicBookmarks"
							type="checkbox"
							class="mt-0.5 w-4 h-4 accent-fuchsia-600"
						/>
						<span class="flex flex-col gap-1">
							<span class="text-gray-700 dark:text-gray-300 font-medium">
								{{ t("account.profile.publicBmarksLabel") }}
							</span>
							<span class="text-xs text-gray-400">{{ t("account.profile.publicBmarksHint") }}</span>
						</span>
					</label>
					<span class="text-xs text-gray-400"
						>{{ t("account.profile.emailNote") }} {{ reader?.email }} —
						{{ t("account.profile.emailChangeHint") }}</span
					>
					<div class="flex items-center gap-3">
						<button
							type="submit"
							:disabled="savingProfile"
							class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
						>
							{{ t("account.profile.save") }}
						</button>
						<span v-if="profileSaved" class="text-sm text-emerald-600 dark:text-emerald-400">
							{{ t("account.profile.saved") }}
						</span>
						<span v-if="profileFailed" class="text-sm text-red-500 dark:text-red-400">
							{{ profileFailedMessage || t("account.profile.saveFailed") }}
						</span>
					</div>
				</form>
			</section>

			<!-- Sign-in email: changing it is proven by a link mailed to the NEW
           address, mirroring password reset — the old address keeps
           authenticating until the linked confirm page swaps it. -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.email.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.email.note") }}</p>
				<form class="flex flex-col gap-4 max-w-sm" @submit.prevent="submitEmailChange">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.currentEmailLabel")
						}}</span>
						<input
							:value="reader?.email ?? ''"
							type="email"
							readonly
							autocomplete="off"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900 px-3 py-2 text-gray-500 dark:text-gray-400 cursor-not-allowed"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.newEmailLabel")
						}}</span>
						<input
							v-model="em.newEmail"
							type="email"
							autocomplete="email"
							:placeholder="t('account.email.newEmailPlaceholder')"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.email.currentPasswordLabel")
						}}</span>
						<input
							v-model="em.current"
							type="password"
							autocomplete="current-password"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<div class="flex items-center gap-3">
						<button
							type="submit"
							:disabled="emailState === 'busy'"
							class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
						>
							{{ t("account.email.request") }}
						</button>
						<span
							v-if="emailState === 'success'"
							class="text-sm text-emerald-600 dark:text-emerald-400"
							role="status"
						>
							{{ t("account.email.success") }}
						</span>
					</div>
					<p v-if="emailState === 'wrong'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.wrongPassword") }}
					</p>
					<p v-if="emailState === 'taken'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.taken") }}
					</p>
					<p v-if="emailState === 'same'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.same") }}
					</p>
					<p v-if="emailState === 'failed'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.email.failed") }}
					</p>
				</form>
			</section>

			<!-- Password -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4">
					{{ t("account.password.title") }}
				</h2>
				<form class="flex flex-col gap-4 max-w-sm" @submit.prevent="submitPassword">
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.currentLabel")
						}}</span>
						<input
							v-model="pw.current"
							type="password"
							autocomplete="current-password"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.newLabel")
						}}</span>
						<input
							v-model="pw.next"
							type="password"
							autocomplete="new-password"
							maxlength="72"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<label class="flex flex-col gap-1.5 text-sm">
						<span class="text-gray-600 dark:text-gray-400">{{
							t("account.password.confirmLabel")
						}}</span>
						<input
							v-model="pw.confirm"
							type="password"
							autocomplete="new-password"
							class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
						/>
					</label>
					<div class="flex items-center gap-3">
						<button
							type="submit"
							:disabled="passwordState === 'busy'"
							class="px-4 py-2 rounded-lg text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 transition-colors disabled:opacity-50"
						>
							{{ t("account.password.change") }}
						</button>
						<span
							v-if="passwordState === 'success'"
							class="text-sm text-emerald-600 dark:text-emerald-400"
						>
							{{ t("account.password.success") }}
						</span>
					</div>
					<p v-if="passwordState === 'wrong'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.wrongCurrent") }}
					</p>
					<p v-if="passwordState === 'mismatch'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.mismatch") }}
					</p>
					<p v-if="passwordState === 'short'" class="text-sm text-red-500 dark:text-red-400">
						{{ t("account.password.tooShort") }}
					</p>
					<p v-if="passwordState === 'failed'" class="text-sm text-red-500 dark:text-red-400">
						{{ passwordFailedMessage || t("account.password.failed") }}
					</p>
				</form>
			</section>

			<!-- Two-factor authentication -->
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
						<Icon
							icon="lucide:shield-check"
							class="w-4 h-4"
							aria-hidden="true"
							role="presentation"
						/>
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
							<span class="text-xs text-gray-400">{{
								t("account.twoFactor.enablePasswordHint")
							}}</span>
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

			<!-- Passkeys -->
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

			<!-- Push devices -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.devices.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.devices.note") }}</p>

				<p
					v-if="categoriesFailed"
					role="alert"
					class="mb-4 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
				>
					<Icon
						icon="lucide:triangle-alert"
						class="w-4 h-4 shrink-0"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.devices.categoriesLoadFailed") }}
					<button
						type="button"
						class="px-2 py-1 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
						@click="loadCategories"
					>
						{{ t("common.action.retry") }}
					</button>
				</p>

				<p
					v-if="!devicesLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="devicesLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadDevices"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="devices.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.devices.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="device in devices"
						:key="device.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<div class="min-w-0">
								<p class="truncate text-gray-900 dark:text-gray-100">
									{{ shortEndpoint(device.endpoint) }}
								</p>
								<p class="text-xs text-gray-500 dark:text-gray-400">
									{{ formatDate(device.created_at) }}
								</p>
							</div>
							<button
								type="button"
								:disabled="revokingIds.has(device.id)"
								class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
								@click="revokeDevice(device)"
							>
								<Icon icon="lucide:trash-2" class="w-3.5 h-3.5" />
								{{ t("account.devices.revoke") }}
							</button>
						</div>

						<!-- New-post notification prefs -->
						<div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
							<label class="inline-flex items-center gap-2 cursor-pointer">
								<input
									type="checkbox"
									class="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
									:checked="device.want_new_posts"
									:disabled="savingPrefsId !== null"
									@change="onDeviceNewPostsChange(device, $event)"
								/>
								<span class="text-gray-700 dark:text-gray-300">
									{{ t("account.devices.newPosts") }}
								</span>
							</label>
							<label v-if="device.want_new_posts" class="inline-flex items-center gap-2">
								<span class="text-xs text-gray-500 dark:text-gray-400">
									{{ t("account.devices.followCategory") }}
								</span>
								<select
									class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-xs text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500"
									:value="device.new_post_category_id ?? ''"
									:disabled="savingPrefsId !== null"
									@change="onDeviceCategoryChange(device, $event)"
								>
									<option value="">{{ t("account.devices.allNewPosts") }}</option>
									<option v-for="cat in categories" :key="cat.id" :value="String(cat.id)">
										{{ cat.name }}
									</option>
								</select>
							</label>
							<span
								v-if="savingPrefsId === device.id"
								class="text-xs text-gray-400 animate-pulse"
								aria-hidden="true"
								>…</span
							>
						</div>
					</li>
				</ul>
				<p
					v-if="deviceError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.devices.revokeFailed") }}
				</p>
				<p v-if="prefsError" aria-live="polite" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.devices.prefsFailed") }}
				</p>
			</section>

			<!-- Followed discussions -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.threads.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.threads.note") }}</p>

				<p
					v-if="!threadsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="threadsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadThreads"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="threads.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.threads.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="thread in threads"
						:key="thread.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<NuxtLink
								:to="`/posts/${thread.slug}`"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ thread.title }}
							</NuxtLink>
							<button
								type="button"
								:disabled="unsubscribingIds.has(thread.id)"
								class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
								@click="unfollowThread(thread)"
							>
								<Icon icon="lucide:bell-off" class="w-3.5 h-3.5" />
								{{ t("account.threads.unfollow") }}
							</button>
						</div>
					</li>
				</ul>
				<p
					v-if="threadsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.threads.failed") }}
				</p>
			</section>

			<!-- Followed series for new-part push -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.series.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.series.note") }}</p>

				<p
					v-if="!seriesFollowsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="seriesFollowsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadSeriesFollows"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="seriesFollows.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.series.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="sf in seriesFollows"
						:key="sf.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<NuxtLink
								:to="`/series/${sf.slug}`"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ sf.title }}
							</NuxtLink>
							<div class="shrink-0 flex items-center gap-3">
								<button
									type="button"
									:disabled="seriesNotifyId !== null"
									:aria-pressed="sf.notify ? 'true' : 'false'"
									:title="t('account.series.notifyTitle')"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-indigo-600 transition-colors disabled:opacity-50"
									@click="toggleSeriesNotify(sf)"
								>
									<Icon :icon="sf.notify ? 'lucide:bell' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
									{{ t(sf.notify ? "account.series.notifyOn" : "account.series.notifyOff") }}
								</button>
								<button
									type="button"
									:disabled="seriesUnfollowIds.has(sf.id)"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
									@click="unfollowFollowedSeries(sf)"
								>
									<Icon icon="lucide:x" class="w-3.5 h-3.5" />
									{{ t("account.series.unfollow") }}
								</button>
							</div>
						</div>
					</li>
				</ul>
				<p
					v-if="seriesFollowsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.series.failed") }}
				</p>
			</section>

			<!-- Followed categories for new-post push -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.categories.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.categories.note") }}</p>

				<p
					v-if="!categoryFollowsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="categoryFollowsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadCategoryFollows"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p
					v-else-if="categoryFollows.length === 0"
					class="text-sm text-gray-500 dark:text-gray-400"
				>
					{{ t("account.categories.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="cf in categoryFollows"
						:key="cf.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<NuxtLink
								:to="{ path: '/', query: { category_id: String(cf.id) } }"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ cf.name }}
							</NuxtLink>
							<div class="shrink-0 flex items-center gap-3">
								<button
									type="button"
									:disabled="categoryNotifyId !== null"
									:aria-pressed="cf.notify ? 'true' : 'false'"
									:title="t('account.categories.notifyTitle')"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-emerald-600 transition-colors disabled:opacity-50"
									@click="toggleCategoryNotify(cf)"
								>
									<Icon :icon="cf.notify ? 'lucide:bell' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
									{{
										t(cf.notify ? "account.categories.notifyOn" : "account.categories.notifyOff")
									}}
								</button>
								<button
									type="button"
									:disabled="categoryUnfollowIds.has(cf.id)"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
									@click="unfollowFollowedCategory(cf)"
								>
									<Icon icon="lucide:x" class="w-3.5 h-3.5" />
									{{ t("account.categories.unfollow") }}
								</button>
							</div>
						</div>
					</li>
				</ul>
				<p
					v-if="categoryFollowsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.categories.failed") }}
				</p>
			</section>

			<!-- Followed writers: subscribe to a specific author's
           new posts — the person-shaped cousin of the topic-shaped
           category/series/tag follows. -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.authors.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.authors.note") }}</p>

				<p
					v-if="!authorFollowsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="authorFollowsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadAuthorFollows"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="authorFollows.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.authors.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="af in authorFollows"
						:key="af.author_id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<NuxtLink
								:to="`/authors/${af.author_id}`"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								{{ af.display_name }}
							</NuxtLink>
							<div class="shrink-0 flex items-center gap-3">
								<button
									type="button"
									:disabled="authorNotifyId !== null"
									:aria-pressed="af.notify ? 'true' : 'false'"
									:title="t('account.authors.notifyTitle')"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-emerald-600 transition-colors disabled:opacity-50"
									@click="toggleAuthorNotify(af)"
								>
									<Icon :icon="af.notify ? 'lucide:bell' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
									{{ t(af.notify ? "account.authors.notifyOn" : "account.authors.notifyOff") }}
								</button>
								<button
									type="button"
									:disabled="authorUnfollowIds.has(af.author_id)"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
									@click="unfollowFollowedAuthor(af)"
								>
									<Icon icon="lucide:x" class="w-3.5 h-3.5" />
									{{ t("account.authors.unfollow") }}
								</button>
							</div>
						</div>
					</li>
				</ul>
				<p
					v-if="authorFollowsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.authors.failed") }}
				</p>
			</section>

			<!-- Followed readers: subscribe to another
           commenter's approved comments — the person-to-person cousin of the
           followed-writers section. -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.readers.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.readers.note") }}</p>

				<p
					v-if="!readerFollowsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="readerFollowsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadReaderFollows"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="readerFollows.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.readers.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="rf in readerFollows"
						:key="rf.reader_id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<div class="flex min-w-0 items-center gap-3">
								<img
									v-if="rf.avatar_url"
									:src="rf.avatar_url"
									alt=""
									class="shrink-0 w-8 h-8 rounded-full object-cover border border-gray-100 dark:border-gray-800"
								/>
								<span
									v-else
									class="shrink-0 flex items-center justify-center w-8 h-8 rounded-full bg-gradient-to-br from-blue-500 to-indigo-600 text-white text-sm font-bold"
								>
									{{ (rf.display_name || "R").charAt(0).toUpperCase() }}
								</span>
								<NuxtLink
									:to="`/readers/${rf.reader_id}`"
									class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
								>
									{{ rf.display_name || t("readerProfile.anonymousName") }}
								</NuxtLink>
							</div>
							<button
								type="button"
								:disabled="readerUnfollowIds.has(rf.reader_id)"
								class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
								@click="unfollowFollowedReader(rf)"
							>
								<Icon icon="lucide:x" class="w-3.5 h-3.5" />
								{{ t("account.readers.unfollow") }}
							</button>
						</div>
					</li>
				</ul>
				<p
					v-if="readerFollowsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.readers.failed") }}
				</p>
			</section>

			<!-- Blocked readers: the harassment-control list —
           who this reader blocked, when, and one-click unblock. Blocking never
           tells the other side, so this list is only the blocker's own. -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.blocks.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.blocks.note") }}</p>

				<p
					v-if="!readerBlocksLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="readerBlocksLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadReaderBlocks"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="readerBlocks.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.blocks.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="rb in readerBlocks"
						:key="rb.reader_id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<div class="flex min-w-0 items-center gap-3">
								<img
									v-if="rb.avatar_url"
									:src="rb.avatar_url"
									alt=""
									class="shrink-0 w-8 h-8 rounded-full object-cover border border-gray-100 dark:border-gray-800"
								/>
								<span
									v-else
									class="shrink-0 flex items-center justify-center w-8 h-8 rounded-full bg-gradient-to-br from-amber-500 to-red-600 text-white text-sm font-bold"
								>
									{{ (rb.display_name || "R").charAt(0).toUpperCase() }}
								</span>
								<NuxtLink
									:to="`/readers/${rb.reader_id}`"
									class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
								>
									{{ rb.display_name || t("readerProfile.anonymousName") }}
								</NuxtLink>
							</div>
							<button
								type="button"
								:disabled="readerUnblockIds.has(rb.reader_id)"
								class="shrink-0 inline-flex items-center gap-1 text-xs text-gray-400 hover:text-emerald-500 transition-colors disabled:opacity-50"
								@click="unblockBlockedReader(rb)"
							>
								<Icon icon="lucide:user-check" class="w-3.5 h-3.5" />
								{{ t("account.blocks.unblock") }}
							</button>
						</div>
					</li>
				</ul>
				<p
					v-if="readerBlocksError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.blocks.failed") }}
				</p>
			</section>

			<!-- Followed tags for new-post push -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.tags.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.tags.note") }}</p>

				<p
					v-if="!tagFollowsLoaded"
					class="flex items-center gap-2 text-sm text-gray-400 dark:text-gray-500"
				>
					<Icon
						icon="lucide:loader-2"
						class="w-4 h-4 animate-spin"
						aria-hidden="true"
						role="presentation"
					/>
					{{ t("account.loading") }}
				</p>
				<div
					v-else-if="tagFollowsLoadFailed"
					class="flex items-center gap-3 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.loadFailed") }}
					<button
						type="button"
						class="px-2 py-0.5 rounded border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-900/30 transition-colors"
						@click="loadTagFollows"
					>
						{{ t("account.retry") }}
					</button>
				</div>
				<p v-else-if="tagFollows.length === 0" class="text-sm text-gray-500 dark:text-gray-400">
					{{ t("account.tags.empty") }}
				</p>
				<ul v-else class="space-y-3">
					<li
						v-for="tf in tagFollows"
						:key="tf.id"
						class="border border-gray-100 dark:border-gray-800 rounded-lg p-3"
					>
						<div class="flex items-center justify-between gap-3 text-sm">
							<NuxtLink
								:to="{ path: '/tags', query: { tag_id: String(tf.id) } }"
								class="min-w-0 truncate text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								#{{ tf.name }}
							</NuxtLink>
							<div class="shrink-0 flex items-center gap-3">
								<button
									type="button"
									:disabled="tagNotifyId !== null"
									:aria-pressed="tf.notify ? 'true' : 'false'"
									:title="t('account.tags.notifyTitle')"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-emerald-600 transition-colors disabled:opacity-50"
									@click="toggleTagNotify(tf)"
								>
									<Icon :icon="tf.notify ? 'lucide:bell' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
									{{ t(tf.notify ? "account.tags.notifyOn" : "account.tags.notifyOff") }}
								</button>
								<button
									type="button"
									:disabled="tagUnfollowIds.has(tf.id)"
									class="inline-flex items-center gap-1 text-xs text-gray-400 hover:text-red-500 transition-colors disabled:opacity-50"
									@click="unfollowFollowedTag(tf)"
								>
									<Icon icon="lucide:x" class="w-3.5 h-3.5" />
									{{ t("account.tags.unfollow") }}
								</button>
							</div>
						</div>
					</li>
				</ul>
				<p
					v-if="tagFollowsError"
					aria-live="polite"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ t("account.tags.failed") }}
				</p>
			</section>

			<!-- Data export: portable copy of the reader's data -->
			<section class="border border-gray-100 dark:border-gray-700 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("account.export.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.export.description") }}</p>
				<button
					type="button"
					:disabled="exportingData"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium text-gray-700 dark:text-gray-200 border border-gray-200 dark:border-gray-700 hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
					@click="downloadMyData"
				>
					<Icon
						:icon="exportingData ? 'lucide:loader-2' : 'lucide:download'"
						class="w-4 h-4"
						:class="{ 'animate-spin': exportingData }"
					/>
					{{ t("account.export.download") }}
				</button>
				<p
					v-if="exportState === 'done'"
					class="mt-2 text-sm text-emerald-600 dark:text-emerald-400"
				>
					{{ t("account.export.done") }}
				</p>
				<p v-else-if="exportState === 'failed'" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.export.failed") }}
				</p>
			</section>

			<!-- Delete account: self-service account deletion -->
			<section class="border border-red-200 dark:border-red-900/50 rounded-xl p-5">
				<h2 class="text-lg font-semibold text-red-600 dark:text-red-400 mb-1">
					{{ t("account.deleteAccount.title") }}
				</h2>
				<p class="text-xs text-gray-400 mb-4">{{ t("account.deleteAccount.description") }}</p>

				<form class="flex flex-col sm:flex-row sm:items-end gap-3" @submit.prevent="deleteAccount">
					<label class="flex-1 min-w-0">
						<span class="text-sm text-gray-600 dark:text-gray-400">{{
							t("account.deleteAccount.passwordLabel")
						}}</span>
						<input
							v-model="deletePassword"
							type="password"
							autocomplete="current-password"
							class="mt-1 w-full rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-red-500"
						/>
					</label>
					<button
						type="submit"
						:disabled="deletingAccount || !deletePassword"
						class="shrink-0 px-4 py-2 rounded-lg text-sm font-medium text-white bg-red-600 hover:bg-red-700 disabled:opacity-60 disabled:cursor-not-allowed transition-colors"
					>
						{{ t("account.deleteAccount.delete") }}
					</button>
				</form>
				<p v-if="deleteError?.code === 'wrong'" class="mt-2 text-sm text-red-500 dark:text-red-400">
					{{ t("account.deleteAccount.wrongPassword") }}
				</p>
				<p
					v-else-if="deleteError?.code === 'failed'"
					class="mt-2 text-sm text-red-500 dark:text-red-400"
				>
					{{ deleteError.message || t("account.deleteAccount.failed") }}
				</p>
			</section>
		</div>
	</div>
</template>
